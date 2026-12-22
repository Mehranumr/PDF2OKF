"""Reading and writing package directories. The only module that knows the file layout."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from functools import cached_property
from pathlib import Path
from typing import Any, TypeVar

from pydantic import ValidationError

from .. import OKF_SPEC_VERSION
from ..errors import InputError, PackageError
from ..extraction.reader import sha256_file
from ..models import (
    Chunk,
    EntitiesFile,
    FileRecord,
    IndexFile,
    KnowledgeFile,
    Manifest,
    OkfModel,
    OptimizationReport,
    RelationshipsFile,
    TableFile,
)

M = TypeVar("M", bound=OkfModel)
SUFFIX = ".okf"
CHUNKS_FILE = "chunks/chunks.jsonl"
RAW_TEXT_FILE = "original/extracted.txt"
SOURCE_FILE = "original/source.pdf"
PAGE_SEPARATOR = "\f"


def describe_error(exc: ValidationError) -> str:
    first = exc.errors()[0]
    where = ".".join(str(x) for x in first["loc"]) or "top level"
    more = f" (and {exc.error_count() - 1} more)" if exc.error_count() > 1 else ""
    return f"{where}: {first['msg']}{more}"


class OkfPackage:
    """Read access to a package. Files are parsed on first use."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise PackageError(f"Package not found: {self.path}")
        if not self.path.is_dir() or not (self.path / "manifest.json").is_file():
            hint = "Convert the PDF first: pdf2okf convert <file.pdf>" if self.path.suffix.lower() == ".pdf" else None
            raise PackageError(f"Not an OKF package (no manifest.json): {self.path}", hint=hint)

    def file(self, relative: str) -> Path:
        """Resolve a path from inside the package, refusing anything that leaves it."""
        root = self.path.resolve()
        target = (root / relative).resolve()
        if not target.is_relative_to(root):
            raise PackageError(f"Refusing a path outside the package: {relative}")
        return target

    def read_text(self, relative: str) -> str:
        try:
            # newline="" keeps form feeds and line ends exactly as written.
            with self.file(relative).open(encoding="utf-8", newline="") as handle:
                return handle.read()
        except FileNotFoundError as exc:
            raise PackageError(f"{relative} is missing from {self.path}") from exc
        except (UnicodeDecodeError, OSError) as exc:
            raise PackageError(f"{relative} could not be read: {exc}") from exc

    def load(self, relative: str, model: type[M]) -> M:
        try:
            return model.model_validate(json.loads(self.read_text(relative)))
        except json.JSONDecodeError as exc:
            raise PackageError(f"{relative} is not valid JSON: {exc}") from exc
        except ValidationError as exc:
            raise PackageError(f"{relative} does not match the OKF schema: {describe_error(exc)}") from exc

    @cached_property
    def manifest(self) -> Manifest:
        try:
            raw = json.loads(self.read_text("manifest.json"))
        except json.JSONDecodeError as exc:
            raise PackageError(f"manifest.json is not valid JSON: {exc}") from exc
        found = str(raw.get("okf_spec_version", "")) if isinstance(raw, dict) else ""
        if found and found.split(".")[0] != OKF_SPEC_VERSION.split(".")[0]:
            raise PackageError(
                f"This package uses OKF {found}; this version reads {OKF_SPEC_VERSION.split('.')[0]}.x.",
                hint="Upgrade pdf2okf, or convert the PDF again.",
            )
        return self.load("manifest.json", Manifest)

    @cached_property
    def knowledge(self) -> KnowledgeFile:
        return self.load("knowledge.json", KnowledgeFile)

    @cached_property
    def entities(self) -> EntitiesFile:
        return self.load("entities.json", EntitiesFile)

    @cached_property
    def relationships(self) -> RelationshipsFile:
        return self.load("relationships.json", RelationshipsFile)

    @cached_property
    def index(self) -> IndexFile:
        return self.load("index.json", IndexFile)

    @cached_property
    def optimization(self) -> OptimizationReport | None:
        return self.load("optimization.json", OptimizationReport) if self.file("optimization.json").exists() else None

    def table(self, data_file: str) -> TableFile:
        return self.load(data_file, TableFile)

    def iter_chunks(self) -> Iterator[Chunk]:
        path = self.file(CHUNKS_FILE)
        if not path.is_file():
            raise PackageError(f"{CHUNKS_FILE} is missing from {self.path}")
        with path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                try:
                    yield Chunk.model_validate_json(line)
                except ValidationError as exc:
                    raise PackageError(f"{CHUNKS_FILE} line {number}: {describe_error(exc)}") from exc

    @cached_property
    def chunks(self) -> list[Chunk]:
        return list(self.iter_chunks())

    def raw_pages(self) -> dict[int, str]:
        return dict(enumerate(self.read_text(RAW_TEXT_FILE).split(PAGE_SEPARATOR), 1))


def list_files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def write_text(root: Path, relative: str, text: str) -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def write_json(root: Path, relative: str, value: OkfModel | dict[str, Any]) -> None:
    data = value.model_dump(mode="json") if isinstance(value, OkfModel) else value
    write_text(root, relative, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def record_files(root: Path) -> dict[str, FileRecord]:
    return {
        name: FileRecord(sha256=sha256_file(root / name), size_bytes=(root / name).stat().st_size)
        for name in list_files(root)
        if name != "manifest.json"
    }


def resolve_output(source: Path, output: Path | None) -> Path:
    """``output`` may be the package itself (``*.okf``) or a folder to put it in."""
    if output is None:
        return source.with_suffix(SUFFIX)
    return output if output.suffix.lower() == SUFFIX else output / f"{source.stem}{SUFFIX}"


def check_target(target: Path, force: bool) -> None:
    if not target.exists():
        return
    if not (target / "manifest.json").is_file():
        raise InputError(f"{target} already exists and is not an OKF package, so it will not be replaced.")
    if not force:
        raise InputError(f"{target} already exists.", hint="Use --force to replace it, or choose another --output.")
    try:
        known = {*OkfPackage(target).manifest.files, "manifest.json"}
    except PackageError:
        known = None
    extra = [f for f in list_files(target) if known is not None and f not in known]
    if extra:
        raise InputError(
            f"{target} contains files that pdf2okf did not create: {', '.join(extra[:3])}.",
            hint="Move them elsewhere first; replacing the package would delete them.",
        )


@contextlib.contextmanager
def staged_package(target: Path, force: bool) -> Iterator[Path]:
    """Build in a sibling directory and swap it in, so a crash never leaves half a package."""
    check_target(target, force)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.stem}-", suffix=".tmp", dir=target.parent))
    try:
        yield staging
        if target.exists():
            backup = staging.with_suffix(".old")
            os.replace(target, backup)
            try:
                os.replace(staging, target)
            except OSError:
                os.replace(backup, target)
                raise
            shutil.rmtree(backup, ignore_errors=True)
        else:
            os.replace(staging, target)
    except OSError as exc:
        raise PackageError(f"The package could not be written to {target}: {exc}") from exc
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def update_manifest(package: OkfPackage) -> None:
    """Record new checksums after files were added or changed."""
    manifest = package.manifest.model_copy(update={"files": record_files(package.path)})
    write_json(package.path, "manifest.json", manifest)
    package.__dict__.pop("manifest", None)
