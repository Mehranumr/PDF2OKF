"""LLM providers against real SDK types and a fake transport. Nothing leaves the machine."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from pdf2okf.config import ConvertOptions
from pdf2okf.errors import InputError, ProviderError
from pdf2okf.pipeline import convert
from pdf2okf.providers import base
from pdf2okf.validation.validator import validate_package

SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


class FakeProvider:
    name, model = "fake", "fake-1"

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def complete_json(self, system, prompt, schema):
        self.prompts.append(prompt)
        return self.reply(prompt) if callable(self.reply) else self.reply


@pytest.fixture
def use(monkeypatch):
    def install(reply):
        provider = FakeProvider(reply)
        monkeypatch.setitem(base._REGISTRY, "fake", lambda model: provider)
        return provider

    return install


def run(pdfs, tmp_path, **options):
    return convert(pdfs / "company.pdf", tmp_path, ConvertOptions(llm_provider="fake", **options)).package


def fact(statement, quote):
    return {"kind": "statement", "statement": statement, "quote": quote, "uncertain": False}


def test_a_key_in_the_environment_does_not_enable_a_provider(pdfs, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert convert(pdfs / "company.pdf", tmp_path).manifest.llm is None


def test_llm_facts_need_a_real_quote(pdfs, tmp_path, use):
    real, invented = "Fees are not refundable.", "Fees are waived for students."
    use(
        {
            "summary": "A summary.",
            "facts": [fact("Paid fees are not returned.", real), fact("Students pay nothing.", invented)],
        }
    )
    package = run(pdfs, tmp_path)
    llm = [f for f in package.knowledge.facts if f.origin == "llm"]
    assert [f.statement for f in llm] == ["Paid fees are not returned."]
    assert llm[0].evidence[0].quote == real
    assert package.manifest.llm.facts_rejected > 0 and package.manifest.llm.facts_accepted == 1
    section = next(s for s in package.index.sections if s.title == "4. Fees")
    assert section.interpretation == "A summary." and section.interpretation not in section.summary
    assert validate_package(package.path).valid


def test_malformed_items_are_ignored(pdfs, tmp_path, use):
    use({"summary": 5, "facts": [None, {"kind": "nonsense"}, "text"]})
    assert run(pdfs, tmp_path).manifest.llm.facts_accepted == 0


@pytest.mark.parametrize(("retryable", "calls"), [(True, 3), (False, 1)])
def test_failures_keep_the_rule_based_result(pdfs, tmp_path, use, company, retryable, calls):
    def fail(prompt):
        raise ProviderError("service down", retryable=retryable)

    provider = use(fail)
    package = run(pdfs, tmp_path)
    assert len(provider.prompts) == calls
    assert package.manifest.counts.facts == company.manifest.counts.facts
    assert "service down" in package.manifest.warnings[-1]


def test_occasional_failure_is_counted(pdfs, tmp_path, use):
    def sometimes(prompt):
        if "Contact" in prompt:
            raise ProviderError("hiccup")
        return {"summary": "", "facts": []}

    use(sometimes)
    info = run(pdfs, tmp_path).manifest.llm
    assert info.failures == 1 and info.calls == 9


def test_chunk_limit(pdfs, tmp_path, use):
    provider = use({"summary": "", "facts": []})
    package = run(pdfs, tmp_path, llm_max_chunks=2)
    assert len(provider.prompts) == 2 and "2 of 9 chunks" in package.manifest.warnings[-1]


def test_registry():
    assert base.get_provider("none") is None
    assert {"none", "anthropic", "openai", "ollama"} <= set(base.available_providers())
    with pytest.raises(InputError, match="Unknown LLM provider"):
        base.get_provider("nope")
    with pytest.raises(InputError, match="needs a model"):
        base.get_provider("ollama")


# --- Anthropic ---------------------------------------------------------------------------------


def client(create, *path):
    """An object where client.<path>.create is ``create``."""
    node = SimpleNamespace(create=create)
    for name in reversed(path):
        node = SimpleNamespace(**{name: node})
    return node


def sdk_error(sdk, name, status):
    """A real SDK exception, built without a transport-specific response object."""
    kind = getattr(sdk, name)
    error = kind.__new__(kind)
    Exception.__init__(error, "refused")
    error.message, error.status_code = "refused", status
    return error


def test_anthropic_request_and_reply():
    pytest.importorskip("anthropic")
    from pdf2okf.providers.anthropic_provider import AnthropicProvider

    sent = {}

    def create(**kwargs):
        sent.update(kwargs)
        blocks = [SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text='{"a": 1}')]
        return SimpleNamespace(stop_reason="end_turn", content=blocks)

    provider = AnthropicProvider(client=client(create, "messages"))
    assert provider.complete_json("sys", "hello", SCHEMA) == {"a": 1}
    assert sent["output_config"] == {"format": {"type": "json_schema", "schema": SCHEMA}}
    assert sent["system"] == "sys" and "temperature" not in sent


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_anthropic_unusable_answers(reason):
    pytest.importorskip("anthropic")
    from pdf2okf.providers.anthropic_provider import AnthropicProvider

    provider = AnthropicProvider(client=client(lambda **_: SimpleNamespace(stop_reason=reason, content=[]), "messages"))
    with pytest.raises(ProviderError, match=reason):
        provider.complete_json("s", "p", SCHEMA)


@pytest.mark.parametrize(
    ("name", "status", "retryable"),
    [("AuthenticationError", 401, False), ("NotFoundError", 404, False), ("BadRequestError", 400, False),
     ("RateLimitError", 429, True), ("InternalServerError", 500, True)],
)  # fmt: skip
@pytest.mark.parametrize("module", ["anthropic", "openai"])
def test_sdk_errors_are_translated(module, name, status, retryable):
    sdk = pytest.importorskip(module)

    def create(**_):
        raise sdk_error(sdk, name, status)

    if module == "anthropic":
        from pdf2okf.providers.anthropic_provider import AnthropicProvider

        provider = AnthropicProvider(client=client(create, "messages"))
    else:
        from pdf2okf.providers.openai_provider import OpenAIProvider

        provider = OpenAIProvider("some-model", client(create, "chat", "completions"))
    with pytest.raises(ProviderError) as error:
        provider.complete_json("s", "p", SCHEMA)
    assert error.value.retryable is retryable


def test_missing_credentials_are_explained():
    for module, make in (
        ("anthropic", lambda: base.get_provider("anthropic")),
        ("openai", lambda: base.get_provider("openai", "m")),
    ):
        pytest.importorskip(module)
        with pytest.raises(ProviderError) as error:
            provider = make()
            provider.complete_json("s", "p", SCHEMA)
        assert "API_KEY" in error.value.hint and not error.value.retryable


def test_openai_reply():
    pytest.importorskip("openai")
    from pdf2okf.providers.openai_provider import OpenAIProvider

    def reply(finish, content):
        choice = SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content))
        return OpenAIProvider("m", client(lambda **_: SimpleNamespace(choices=[choice]), "chat", "completions"))

    assert reply("stop", '{"a": 2}').complete_json("s", "p", SCHEMA) == {"a": 2}
    with pytest.raises(ProviderError, match="length"):
        reply("length", '{"a"').complete_json("s", "p", SCHEMA)
    with pytest.raises(ProviderError, match="invalid JSON"):
        reply("stop", "oops").complete_json("s", "p", SCHEMA)


# --- Ollama, against a real local HTTP server ----------------------------------------------------


@pytest.fixture
def ollama(monkeypatch):
    replies = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, payload = replies.pop(0)(body)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST", f"127.0.0.1:{server.server_port}")
    yield replies
    server.shutdown()
    server.server_close()


def test_ollama(ollama):
    provider = base.get_provider("ollama", "tiny")

    def good(body):
        assert body["model"] == "tiny" and body["format"] == SCHEMA and body["stream"] is False
        return 200, json.dumps({"done": True, "message": {"content": '{"ok": true}'}}).encode()

    ollama += [good, lambda b: (404, b"model not found"), lambda b: (200, b"<html>")]
    assert provider.complete_json("s", "p", SCHEMA) == {"ok": True}
    with pytest.raises(ProviderError, match="404") as error:
        provider.complete_json("s", "p", SCHEMA)
    assert "ollama pull" in error.value.hint and not error.value.retryable
    with pytest.raises(ProviderError, match="invalid JSON"):
        provider.complete_json("s", "p", SCHEMA)


def test_ollama_not_running_or_badly_configured(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    with pytest.raises(ProviderError, match="could not be reached"):
        base.get_provider("ollama", "tiny").complete_json("s", "p", SCHEMA)
    monkeypatch.setenv("OLLAMA_HOST", "file:///etc/passwd")
    with pytest.raises(InputError, match="http"):
        base.get_provider("ollama", "tiny").complete_json("s", "p", SCHEMA)
