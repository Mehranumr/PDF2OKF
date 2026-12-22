"""The CLI, dashboard, MCP server and plugin files."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from pdf2okf.cli.main import main

ROOT = Path(__file__).resolve().parent.parent


def cli(capsys, *args):
    code = main([str(a) for a in args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_full_workflow(pdfs, tmp_path, capsys):
    code, out, _ = cli(capsys, "convert", pdfs / "company.pdf", "-o", tmp_path, "--json")
    result = json.loads(out)
    assert code == 0 and result["valid"] and result["tokenizer"]["exact"] is False
    package = result["bundle"]

    code, out, _ = cli(capsys, "search", "registration requirements", "--json")
    assert code == 0 and json.loads(out)["hits"][0]["document"] == "company.pdf"
    code, out, _ = cli(capsys, "search", "passport", "--bundle", package)
    assert code == 0 and "p. 1" in out and "okf://" in out
    code, out, _ = cli(capsys, "inspect", package)
    assert code == 0 and "2.1 Directors" in out
    code, out, _ = cli(capsys, "validate", "Company Registration Guide", "--strict")
    assert code == 0 and out.startswith("VALID")
    code, out, _ = cli(capsys, "optimize", package, "--token-budget", 300)
    assert code == 0 and "ESTIMATED" in out and "Left out" in out
    code, out, _ = cli(capsys, "read", "company.pdf", "--section", "2.1")
    assert code == 0 and "undischarged" in out
    code, out, _ = cli(capsys, "read", "company.pdf", "--page", "2")
    assert code == 0 and "Annual Obligations" in out
    code, out, _ = cli(capsys, "stats")
    assert code == 0 and "1 document(s), 2 page(s)" in out
    code, out, _ = cli(capsys, "index", "company.pdf", "--remove")
    assert code == 0 and Path(package).exists()


def test_errors_have_codes_and_hints(pdfs, tmp_path, capsys):
    code, out, err = cli(capsys, "convert", tmp_path / "none.pdf")
    assert (code, out) == (2, "") and "File not found" in err
    code, _, err = cli(capsys, "search", "anything")
    assert code == 2 and "pdf2okf convert" in err
    code, _, err = cli(capsys, "validate", pdfs / "company.pdf")
    assert code == 3 and "Convert the PDF first" in err
    code, _, err = cli(capsys, "convert", pdfs / "company.pdf", "-o", tmp_path, "--token-budget", 5)
    assert code == 2 and "at least 100" in err


def test_invalid_package_exits_with_1(pdfs, tmp_path, capsys):
    cli(capsys, "convert", pdfs / "image.pdf", "-o", tmp_path, "-q")
    (tmp_path / "image.okf" / ".pdf2okf" / "entities.json").write_text("[]")
    code, out, _ = cli(capsys, "validate", tmp_path / "image.okf")
    assert code == 1 and out.startswith("INVALID")


def test_batch_continues_after_a_failure(pdfs, tmp_path, capsys):
    (tmp_path / "bad.pdf").write_text("no")
    code, out, err = cli(capsys, "convert", tmp_path / "bad.pdf", pdfs / "image.pdf", "-o", tmp_path / "out", "--json")
    assert code == 1 and "Not a PDF" in err
    assert [("error" in r) for r in json.loads(out)] == [True, False]
    code, out, _ = cli(capsys, "stats", "--json")
    assert [h["outcome"] for h in json.loads(out)["history"]] == ["complete", "failed"]


def test_doctor(capsys):
    code, out, _ = cli(capsys, "doctor", "--json")
    assert code == 0 and json.loads(out)["okf_version"] == "0.3"


# --- dashboard ------------------------------------------------------------------------------------


@pytest.fixture
def dashboard(company):
    from pdf2okf.dashboard.server import make_server
    from pdf2okf.retrieval.library import Library

    with Library() as library:
        library.add(company)
    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(path, host=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}{path}", headers={"Host": host} if host else {}
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read().decode(), response.headers
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(), error.headers

    yield get
    server.shutdown()
    server.server_close()


def test_dashboard(dashboard, company):
    identifier = company.manifest.document_id
    status, page, headers = dashboard("/")
    assert status == 200 and "PDF2OKF" in page and "default-src 'none'" in headers["Content-Security-Policy"]
    assert dashboard("/app.js")[0] == dashboard("/style.css")[0] == 200
    assert json.loads(dashboard("/api/stats")[1])["totals"]["documents"] == 1
    assert json.loads(dashboard("/api/search?q=passport")[1])["hits"]
    for part in ("overview", "facts", "validation", "optimization", "section?id=sec-0002"):
        assert dashboard(f"/api/documents/{identifier}/{part}")[0] == 200


def test_dashboard_refuses_other_hosts_and_paths(dashboard):
    assert dashboard("/api/stats", host="evil.example")[0] == 403
    assert dashboard("/../pyproject.toml")[0] == 404
    assert dashboard("/api/documents/..%2F..%2Fsecret/overview")[0] == 400


# --- MCP ------------------------------------------------------------------------------------------


def test_mcp_server_over_stdio(company, pdfs, tmp_path):
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from pdf2okf.retrieval.library import Library

    with Library() as library:
        library.add(company)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    parameters = StdioServerParameters(command=sys.executable, args=["-m", "pdf2okf", "mcp"], env=env)

    async def talk():
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            found = await session.call_tool("search_documents", {"query": "passport"})
            text = await session.call_tool("read_document", {"document": "company.pdf", "section": "2.1"})
            wrong = await session.call_tool("read_document", {"document": "nothing"})
            made = await session.call_tool("convert_pdf", {"path": str(pdfs / "image.pdf"), "output": str(tmp_path)})
            return tools, found, text, wrong, made

    tools, found, text, wrong, made = asyncio.run(asyncio.wait_for(talk(), 60))
    assert tools == {"search_documents", "list_documents", "read_document", "convert_pdf"}
    assert "passport" in found.content[0].text
    assert "undischarged" in text.content[0].text
    assert wrong.is_error and "No document matches" in wrong.content[0].text
    assert not made.is_error and (tmp_path / "image.okf").is_dir()


# --- plugin ---------------------------------------------------------------------------------------


def test_versions_agree():
    import tomllib

    from pdf2okf import __version__

    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin["version"] == __version__
    assert "version" in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dynamic"]


def test_commands_named_in_plugin_files_exist():
    from pdf2okf.cli.main import build_parser

    known = {*build_parser()._subparsers._group_actions[0].choices, "setup"}
    files = [*ROOT.glob("commands/*.md"), *ROOT.glob("skills/*/SKILL.md"), *ROOT.glob("agents/*.md")]
    assert {p.stem for p in ROOT.glob("commands/*.md")} == {
        "convert",
        "inspect",
        "search",
        "validate",
        "optimize",
        "stats",
    }
    for path in files:
        used = re.findall(r'--data "\$\{CLAUDE_PLUGIN_DATA\}" ([a-z]+)', path.read_text(encoding="utf-8"))
        assert set(used) <= known, path


def hook(path):
    payload = json.dumps({"tool_input": {"file_path": str(path)}})
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "launcher.py"), "hook-read"],
                          input=payload, capture_output=True, text=True, timeout=30)  # fmt: skip


def test_read_hook_mentions_only_a_matching_package(pdfs, tmp_path):
    from pdf2okf.pipeline import convert

    source = tmp_path / "doc.pdf"
    source.write_bytes((pdfs / "image.pdf").read_bytes())
    assert (hook(source).returncode, hook(source).stdout) == (0, "")
    convert(source)
    assert "doc.okf" in json.loads(hook(source).stdout)["hookSpecificOutput"]["additionalContext"]
    source.write_bytes((pdfs / "company.pdf").read_bytes())  # the PDF changed since
    assert hook(source).stdout == ""


def test_mcp_launcher_never_installs(tmp_path):
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "launcher.py"), "--data", str(tmp_path / "d"), "mcp"],
                            capture_output=True, text=True, timeout=30)  # fmt: skip
    assert result.returncode == 3 and "/pdf2okf:stats" in result.stderr
    assert not (tmp_path / "d").exists()


def shell_starter(kind):
    """A command for scripts/pdf2okf.*, or a skip where that shell does not exist."""
    if kind == "powershell":
        program = shutil.which("pwsh") or shutil.which("powershell")
        command = [program, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / "pdf2okf.ps1")]
    else:
        program = shutil.which("bash")
        command = [program, (ROOT / "scripts" / "pdf2okf.sh").as_posix()]
    if not program or ("system32" in program.lower().replace("powershell", "") and kind == "bash"):
        pytest.skip(f"{kind} is not available")
    return command


@pytest.mark.parametrize("kind", ["bash", "powershell"])
def test_shell_starters_find_python_and_pass_arguments_on(kind, tmp_path):
    env = {**os.environ, "PDF2OKF_PYTHON": sys.executable}
    data = str(tmp_path / "with space & sign")
    result = subprocess.run([*shell_starter(kind), "--data", data, "mcp"], env=env, capture_output=True, text=True, timeout=60)  # fmt: skip
    assert result.returncode == 3 and "not set up yet" in result.stderr
