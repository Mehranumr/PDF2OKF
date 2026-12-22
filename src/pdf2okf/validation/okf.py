"""Checks a folder against the Open Knowledge Format 0.3 (SPEC.md of the OKF project).

Errors are the conformance rules of section 11.1. Everything else is a warning, because the format
tells readers to accept it. Works on any bundle, whoever made it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import unquote

import yaml

_STATUSES = ("draft", "stable", "deprecated")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}(?:[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2}))?")
_LINK = re.compile(r"(?<!\\)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_FOOTNOTE = re.compile(r"(?<!\\)\[\^([^\]\s]+)\]")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:")


class Finding(NamedTuple):
    severity: str  # "error" or "warning"
    code: str
    message: str
    file: str


class _Loader(yaml.SafeLoader):  # type: ignore[misc]
    """Keeps timestamps as text and refuses duplicate keys, which the format forbids."""

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        keys = [str(self.construct_object(key, deep=True)) for key, _ in node.value]
        if len(set(keys)) != len(keys):
            raise yaml.YAMLError("a key is repeated")
        values: dict[Any, Any] = super().construct_mapping(node, deep)
        return values


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def split_frontmatter(text: str) -> tuple[dict[str, Any] | None, str]:
    """The metadata, or None if the file has none, and the body. Raises ValueError if unreadable."""
    lines = text.removeprefix("\ufeff").splitlines()
    if not lines or lines[0] != "---":
        return None, text
    if "---" not in lines[1:]:
        raise ValueError("the closing --- line is missing")
    end = lines.index("---", 1)
    try:
        values = yaml.load("\n".join(lines[1:end]), Loader=_Loader)  # noqa: S506 - based on SafeLoader
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise ValueError(f"invalid YAML: {str(exc).splitlines()[0]}") from exc
    if values is not None and not isinstance(values, dict):
        raise ValueError("the frontmatter is not a mapping")
    return values or {}, "\n".join(lines[end + 1 :])


def _prose(body: str) -> str:
    """The body without code, where brackets mean nothing."""
    body = re.sub(r"(?ms)^\s*(`{3,}|~{3,}).*?^\s*\1\s*$", "", body)
    return re.sub(r"`[^`\n]*`", "", body)


def _items(value: Any) -> list[Any]:
    return [] if value in (None, "", []) else value if isinstance(value, list) else [value]


def _is_time(value: Any) -> bool:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value.upper().replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def check_bundle(root: Path) -> list[Finding]:
    return list(_check(root.resolve()))


def _check(root: Path) -> Iterator[Finding]:
    if not (root / "index.md").is_file():
        yield Finding("warning", "okf-version", "There is no index.md that states okf_version.", "index.md")
    for path in sorted(root.rglob("*.md")):
        parts = path.relative_to(root).parts
        if any(p.startswith(".") for p in parts) or not path.resolve().is_relative_to(root):
            continue
        name = "/".join(parts)
        try:
            meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            yield Finding("error", "okf-encoding", f"{name} is not readable UTF-8: {exc}", name)
            continue
        except ValueError as exc:
            yield Finding("error", "okf-frontmatter", f"{name}: {exc}.", name)
            continue
        if path.name in ("index.md", "log.md"):
            yield from _reserved(name, meta, body)
        elif not meta or not isinstance(meta.get("type"), str) or not meta["type"].strip():
            yield Finding("warning", "okf-not-a-concept", f"{name} has no type, so readers will skip it.", name)
            continue
        else:
            yield from _concept(root, path, name, meta, body)
        yield from _links(root, path, name, body)


def _reserved(name: str, meta: dict[str, Any] | None, body: str) -> Iterator[Finding]:
    if name == "index.md":
        version = (meta or {}).get("okf_version")
        if not version:
            yield Finding("warning", "okf-version", "index.md does not state okf_version.", name)
        elif not isinstance(version, str):
            yield Finding("warning", "okf-version", "okf_version must be in quotes.", name)
    elif meta is not None:
        yield Finding("error", "okf-reserved-file", f"{name} must not have frontmatter.", name)
    if name.rpartition("/")[2] == "log.md":
        for heading in re.findall(r"(?m)^## +(.*?)\s*$", body):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", heading):
                yield Finding("error", "okf-reserved-file", f"{name}: {heading!r} is not a YYYY-MM-DD date.", name)


def _concept(root: Path, path: Path, name: str, meta: dict[str, Any], body: str) -> Iterator[Finding]:
    def warn(code: str, message: str) -> Finding:
        return Finding("warning", code, f"{name}: {message}", name)

    for key in ("title", "description"):
        if meta.get(key) is not None and not isinstance(meta[key], str):
            yield warn("okf-field", f"{key} is not text; put it in quotes.")
    status = meta.get("status")
    if status not in (None, "", *_STATUSES):
        yield warn("okf-field", f"status {status!r} is not draft, stable or deprecated.")
    if meta.get("stale_after") not in (None, "") and not _is_time(meta["stale_after"]):
        yield warn("okf-field", "stale_after is not a valid time.")
    generated = meta.get("generated")
    if generated and (not isinstance(generated, dict) or not generated.get("by")):
        yield warn("okf-field", "generated needs a 'by' value.")
    events = [("verified", v, True) for v in _items(meta.get("verified"))]
    if isinstance(generated, dict):
        events.append(("generated", generated, False))
    for key, event, needs_time in events:
        if not isinstance(event, dict) or (needs_time and not (event.get("by") and event.get("at"))):
            yield warn("okf-field", f"{key} needs 'by' and 'at' values; readers ignore this entry.")
        elif event.get("at") and not _is_time(event["at"]):
            yield warn("okf-field", f"{key} has an invalid time {event['at']!r}.")
    identifiers = set()
    for source in _items(meta.get("sources")):
        if not isinstance(source, dict) or not source.get("resource"):
            yield warn("okf-source", "a source has no resource; readers ignore it.")
            continue
        identifiers.add(str(source.get("id", "")))
        resource = str(source["resource"])
        if not re.search(r"\s", resource) and _missing(root, path, resource):
            yield warn("okf-source", f"the source {resource} is not in the bundle.")
    for footnote in sorted(set(_FOOTNOTE.findall(_prose(body))) - identifiers):
        yield warn("okf-source", f"footnote [^{footnote}] does not match the id of a source.")


def _missing(root: Path, path: Path, target: str) -> bool:
    """Whether an in-bundle reference points to nothing. Targets outside the bundle are never opened."""
    target = unquote(target.partition("#")[0].partition("?")[0])
    if not target or _SCHEME.match(target):
        return False
    resolved = (root / target.lstrip("/") if target.startswith("/") else path.parent / target).resolve()
    return not resolved.is_relative_to(root) or not resolved.exists()


def _links(root: Path, path: Path, name: str, body: str) -> Iterator[Finding]:
    for target in dict.fromkeys(_LINK.findall(_prose(body))):
        if _missing(root, path, target):
            yield Finding("warning", "okf-broken-link", f"{name} links to {target}, which is not in the bundle.", name)
