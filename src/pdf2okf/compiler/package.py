"""Reading and writing bundle directories. The only module that knows the file layout.

A "package" in this code is an Open Knowledge Format bundle plus the data folder ``.pdf2okf``.
"""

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

from .. import DATA_VERSION
from ..errors import InputError, PackageError
from ..extraction.reader import sha256_file
from ..models import (
    Chunk,
    DataModel,
    EntitiesFile,
    FileRecord,
    IndexFile,
    KnowledgeFile,
    Manifest,
    OptimizationReport,
    RelationshipsFile,
    TableFile,
)

M = TypeVar("M", bound=DataModel)
SUFFIX = ".okf"
SOURCE_FILE = "references/source.pdf"
DATA = ".pdf2okf"  # the format excludes names that start with a dot from the bundle
MANIFEST_FILE = f"{DATA}/manifest.json"
KNOWLEDGE_FILE = f"{DATA}/knowledge.json"
ENTITIES_FILE = f"{DATA}/entities.json"
RELATIONSHIPS_FILE = f"{DATA}/relationships.json"
INDEX_FILE = f"{DATA}/index.json"
OPTIMIZATION_FILE = f"{DATA}/optimization.json"
CHUNKS_FILE = f"{DATA}/chunks.jsonl"
RAW_TEXT_FILE = f"{DATA}/extracted.txt"
FULL_TEXT_FILE = f"{DATA}/full.md"
COMPACT_FILE = f"{DATA}/compact.md"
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
            raise PackageError(f"Bundle not found: {self.path}")
        if not self.path.is_dir() or not (self.path / MANIFEST_FILE).is_file():
            hint = "Convert the PDF first: pdf2okf convert <file.pdf>" if self.path.suffix.lower() == ".pdf" else None
            raise PackageError(f"Not a bundle made by pdf2okf (no {MANIFEST_FILE}): {self.path}", hint=hint)

    def file(self, relative: str) -> Path:
        """Resolve a path from inside the package, refusing anything that leaves it."""
        root = self.path.resolve()
        target = (root / relative).resolve()
        if not target.is_relative_to(root):
            raise PackageError(f"Refusing a path outside the bundle: {relative}")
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
            raise PackageError(f"{relative} does not match the schema: {describe_error(exc)}") from exc

    @cached_property
    def manifest(self) -> Manifest:
        try:
            raw = json.loads(self.read_text(MANIFEST_FILE))
        except json.JSONDecodeError as exc:
            raise PackageError(f"{MANIFEST_FILE} is not valid JSON: {exc}") from exc
        found = str(raw.get("data_version", "")) if isinstance(raw, dict) else ""
        if found and found.split(".")[0] != DATA_VERSION.split(".")[0]:
            raise PackageError(
                f"This bundle has pdf2okf data version {found}; this program reads {DATA_VERSION.split('.')[0]}.x.",
                hint="Upgrade pdf2okf, or convert the PDF again.",
            )
        return self.load(MANIFEST_FILE, Manifest)

    @cached_property
    def knowledge(self) -> KnowledgeFile:
        return self.load(KNOWLEDGE_FILE, KnowledgeFile)

    @cached_property
    def entities(self) -> EntitiesFile:
        return self.load(ENTITIES_FILE, EntitiesFile)

    @cached_property
    def relationships(self) -> RelationshipsFile:
        return self.load(RELATIONSHIPS_FILE, RelationshipsFile)

    @cached_property
    def index(self) -> IndexFile:
        return self.load(INDEX_FILE, IndexFile)

    @cached_property
    def optimization(self) -> OptimizationReport | None:
        return self.load(OPTIMIZATION_FILE, OptimizationReport) if self.file(OPTIMIZATION_FILE).exists() else None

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


def write_json(root: Path, relative: str, value: DataModel | dict[str, Any]) -> None:
    data = value.model_dump(mode="json") if isinstance(value, DataModel) else value
    write_text(root, relative, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def record_file(path: Path) -> FileRecord:
    return FileRecord(sha256=sha256_file(path), size_bytes=path.stat().st_size)


def record_files(root: Path) -> dict[str, FileRecord]:
    return {name: record_file(root / name) for name in list_files(root) if name != MANIFEST_FILE}


def resolve_output(source: Path, output: Path | None) -> Path:
    """``output`` may be the package itself (``*.okf``) or a folder to put it in."""
    if output is None:
        return source.with_suffix(SUFFIX)
    return output if output.suffix.lower() == SUFFIX else output / f"{source.stem}{SUFFIX}"


def check_target(target: Path, force: bool) -> None:
    if not target.exists():
        return
    if not (target / MANIFEST_FILE).is_file():
        raise InputError(f"{target} already exists and was not made by pdf2okf, so it will not be replaced.")
    if not force:
        raise InputError(f"{target} already exists.", hint="Use --force to replace it, or choose another --output.")
    try:
        known = OkfPackage(target).manifest.files
    except PackageError:
        return  # damaged; replacing it is the remedy
    present = [f for f in list_files(target) if f != MANIFEST_FILE]
    extra = [f for f in present if f not in known]
    if extra:
        raise InputError(
            f"{target} contains files that pdf2okf did not create: {', '.join(extra[:3])}.",
            hint="Move them elsewhere first; replacing the bundle would delete them.",
        )
    # People may correct concepts or record that they verified them. That work is not thrown away.
    edited = [f for f in present if not f.startswith(".") and sha256_file(target / f) != known[f].sha256]
    if edited:
        raise InputError(
            f"{target} was edited after the conversion: {', '.join(edited[:3])}.",
            hint="Rename the folder to keep the edits, or delete it if they are not needed.",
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


def update_manifest(package: OkfPackage, changed: tuple[str, ...]) -> None:
    """Record new checksums for ``changed`` only, so that edits to other files stay visible."""
    files = {**package.manifest.files, **{name: record_file(package.path / name) for name in changed}}
    manifest = package.manifest.model_copy(update={"files": files})
    write_json(package.path, MANIFEST_FILE, manifest)
    package.__dict__.pop("manifest", None)
