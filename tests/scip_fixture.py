"""Deterministic SCIP fixture encoder for tests and smoke evidence.

This is test-only protobuf construction; the product reader lives in
``scripts/scip_lookup.py`` and has no dependency on this module.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

SOURCE_SHA = "0123456789abcdef0123456789abcdef01234567"
PKG = "scip-typescript npm @alpha/fixture 1.0.0 "


def _varint(value: int) -> bytes:
    out = bytearray()
    if value < 0:
        raise ValueError("varint must be non-negative")
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _field_varint(field: int, value: int) -> bytes:
    return _varint((field << 3) | 0) + _varint(value)


def _field_bytes(field: int, payload: bytes) -> bytes:
    return _varint((field << 3) | 2) + _varint(len(payload)) + payload


def _field_str(field: int, value: str) -> bytes:
    return _field_bytes(field, value.encode("utf-8"))


def _packed_int(field: int, values: Iterable[int]) -> bytes:
    return _field_bytes(field, b"".join(_varint(value) for value in values))


def _relationship(symbol: str, *, is_reference: bool = False,
                  is_implementation: bool = False,
                  is_definition: bool = False) -> bytes:
    payload = _field_str(1, symbol)
    if is_reference:
        payload += _field_varint(2, 1)
    if is_implementation:
        payload += _field_varint(3, 1)
    if is_definition:
        payload += _field_varint(5, 1)
    return payload


def _symbol_info(symbol: str, display_name: str, kind: int,
                 relationships: Iterable[bytes] = ()) -> bytes:
    payload = _field_str(1, symbol)
    for relationship in relationships:
        payload += _field_bytes(4, relationship)
    payload += _field_varint(5, kind)
    if display_name:
        payload += _field_str(6, display_name)
    return payload


def _occurrence(symbol: str, line: int, start: int, end: int, roles: int,
                *, typed: bool = False) -> bytes:
    payload = b""
    if typed:
        typed_range = (_field_varint(1, line) + _field_varint(2, start)
                       + _field_varint(3, end))
        payload += _field_bytes(8, typed_range)
    else:
        payload += _packed_int(1, (line, start, end))
    payload += _field_str(2, symbol)
    if roles:
        payload += _field_varint(3, roles)
    return payload


def _document(path: str, language: str, occurrences: Iterable[bytes],
              symbols: Iterable[bytes]) -> bytes:
    payload = _field_str(1, path)
    for occurrence in occurrences:
        payload += _field_bytes(2, occurrence)
    for symbol in symbols:
        payload += _field_bytes(3, symbol)
    payload += _field_str(4, language)
    payload += _field_varint(6, 2)  # UTF16CodeUnitOffsetFromLineStart
    return payload


def build_tiny_scip(*, metadata: bool = True,
                    tool_name: str = "scip-typescript",
                    tool_version: str = "0.6.2",
                    imports: bool = True,
                    implementations: bool = True,
                    noncanonical_path: str | None = None) -> bytes:
    widget = PKG + "src/`core.ts`/Widget#"
    widget_render = PKG + "src/`core.ts`/Widget#render()."
    widget_load = PKG + "src/`core.ts`/Widget#load()."
    renderer = PKG + "src/`contracts.ts`/Renderer#"
    renderer_render = PKG + "src/`contracts.ts`/Renderer#render()."
    service = PKG + "src/`service.ts`/Service#"
    service_run = PKG + "src/`service.ts`/Service#run()."
    create_service = PKG + "src/`index.ts`/createService()."

    contracts_symbols = [
        _symbol_info(renderer, "Renderer", 21),
        _symbol_info(renderer_render, "render", 26,
                     [_relationship(renderer, is_definition=True)]),
    ]
    contracts_occ = [
        _occurrence(renderer, 0, 0, 30, 1),
        _occurrence(renderer_render, 1, 2, 20, 1),
    ]
    widget_relationships = ([_relationship(renderer, is_implementation=True)]
                            if implementations else [])
    render_relationships = ([_relationship(renderer_render, is_reference=True,
                                          is_implementation=True)]
                            if implementations else [])
    core_symbols = [
        _symbol_info(widget, "Widget", 7, widget_relationships),
        _symbol_info(widget_render, "render", 26, render_relationships),
        _symbol_info(widget_load, "load", 26),
    ]
    core_occ = [
        _occurrence(widget, 0, 0, 24, 1),
        _occurrence(widget_render, 1, 2, 24, 1),
        _occurrence(widget_load, 3, 2, 20, 1),
    ]
    service_symbols = [
        _symbol_info(service, "Service", 7),
        _symbol_info(service_run, "run", 26),
    ]
    service_occ = [
        _occurrence(widget, 0, 9, 15, 2 if imports else 0),  # import
        _occurrence(service, 2, 0, 24, 1),
        _occurrence(service_run, 3, 2, 22, 1),
        _occurrence(widget_render, 5, 4, 18, 8),    # read reference
        _occurrence(renderer, 6, 4, 12, 0),          # plain reference
        _occurrence(widget_load, 7, 4, 17, 8, typed=True),
    ]
    index_symbols = [_symbol_info(create_service, "createService", 17)]
    index_occ = [
        _occurrence(service, 0, 9, 15, 2 if imports else 0),          # import
        _occurrence(create_service, 1, 0, 25, 1),
        _occurrence(service_run, 2, 4, 15, 8),
        _occurrence(widget, 3, 4, 10, 8),
    ]
    documents = [
        _document(noncanonical_path or "src/contracts.ts", "TypeScript",
                  contracts_occ, contracts_symbols),
        _document("src/core.ts", "TypeScript", core_occ, core_symbols),
        _document("src/service.ts", "TypeScript", service_occ, service_symbols),
        _document("src/index.ts", "TypeScript", index_occ, index_symbols),
    ]
    payload = b""
    if metadata:
        tool = _field_str(1, tool_name) + _field_str(2, tool_version)
        meta = (_field_varint(1, 0) + _field_bytes(2, tool)
                + _field_str(3, "file:///fixture") + _field_varint(4, 1))
        payload += _field_bytes(1, meta)
    for document in documents:
        payload += _field_bytes(2, document)
    return payload


CRITICAL_ANCHORS = {
    "schema": "alpha-wiki.scip-critical-anchors/v1",
    "queries": [
        {
            "id": "widget-render",
            "symbol": "Widget#render()",
            "kinds": ["definitions", "references"],
            "expected": [
                {"path": "src/core.ts", "line": 2},
                {"path": "src/service.ts", "line": 6},
            ],
        },
        {
            "id": "renderer-render-implementation",
            "symbol": "Renderer#render()",
            "kinds": ["definitions", "references", "implementations"],
            "expected": [
                {"path": "src/contracts.ts", "line": 2},
                {"path": "src/core.ts", "line": 2},
            ],
        },
        {
            "id": "widget-import-and-cross-file",
            "symbol": "Widget#",
            "kinds": ["definitions", "references"],
            "expected": [
                {"path": "src/core.ts", "line": 1},
                {"path": "src/service.ts", "line": 1},
                {"path": "src/index.ts", "line": 4},
            ],
        },
        {
            "id": "service-import-and-definition",
            "symbol": "Service#",
            "kinds": ["definitions", "references"],
            "expected": [
                {"path": "src/service.ts", "line": 3},
                {"path": "src/index.ts", "line": 1},
            ],
        },
        {
            "id": "service-run",
            "symbol": "Service#run()",
            "kinds": ["definitions", "references"],
            "expected": [
                {"path": "src/service.ts", "line": 4},
                {"path": "src/index.ts", "line": 3},
            ],
        },
    ],
}


def write_fixture(directory: Path, *, source_sha: str = SOURCE_SHA,
                  with_sidecar: bool = True,
                  scip_bytes: bytes | None = None) -> dict[str, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    scip_path = directory / "tiny.scip"
    scip_path.write_bytes(scip_bytes if scip_bytes is not None else build_tiny_scip())
    digest = hashlib.sha256(scip_path.read_bytes()).hexdigest()
    paths = {"scip": scip_path, "dataset": directory / "anchors.json"}
    paths["dataset"].write_text(json.dumps(CRITICAL_ANCHORS, indent=2) + "\n")
    if with_sidecar:
        meta_path = directory / "tiny.scip.meta.json"
        meta_path.write_text(json.dumps({
            "schema": "x2b.scip-artifact/v1",
            "tool": "@sourcegraph/scip-typescript",
            "toolVersion": "0.6.2",
            "sourceSha": source_sha,
            "artifact": {"sha256": digest, "bytes": scip_path.stat().st_size},
        }, indent=2) + "\n")
        paths["meta"] = meta_path
    return paths
