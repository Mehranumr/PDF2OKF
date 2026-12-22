"""Runs pdf2okf for the Claude Code plugin from a private virtual environment.

Standard library only. The environment lives in the plugin's data folder, so it survives plugin
updates, and is rebuilt when the dependencies in pyproject.toml change. The code itself always
runs from the installed plugin version.

    launcher.py [--data DIR] <pdf2okf arguments>
    launcher.py [--data DIR] setup [extra ...]     install, optionally with extras such as docling
    launcher.py hook-read                          PreToolUse hook (JSON on stdin)
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE_EXTRAS = ("mcp",)
LOCK_TIMEOUT = 900


def fail(message: str, hint: str) -> int:
    print(f"Error: {message}\nHint: {hint}", file=sys.stderr)
    return 3


def hook_read() -> int:
    """Tell Claude about an existing package. Any problem means no hint, never a blocked read."""
    with contextlib.suppress(Exception):
        pdf = Path(json.load(sys.stdin)["tool_input"]["file_path"])
        package = pdf.with_suffix(".okf")
        manifest = json.loads((package / ".pdf2okf" / "manifest.json").read_text(encoding="utf-8"))
        if pdf.suffix.lower() == ".pdf" and manifest["source"]["size_bytes"] == pdf.stat().st_size:
            text = (
                f"This PDF was already converted to the OKF bundle {package}. Reading document.md there, or searching with "
                "/pdf2okf:search, usually needs far fewer tokens than the PDF and gives page references."
            )
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}}))
    return 0


class Environment:
    def __init__(self, data: Path) -> None:
        self.data = data
        self.folder = data / f"venv-{sys.version_info[0]}.{sys.version_info[1]}"
        self.python = self.folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.stamp = self.folder / "pdf2okf-requirements.json"
        self.extras_file = data / "extras.json"

    def extras(self) -> list[str]:
        try:
            return [str(x) for x in json.loads(self.extras_file.read_text(encoding="utf-8"))]
        except (OSError, ValueError):
            return []

    def requirements(self) -> list[str]:
        import tomllib

        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        optional = project["optional-dependencies"]
        names = [*BASE_EXTRAS, *(e for e in self.extras() if e in optional)]
        return sorted({*project["dependencies"], *(r for n in names for r in optional[n])})

    def _fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(self.requirements()).encode()).hexdigest()

    def ready(self) -> bool:
        try:
            return self.python.exists() and json.loads(self.stamp.read_text())["fingerprint"] == self._fingerprint()
        except (OSError, ValueError, KeyError):
            return False

    @contextlib.contextmanager
    def _lock(self):
        """Two sessions may start at once; only one may build."""
        lock = self.data / "install.lock"
        self.data.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                break
            except FileExistsError:
                with contextlib.suppress(OSError):
                    if time.time() - lock.stat().st_mtime > LOCK_TIMEOUT:  # left by a crash
                        lock.unlink()
                        continue
                if time.monotonic() > deadline:
                    raise TimeoutError(f"another installation holds {lock}") from None
                time.sleep(1)
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)

    def build(self) -> None:
        with self._lock():
            if self.ready():
                return
            print("PDF2OKF: installing Python packages (first use or update; about a minute)...", file=sys.stderr)
            if not self.python.exists():
                subprocess.run([sys.executable, "-m", "venv", str(self.folder)], check=True, stdout=sys.stderr)
            subprocess.run(
                [str(self.python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *self.requirements()],
                check=True, stdout=sys.stderr,
            )  # fmt: skip
            self.stamp.write_text(json.dumps({"fingerprint": self._fingerprint()}))


def main(argv: list[str]) -> int:
    if sys.version_info < (3, 11):  # noqa: UP036 - runs before the environment exists
        return fail(f"PDF2OKF needs Python 3.11 or newer; this is {sys.version.split()[0]}.", "Install a newer Python.")
    data = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".pdf2okf" / "runtime")
    if argv[:1] == ["--data"] and len(argv) > 1:
        data, argv = Path(argv[1]), argv[2:]
    if argv[:1] == ["hook-read"]:
        return hook_read()
    environment = Environment(data)
    if argv[:1] == ["setup"]:
        wanted = sorted({*environment.extras(), *argv[1:]})
        data.mkdir(parents=True, exist_ok=True)
        environment.extras_file.write_text(json.dumps(wanted), encoding="utf-8")
        argv = ["doctor"]
    if not environment.ready():
        if argv[:1] == ["mcp"]:  # installing here would exceed the client's start-up time
            return fail("PDF2OKF is not set up yet.", "Run /pdf2okf:stats once, then reconnect the server with /mcp.")
        try:
            environment.build()
        except (subprocess.CalledProcessError, OSError) as exc:
            return fail(f"The Python packages could not be installed: {exc}",
                        "Check the network connection and that Python has the venv module (Debian: python3-venv).")  # fmt: skip
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    # -P keeps the user's project folder off the import path, so its files cannot replace modules.
    command = [str(environment.python), "-P", "-m", "pdf2okf", *argv]
    if os.name != "nt":
        os.execve(command[0], command, env)  # noqa: S606
    return subprocess.run(command, env=env, check=False).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
