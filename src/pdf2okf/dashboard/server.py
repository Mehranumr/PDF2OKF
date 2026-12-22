"""Optional local dashboard: standard library only, read-only, bound to this computer."""

from __future__ import annotations

import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from ..compiler.package import OkfPackage
from ..errors import InputError, Pdf2OkfError
from ..logs import get_logger
from ..retrieval.library import Library, SearchFilters
from ..service import inspect_package, library_stats, read_part
from ..validation.validator import validate_package

log = get_logger("dashboard")
HOST = "127.0.0.1"
_CSP = (
    "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'"
)
_ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
MAX_FACTS = 2000


def _package(document_id: str) -> OkfPackage:
    # Only indexed documents can be opened; a path from the browser is never used.
    with Library() as library:
        return OkfPackage(library.find(document_id).package)


def api(path: str, query: dict[str, str]) -> Any:
    parts = [unquote(p) for p in path.removeprefix("/api/").split("/")]
    if parts == ["stats"]:
        return library_stats()
    if parts == ["search"]:
        with Library() as library:
            filters = SearchFilters(document=query.get("document") or None)
            return library.search(query.get("q", ""), "fulltext", filters, 10).model_dump(mode="json")
    if len(parts) == 3 and parts[0] == "documents":
        package, what = _package(parts[1]), parts[2]
        if what == "overview":
            return inspect_package(package)
        if what == "facts":
            facts = package.knowledge.facts
            shown = [f.model_dump(mode="json") for f in facts[:MAX_FACTS]]
            return {"total": len(facts), "facts": shown}
        if what == "section":
            return {"text": read_part(package, section=query.get("id", ""))}
        if what == "validation":
            return validate_package(package.path).model_dump(mode="json")
        if what == "optimization":
            report = package.optimization
            return report.model_dump(mode="json") if report else None
    raise InputError("Unknown address.")


class Handler(BaseHTTPRequestHandler):
    server_version = "pdf2okf"
    sys_version = ""

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        for name, value in (
            ("Content-Type", f"{kind}; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Content-Security-Policy", _CSP),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Cache-Control", "no-store"),
        ):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        port = self.server.server_port  # type: ignore[attr-defined]
        # A page on another site could point its own host name here (DNS rebinding).
        if self.headers.get("Host") not in (f"{HOST}:{port}", f"localhost:{port}"):
            self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain")
            return
        url = urlsplit(self.path)
        if url.path in _ASSETS:
            name, kind = _ASSETS[url.path]
            self._send(HTTPStatus.OK, files(__package__).joinpath("static", name).read_bytes(), kind)
            return
        if not url.path.startswith("/api/"):
            self._send(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")
            return
        try:
            data, status = api(url.path, {k: v[0] for k, v in parse_qs(url.query).items()}), HTTPStatus.OK
        except Pdf2OkfError as exc:
            data, status = {"error": exc.message, "hint": exc.hint}, HTTPStatus.BAD_REQUEST
        except Exception:
            log.exception("dashboard request failed", extra={"path": url.path})
            data, status = {"error": "Unexpected error; see the terminal."}, HTTPStatus.INTERNAL_SERVER_ERROR
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format % args)


def make_server(port: int = 0) -> ThreadingHTTPServer:
    try:
        return ThreadingHTTPServer((HOST, port), Handler)
    except (OSError, OverflowError) as exc:
        raise InputError(f"Port {port} cannot be used: {exc}", hint="Choose another with --port.") from exc


def serve(port: int, open_browser: bool = True) -> None:
    server = make_server(port)
    address = f"http://{HOST}:{server.server_port}/"
    print(f"Dashboard: {address} (Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Timer(0.3, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()
