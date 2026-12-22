"""JSON Schema for every JSON file in a package, for consumers that do not use Python."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from .. import OKF_SPEC_VERSION
from ..models import PACKAGE_JSON_MODELS, Chunk, TableFile


def build_schema() -> dict[str, Any]:
    models: list[type[BaseModel]] = [*PACKAGE_JSON_MODELS.values(), TableFile, Chunk]
    _, defs = models_json_schema([(m, "validation") for m in models], ref_template="#/$defs/{model}")
    files = {name: {"$ref": f"#/$defs/{model.__name__}"} for name, model in PACKAGE_JSON_MODELS.items()}
    files["tables/*.json"] = {"$ref": "#/$defs/TableFile"}
    files["chunks/chunks.jsonl#line"] = {"$ref": "#/$defs/Chunk"}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://github.com/Mehranumr/PDF2OKF/schemas/okf-{OKF_SPEC_VERSION}.schema.json",
        "title": f"Optimized Knowledge Format {OKF_SPEC_VERSION}",
        "description": (
            "Validate one package file against '#/properties/<file name>', or an object that maps "
            "file names to parsed contents against the whole schema."
        ),
        "type": "object",
        "properties": files,
        "$defs": defs["$defs"],
    }
