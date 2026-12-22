"""JSON Schema for the files in ``.pdf2okf``, for programs that do not use Python."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from .. import DATA_VERSION
from ..models import PACKAGE_JSON_MODELS, Chunk, TableFile


def build_schema() -> dict[str, Any]:
    models: list[type[BaseModel]] = [*PACKAGE_JSON_MODELS.values(), TableFile, Chunk]
    _, defs = models_json_schema([(m, "validation") for m in models], ref_template="#/$defs/{model}")
    files = {name: {"$ref": f"#/$defs/{model.__name__}"} for name, model in PACKAGE_JSON_MODELS.items()}
    files[".pdf2okf/tables/*.json"] = {"$ref": "#/$defs/TableFile"}
    files[".pdf2okf/chunks.jsonl#line"] = {"$ref": "#/$defs/Chunk"}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://github.com/Mehranumr/PDF2OKF/schemas/pdf2okf-data-{DATA_VERSION}.schema.json",
        "title": f"PDF2OKF data files {DATA_VERSION}",
        "description": (
            "These files are not part of the Open Knowledge Format bundle. "
            "Validate one file against '#/properties/<file name>', or an object that maps "
            "file names to parsed contents against the whole schema."
        ),
        "type": "object",
        "properties": files,
        "$defs": defs["$defs"],
    }
