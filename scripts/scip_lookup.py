#!/usr/bin/env python3
"""Dependency-free direct SCIP lookup and qualification.

The reader implements the subset of the SCIP protobuf stream needed for local
code navigation: metadata, documents, occurrences, symbol information and
symbol relationships. It never calls SpannerCG, Omni, a cloud database, or a
model provider. SCIP supplies definitions, symbol identity, references,
implementations, import occurrences and cross-file navigation; it does not
supply a complete call graph.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
import re
import sys
from typing import Any, Iterable

SCHEMA = "alpha-wiki.scip-lookup/v1"
QUALIFICATION_SCHEMA = "alpha-wiki.scip-qualification/v1"
CAPABILITIES_SCHEMA = "alpha-wiki.native-scip-capabilities/v1"
ANCHOR_DATASET_SCHEMA = "alpha-wiki.scip-critical-anchors/v1"
DECISION_QUALIFIED = "NATIVE_SCIP_QUALIFIED"
DECISION_NOT_QUALIFIED = "NATIVE_SCIP_NOT_QUALIFIED"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
PROVENANCE = "scip"
LIMITATIONS = {
    "full_call_graph": False,
    "note": ("SCIP provides symbol definitions, references, implementations, "
             "import occurrences and cross-file navigation; it does not prove "
             "a complete runtime or static call graph."),
}
EXCEPTION_CLASSES = {
    "EX-01": "AUTH_REQUIRED",
    "EX-02": "EXTERNAL_DEPENDENCY",
    "EX-03": "BUDGET_LIMIT",
    "EX-04": "STALE_OR_CONFLICT",
    "EX-05": "OPTIONAL_PROVIDER_UNAVAILABLE",
    "EX-06": "VERIFICATION_FAILED",
    "EX-07": "INTEGRITY_VIOLATION",
    "EX-08": "SAFETY_OR_PERMISSION",
}

# SymbolInformation.Kind (SCIP 0.10). Unknown values fall back to the number.
KINDS = {
    0: "UnspecifiedKind", 1: "Array", 2: "Assertion", 3: "AssociatedType",
    4: "Attribute", 5: "Axiom", 6: "Boolean", 7: "Class", 8: "Constant",
    9: "Constructor", 10: "DataFamily", 11: "Enum", 12: "EnumMember",
    13: "Event", 14: "Fact", 15: "Field", 16: "File", 17: "Function",
    18: "Getter", 19: "Grammar", 20: "Instance", 21: "Interface",
    22: "Key", 23: "Lang", 24: "Lemma", 25: "Macro", 26: "Method",
    27: "MethodReceiver", 28: "Message", 29: "Module", 30: "Namespace",
    31: "Null", 32: "Number", 33: "Object", 34: "Operator", 35: "Package",
    36: "PackageObject", 37: "Parameter", 38: "ParameterLabel", 39: "Pattern",
    40: "Predicate", 41: "Property", 42: "Protocol", 43: "Quasiquoter",
    44: "SelfParameter", 45: "Setter", 46: "Signature", 47: "Subscript",
    48: "String", 49: "Struct", 50: "Tactic", 51: "Theorem",
    52: "ThisParameter", 53: "Trait", 54: "Type", 55: "TypeAlias",
    56: "TypeClass", 57: "TypeFamily", 58: "TypeParameter", 59: "Union",
    60: "Value", 61: "Variable", 62: "Contract", 63: "Error",
    64: "Library", 65: "Modifier", 66: "AbstractMethod",
    67: "MethodSpecification", 68: "ProtocolMethod", 69: "PureVirtualMethod",
    70: "TraitMethod", 71: "TypeClassMethod", 72: "Accessor", 73: "Delegate",
    74: "MethodAlias", 75: "SingletonClass", 76: "SingletonMethod",
    77: "StaticDataMember", 78: "StaticEvent", 79: "StaticField",
    80: "StaticMethod", 81: "StaticProperty", 82: "StaticVariable",
    84: "Extension", 85: "Mixin", 86: "Concept",
}


class ScipError(ValueError):
    """Malformed, unsupported, or unbound SCIP input."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_source_sha(value: str | None) -> str:
    if not isinstance(value, str) or not SHA_RE.fullmatch(value):
        raise ScipError("source SHA must be a full lowercase 40-hex Git SHA")
    return value


def is_canonical_path(path: str) -> bool:
    """Return True for a canonical repository-relative POSIX path."""
    if not isinstance(path, str) or not path:
        return False
    if path.startswith("/") or "\\" in path or "\x00" in path:
        return False
    if re.match(r"^[A-Za-z]:", path):
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def canonical_path(path: str) -> str:
    if not is_canonical_path(path):
        raise ScipError(f"noncanonical SCIP source path: {path!r}")
    return path


class WireReader:
    """Bounded protobuf wire reader with explicit end-of-buffer checks."""

    __slots__ = ("buffer", "pos", "end")

    def __init__(self, buffer: bytes | memoryview, pos: int = 0, end: int | None = None):
        self.buffer = memoryview(buffer)
        self.pos = pos
        self.end = len(buffer) if end is None else end
        if pos < 0 or self.end < pos or self.end > len(buffer):
            raise ScipError("invalid SCIP wire bounds")

    @property
    def done(self) -> bool:
        return self.pos >= self.end

    def _byte(self) -> int:
        if self.pos >= self.end:
            raise ScipError("truncated SCIP varint")
        value = self.buffer[self.pos]
        self.pos += 1
        return int(value)

    def varint(self) -> int:
        result = 0
        shift = 0
        while True:
            byte = self._byte()
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return result
            shift += 7
            if shift > 63:
                raise ScipError("SCIP varint exceeds 64 bits")

    def tag(self) -> tuple[int, int]:
        tag = self.varint()
        field_number = tag >> 3
        wire_type = tag & 7
        if field_number == 0:
            raise ScipError("invalid SCIP field number 0")
        return field_number, wire_type

    def length(self) -> int:
        length = self.varint()
        if length < 0 or self.pos + length > self.end:
            raise ScipError("truncated SCIP length-delimited field")
        return length

    def bytes(self) -> memoryview:
        length = self.length()
        start = self.pos
        self.pos += length
        return self.buffer[start:self.pos]

    def sub(self) -> "WireReader":
        length = self.length()
        start = self.pos
        self.pos += length
        return WireReader(self.buffer, start, start + length)

    def text(self) -> str:
        try:
            return bytes(self.bytes()).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ScipError("SCIP string field is not valid UTF-8") from exc

    def skip(self, wire_type: int) -> None:
        if wire_type == 0:
            self.varint()
        elif wire_type == 1:
            self._advance(8)
        elif wire_type == 2:
            self._advance(self.length())
        elif wire_type == 5:
            self._advance(4)
        else:
            raise ScipError(f"unsupported SCIP wire type {wire_type}")

    def _advance(self, amount: int) -> None:
        if amount < 0 or self.pos + amount > self.end:
            raise ScipError("truncated SCIP fixed field")
        self.pos += amount

    def packed_varints(self) -> list[int]:
        sub = self.sub()
        values: list[int] = []
        while not sub.done:
            values.append(sub.varint())
        return values


@dataclass(frozen=True, slots=True)
class ScipRange:
    start_line: int
    start_character: int
    end_line: int
    end_character: int

    def as_list(self) -> list[int]:
        return [self.start_line, self.start_character, self.end_line, self.end_character]

    @property
    def line_1based(self) -> int:
        return self.start_line + 1

    def covers_line_0based(self, line: int) -> bool:
        return self.start_line <= line <= self.end_line


def _read_single_line_range(reader: WireReader) -> ScipRange:
    line = start = end = 0
    while not reader.done:
        field, wire = reader.tag()
        if field == 1 and wire == 0:
            line = reader.varint()
        elif field == 2 and wire == 0:
            start = reader.varint()
        elif field == 3 and wire == 0:
            end = reader.varint()
        else:
            reader.skip(wire)
    return ScipRange(line, start, line, end)


def _read_multi_line_range(reader: WireReader) -> ScipRange:
    start_line = start_char = end_line = end_char = 0
    while not reader.done:
        field, wire = reader.tag()
        if field == 1 and wire == 0:
            start_line = reader.varint()
        elif field == 2 and wire == 0:
            start_char = reader.varint()
        elif field == 3 and wire == 0:
            end_line = reader.varint()
        elif field == 4 and wire == 0:
            end_char = reader.varint()
        else:
            reader.skip(wire)
    return ScipRange(start_line, start_char, end_line, end_char)


def _range_from_ints(values: list[int]) -> ScipRange | None:
    if not values:
        return None
    if len(values) == 3:
        return ScipRange(values[0], values[1], values[0], values[2])
    if len(values) == 4:
        return ScipRange(values[0], values[1], values[2], values[3])
    raise ScipError(f"invalid SCIP range arity {len(values)}")


@dataclass(frozen=True, slots=True)
class Relationship:
    symbol: str
    is_reference: bool = False
    is_implementation: bool = False
    is_type_definition: bool = False
    is_definition: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "is_reference": self.is_reference,
            "is_implementation": self.is_implementation,
            "is_type_definition": self.is_type_definition,
            "is_definition": self.is_definition,
        }


@dataclass(frozen=True, slots=True)
class SymbolInfo:
    symbol: str
    display_name: str = ""
    kind: int = 0
    documentation: tuple[str, ...] = ()
    relationships: tuple[Relationship, ...] = ()
    enclosing_symbol: str = ""

    @property
    def kind_name(self) -> str:
        return KINDS.get(self.kind, f"Kind{self.kind}")


@dataclass(frozen=True, slots=True)
class Occurrence:
    path: str
    range: ScipRange
    symbol: str = ""
    symbol_roles: int = 0
    syntax_kind: int = 0
    enclosing_range: ScipRange | None = None

    @property
    def is_definition(self) -> bool:
        return bool(self.symbol_roles & 1)

    @property
    def is_import(self) -> bool:
        return bool(self.symbol_roles & 2)

    @property
    def is_reference(self) -> bool:
        return bool(self.symbol) and not self.is_definition

    def role_names(self) -> list[str]:
        names: list[str] = []
        for bit, name in ((1, "definition"), (2, "import"), (4, "write"),
                          (8, "read"), (16, "generated"), (32, "test"),
                          (64, "forward_definition")):
            if self.symbol_roles & bit:
                names.append(name)
        return names


@dataclass(slots=True)
class Document:
    relative_path: str
    language: str = ""
    position_encoding: int = 0
    occurrences: list[Occurrence] = field(default_factory=list)
    symbols: list[SymbolInfo] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Metadata:
    version: int = 0
    tool_name: str = ""
    tool_version: str = ""
    tool_arguments: tuple[str, ...] = ()
    project_root: str = ""
    text_document_encoding: int = 0


def _read_relationship(reader: WireReader) -> Relationship:
    symbol = ""
    is_reference = is_implementation = is_type_definition = is_definition = False
    while not reader.done:
        field, wire = reader.tag()
        if field == 1 and wire == 2:
            symbol = reader.text()
        elif field == 2 and wire == 0:
            is_reference = bool(reader.varint())
        elif field == 3 and wire == 0:
            is_implementation = bool(reader.varint())
        elif field == 4 and wire == 0:
            is_type_definition = bool(reader.varint())
        elif field == 5 and wire == 0:
            is_definition = bool(reader.varint())
        else:
            reader.skip(wire)
    return Relationship(symbol, is_reference, is_implementation,
                        is_type_definition, is_definition)


def _read_symbol_info(reader: WireReader) -> SymbolInfo:
    symbol = ""
    display_name = ""
    kind = 0
    documentation: list[str] = []
    relationships: list[Relationship] = []
    enclosing = ""
    while not reader.done:
        field, wire = reader.tag()
        if field == 1 and wire == 2:
            symbol = reader.text()
        elif field == 3 and wire == 2:
            documentation.append(reader.text())
        elif field == 4 and wire == 2:
            relationships.append(_read_relationship(reader.sub()))
        elif field == 5 and wire == 0:
            kind = reader.varint()
        elif field == 6 and wire == 2:
            display_name = reader.text()
        elif field == 8 and wire == 2:
            enclosing = reader.text()
        else:
            reader.skip(wire)
    return SymbolInfo(symbol, display_name, kind, tuple(documentation),
                      tuple(relationships), enclosing)


def _read_occurrence(reader: WireReader, path: str) -> Occurrence:
    raw_range: list[int] = []
    typed_range: ScipRange | None = None
    raw_enclosing: list[int] = []
    typed_enclosing: ScipRange | None = None
    symbol = ""
    roles = 0
    syntax_kind = 0
    while not reader.done:
        field, wire = reader.tag()
        if field == 1:
            if wire == 2:
                raw_range.extend(reader.packed_varints())
            elif wire == 0:
                raw_range.append(reader.varint())
            else:
                raise ScipError("invalid SCIP occurrence range wire type")
        elif field == 2 and wire == 2:
            symbol = reader.text()
        elif field == 3 and wire == 0:
            roles = reader.varint()
        elif field == 5 and wire == 0:
            syntax_kind = reader.varint()
        elif field == 7:
            if wire == 2:
                raw_enclosing.extend(reader.packed_varints())
            elif wire == 0:
                raw_enclosing.append(reader.varint())
            else:
                raise ScipError("invalid SCIP occurrence enclosing_range wire type")
        elif field == 8 and wire == 2:
            typed_range = _read_single_line_range(reader.sub())
        elif field == 9 and wire == 2:
            typed_range = _read_multi_line_range(reader.sub())
        elif field == 10 and wire == 2:
            typed_enclosing = _read_single_line_range(reader.sub())
        elif field == 11 and wire == 2:
            typed_enclosing = _read_multi_line_range(reader.sub())
        else:
            reader.skip(wire)
    range_value = typed_range or _range_from_ints(raw_range)
    if range_value is None:
        raise ScipError("SCIP occurrence has no source range")
    if (range_value.start_line < 0 or range_value.start_character < 0
            or range_value.end_line < range_value.start_line
            or range_value.end_character < 0):
        raise ScipError("SCIP occurrence has negative or inverted range")
    enclosing = typed_enclosing or _range_from_ints(raw_enclosing)
    return Occurrence(path, range_value, symbol, roles, syntax_kind, enclosing)


def _read_document(reader: WireReader) -> Document:
    path = ""
    language = ""
    position_encoding = 0
    occurrences: list[Occurrence] = []
    symbols: list[SymbolInfo] = []
    while not reader.done:
        field, wire = reader.tag()
        if field == 1 and wire == 2:
            path = reader.text()
        elif field == 2 and wire == 2:
            occurrences.append(_read_occurrence(reader.sub(), path))
        elif field == 3 and wire == 2:
            symbols.append(_read_symbol_info(reader.sub()))
        elif field == 4 and wire == 2:
            language = reader.text()
        elif field == 6 and wire == 0:
            position_encoding = reader.varint()
        else:
            reader.skip(wire)
    if not path:
        raise ScipError("SCIP document has no relative_path")
    # Occurrences were parsed while relative_path was still empty if documents
    # emit occurrences before the path field. Rebind them after parsing.
    if occurrences and occurrences[0].path != path:
        occurrences = [Occurrence(path, occ.range, occ.symbol, occ.symbol_roles,
                                  occ.syntax_kind, occ.enclosing_range)
                       for occ in occurrences]
    return Document(path, language, position_encoding, occurrences, symbols)


def _read_metadata(reader: WireReader) -> Metadata:
    version = 0
    tool_name = tool_version = project_root = ""
    tool_arguments: list[str] = []
    encoding = 0
    while not reader.done:
        field, wire = reader.tag()
        if field == 1 and wire == 0:
            version = reader.varint()
        elif field == 2 and wire == 2:
            tool = reader.sub()
            while not tool.done:
                tfield, twire = tool.tag()
                if tfield == 1 and twire == 2:
                    tool_name = tool.text()
                elif tfield == 2 and twire == 2:
                    tool_version = tool.text()
                elif tfield == 3 and twire == 2:
                    tool_arguments.append(tool.text())
                else:
                    tool.skip(twire)
        elif field == 3 and wire == 2:
            project_root = reader.text()
        elif field == 4 and wire == 0:
            encoding = reader.varint()
        else:
            reader.skip(wire)
    return Metadata(version, tool_name, tool_version, tuple(tool_arguments),
                    project_root, encoding)


@dataclass(slots=True)
class ScipIndex:
    metadata: Metadata
    documents: list[Document]
    external_symbols: list[SymbolInfo]
    artifact_path: str = ""
    artifact_sha256: str = ""
    artifact_bytes: int = 0
    invalid_paths: list[str] = field(default_factory=list)
    _by_path: dict[str, Document] = field(default_factory=dict, repr=False)
    _by_symbol: dict[str, list[Occurrence]] = field(default_factory=dict, repr=False)
    _symbol_info: dict[str, list[SymbolInfo]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._by_path = {doc.relative_path: doc for doc in self.documents}
        self._by_symbol = {}
        self._symbol_info = {}
        for doc in self.documents:
            for occurrence in doc.occurrences:
                if occurrence.symbol:
                    self._by_symbol.setdefault(occurrence.symbol, []).append(occurrence)
            for symbol in doc.symbols:
                self._symbol_info.setdefault(symbol.symbol, []).append(symbol)
        for symbol in self.external_symbols:
            self._symbol_info.setdefault(symbol.symbol, []).append(symbol)

    @classmethod
    def parse(cls, data: bytes, *, artifact_path: str = "",
              artifact_sha256: str = "", strict_paths: bool = True) -> "ScipIndex":
        if not data:
            raise ScipError("SCIP artifact is empty")
        reader = WireReader(data)
        metadata: Metadata | None = None
        documents: list[Document] = []
        external: list[SymbolInfo] = []
        while not reader.done:
            field, wire = reader.tag()
            if field == 1 and wire == 2:
                metadata = _read_metadata(reader.sub())
            elif field == 2 and wire == 2:
                documents.append(_read_document(reader.sub()))
            elif field == 3 and wire == 2:
                external.append(_read_symbol_info(reader.sub()))
            else:
                reader.skip(wire)
        if metadata is None:
            metadata = Metadata()
        invalid = [doc.relative_path for doc in documents
                   if not is_canonical_path(doc.relative_path)]
        if invalid and strict_paths:
            raise ScipError(f"noncanonical SCIP source path: {invalid[0]!r}")
        if not documents:
            raise ScipError("SCIP artifact contains no documents")
        return cls(metadata, documents, external, artifact_path,
                   artifact_sha256 or sha256_bytes(data), len(data), invalid)

    @classmethod
    def from_file(cls, path: Path, *, strict_paths: bool = True) -> "ScipIndex":
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ScipError(f"cannot read SCIP artifact: {path}") from exc
        return cls.parse(data, artifact_path=str(path),
                         artifact_sha256=sha256_bytes(data),
                         strict_paths=strict_paths)

    @property
    def source(self) -> dict[str, Any]:
        return {
            "artifact": self.artifact_path,
            "artifact_sha256": self.artifact_sha256,
            "bytes": self.artifact_bytes,
            "project_root": self.metadata.project_root,
            "tool": {
                "name": self.metadata.tool_name,
                "version": self.metadata.tool_version,
                "arguments": list(self.metadata.tool_arguments),
            },
            "documents": len(self.documents),
        }

    def symbol_info(self, symbol: str) -> list[SymbolInfo]:
        return list(self._symbol_info.get(symbol, ()))

    def all_symbol_infos(self) -> Iterable[SymbolInfo]:
        for doc in self.documents:
            yield from doc.symbols
        yield from self.external_symbols

    def find_symbols(self, query: str) -> list[str]:
        """Resolve an exact SCIP symbol, or a unique suffix/display name."""
        if not query:
            return []
        if query in self._by_symbol or query in self._symbol_info:
            return [query]
        exact: list[str] = []
        suffix_matches: list[str] = []
        normalized_query = query.rstrip(".")
        for symbol in sorted(set(self._by_symbol) | set(self._symbol_info)):
            if symbol == query:
                exact.append(symbol)
                continue
            normalized_symbol = symbol.rstrip(".")
            tail = normalized_symbol.rsplit("/", 1)[-1]
            if (symbol.endswith(query) or normalized_symbol.endswith(normalized_query)
                    or tail == normalized_query):
                suffix_matches.append(symbol)
                continue
            for info in self._symbol_info.get(symbol, ()):
                if info.display_name and info.display_name == normalized_query:
                    suffix_matches.append(symbol)
                    break
        return exact or sorted(set(suffix_matches))

    def definitions(self, symbol: str) -> list[Occurrence]:
        return sorted((occ for occ in self._by_symbol.get(symbol, ())
                       if occ.is_definition),
                      key=lambda occ: (occ.path, occ.range.start_line,
                                       occ.range.start_character))

    def references(self, symbol: str) -> list[Occurrence]:
        return sorted((occ for occ in self._by_symbol.get(symbol, ())
                       if occ.is_reference),
                      key=lambda occ: (occ.path, occ.range.start_line,
                                       occ.range.start_character))

    def imports(self, symbol: str) -> list[Occurrence]:
        return sorted((occ for occ in self._by_symbol.get(symbol, ())
                       if occ.is_import),
                      key=lambda occ: (occ.path, occ.range.start_line,
                                       occ.range.start_character))

    def implementations(self, symbol: str) -> list[tuple[str, list[Occurrence], list[Relationship]]]:
        found: dict[str, list[Relationship]] = {}
        for info in self.all_symbol_infos():
            for relationship in info.relationships:
                if relationship.symbol == symbol and relationship.is_implementation:
                    found.setdefault(info.symbol, []).append(relationship)
        result = []
        for implementing in sorted(found):
            result.append((implementing, self.definitions(implementing), found[implementing]))
        return result

    def cross_file_references(self, symbol: str) -> list[Occurrence]:
        definition_paths = {occ.path for occ in self.definitions(symbol)}
        if not definition_paths:
            return []
        return [occ for occ in self.references(symbol)
                if occ.path not in definition_paths]

    def anchor(self, occurrence: Occurrence, source_sha: str) -> dict[str, Any]:
        return {
            "path": canonical_path(occurrence.path),
            "line": occurrence.range.line_1based,
            "range": occurrence.range.as_list(),
            "symbol": occurrence.symbol,
            "symbol_roles": occurrence.symbol_roles,
            "roles": occurrence.role_names(),
            "is_definition": occurrence.is_definition,
            "is_reference": occurrence.is_reference,
            "is_import": occurrence.is_import,
            "provenance": PROVENANCE,
            "source_sha": source_sha,
            "artifact_sha256": self.artifact_sha256,
        }

    def symbol_block(self, symbol: str, source_sha: str) -> dict[str, Any]:
        infos = self.symbol_info(symbol)
        info = infos[0] if infos else SymbolInfo(symbol)
        definitions = [self.anchor(occ, source_sha) for occ in self.definitions(symbol)]
        references = [self.anchor(occ, source_sha) for occ in self.references(symbol)]
        imports = [self.anchor(occ, source_sha) for occ in self.imports(symbol)]
        implementations = []
        for implementing, defs, relationships in self.implementations(symbol):
            imp_infos = self.symbol_info(implementing)
            imp_info = imp_infos[0] if imp_infos else SymbolInfo(implementing)
            implementations.append({
                "symbol": implementing,
                "display_name": imp_info.display_name,
                "kind": imp_info.kind_name,
                "definitions": [self.anchor(occ, source_sha) for occ in defs],
                "relationships": [rel.as_dict() for rel in relationships],
                "provenance": PROVENANCE,
                "source_sha": source_sha,
                "artifact_sha256": self.artifact_sha256,
            })
        relationships = [rel.as_dict() for rel in info.relationships]
        cross_file = any(occ.path not in {d["path"] for d in definitions}
                         for occ in self.cross_file_references(symbol))
        return {
            "symbol": symbol,
            "display_name": info.display_name,
            "kind": info.kind_name,
            "definitions": definitions,
            "references": references,
            "imports": imports,
            "implementations": implementations,
            "relationships": relationships,
            "cross_file": cross_file,
            "provenance": PROVENANCE,
            "source_sha": source_sha,
            "artifact_sha256": self.artifact_sha256,
        }

    def _base_result(self, source_sha: str, query: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "provenance": PROVENANCE,
            "source_sha": source_sha,
            "artifact": {
                "path": self.artifact_path,
                "sha256": self.artifact_sha256,
                "bytes": self.artifact_bytes,
            },
            "query": query,
            "limitations": dict(LIMITATIONS),
        }

    def lookup_symbol(self, query: str, source_sha: str) -> dict[str, Any]:
        matches = self.find_symbols(query)
        result = self._base_result(source_sha, {"kind": "symbol", "symbol": query})
        result["found"] = bool(matches)
        result["symbols"] = [self.symbol_block(symbol, source_sha) for symbol in matches]
        return result

    def lookup_file(self, path: str, source_sha: str) -> dict[str, Any]:
        canonical_path(path)
        doc = self._by_path.get(path)
        result = self._base_result(source_sha, {"kind": "file", "path": path})
        result["found"] = doc is not None
        anchors = []
        if doc is not None:
            for occ in sorted(doc.occurrences,
                              key=lambda item: (item.range.start_line,
                                                item.range.start_character,
                                                item.symbol)):
                if occ.symbol:
                    anchors.append(self.anchor(occ, source_sha))
            result["language"] = doc.language
            result["symbols"] = [info.symbol for info in doc.symbols]
        result["anchors"] = anchors
        return result

    def navigate(self, path: str, line: int, source_sha: str) -> dict[str, Any]:
        canonical_path(path)
        if line < 1:
            raise ScipError("navigate line must be 1-based and positive")
        line0 = line - 1
        result = self._base_result(source_sha,
                                   {"kind": "navigate", "path": path, "line": line})
        doc = self._by_path.get(path)
        hits: list[dict[str, Any]] = []
        if doc is not None:
            for occ in sorted(doc.occurrences,
                              key=lambda item: (item.range.start_line,
                                                item.range.start_character,
                                                item.symbol)):
                if not occ.symbol or not occ.range.covers_line_0based(line0):
                    continue
                definitions = [self.anchor(defn, source_sha)
                               for defn in self.definitions(occ.symbol)]
                hits.append({
                    "from": self.anchor(occ, source_sha),
                    "symbol": occ.symbol,
                    "definitions": definitions,
                    "cross_file": any(defn["path"] != path for defn in definitions),
                })
        result["found"] = bool(hits)
        result["navigations"] = hits
        return result

    def lookup(self, *, source_sha: str, symbol: str | None = None,
               path: str | None = None, line: int | None = None) -> dict[str, Any]:
        validate_source_sha(source_sha)
        if symbol is not None:
            result = self.lookup_symbol(symbol, source_sha)
            if path is not None:
                result["symbols"] = [
                    {**block,
                     "definitions": [a for a in block["definitions"] if a["path"] == path],
                     "references": [a for a in block["references"] if a["path"] == path],
                     "imports": [a for a in block["imports"] if a["path"] == path]}
                    for block in result["symbols"]
                ]
            return result
        if path is not None and line is not None:
            return self.navigate(path, line, source_sha)
        if path is not None:
            return self.lookup_file(path, source_sha)
        raise ScipError("lookup requires --symbol, --file or --navigate PATH:LINE")


def load_scip(path: Path, *, source_sha: str | None = None,
              meta_path: Path | None = None,
              strict_paths: bool = True) -> tuple[ScipIndex, str, str]:
    """Load a SCIP artifact and bind it to an exact source SHA.

    Returns ``(index, source_sha, binding_basis)``. A sidecar
    ``<artifact>.meta.json`` with ``sourceSha`` is authoritative when present.
    """
    index = ScipIndex.from_file(path, strict_paths=strict_paths)
    sidecar = meta_path if meta_path is not None else Path(str(path) + ".meta.json")
    sidecar_sha = None
    if sidecar.is_file():
        try:
            meta = json.loads(sidecar.read_text())
        except (OSError, ValueError) as exc:
            raise ScipError(f"invalid SCIP metadata sidecar: {sidecar}") from exc
        if isinstance(meta, dict) and meta.get("sourceSha") is not None:
            sidecar_sha = validate_source_sha(meta["sourceSha"])
    if source_sha is not None:
        explicit = validate_source_sha(source_sha)
        if sidecar_sha is not None and sidecar_sha != explicit:
            raise ScipError(
                f"SCIP sidecar sourceSha {sidecar_sha} does not match requested {explicit}")
        return index, explicit, "sidecar" if sidecar_sha else "argument"
    if sidecar_sha is None:
        raise ScipError(
            "source SHA binding is required: pass --source-sha or provide a sidecar sourceSha")
    return index, sidecar_sha, "sidecar"


def _capability(available: bool, count: int, detail: str = "") -> dict[str, Any]:
    data: dict[str, Any] = {"available": bool(available), "count": count}
    if detail:
        data["detail"] = detail
    return data


def inspect_capabilities(index: ScipIndex, source_sha: str) -> dict[str, Any]:
    definition_count = symbol_count = reference_count = import_count = 0
    implementation_count = 0
    symbol_ids: set[str] = set()
    for doc in index.documents:
        for info in doc.symbols:
            symbol_ids.add(info.symbol)
            for rel in info.relationships:
                if rel.is_implementation:
                    implementation_count += 1
        for occ in doc.occurrences:
            if not occ.symbol:
                continue
            symbol_ids.add(occ.symbol)
            if occ.is_definition:
                definition_count += 1
            else:
                reference_count += 1
            if occ.is_import:
                import_count += 1
    for info in index.external_symbols:
        symbol_ids.add(info.symbol)
        for rel in info.relationships:
            if rel.is_implementation:
                implementation_count += 1
    cross_file = 0
    for symbol in symbol_ids:
        cross_file += len(index.cross_file_references(symbol))
    invalid = list(index.invalid_paths)
    if not invalid:
        invalid = [doc.relative_path for doc in index.documents
                   if not is_canonical_path(doc.relative_path)]
    capabilities = {
        "definitions": _capability(definition_count > 0, definition_count),
        "symbol_identity": _capability(
            bool(symbol_ids) and definition_count > 0,
            len(symbol_ids),
            "exact SCIP symbol strings are preserved across lookups"),
        "references": _capability(reference_count > 0, reference_count),
        "implementations": _capability(
            implementation_count > 0, implementation_count,
            "SCIP SymbolInformation relationships with is_implementation"),
        "imports": _capability(
            import_count > 0, import_count,
            "SCIP occurrence SymbolRole.Import; artifacts that do not encode "
            "import roles report zero and do not qualify for this capability"),
        "cross_file_navigation": _capability(
            cross_file > 0, cross_file,
            "references resolve to a definition in a different document"),
        "canonical_source_paths": _capability(
            not invalid and bool(index.documents), len(index.documents),
            f"invalid_paths={len(invalid)}"),
        "full_call_graph": _capability(False, 0, LIMITATIONS["note"]),
    }
    if invalid:
        capabilities["canonical_source_paths"]["invalid_paths"] = invalid
    return capabilities


def _exception_receipt(*, class_id: str, root_cause: str, source_sha: str | None,
                       evidence_reference: str, failed_gate: str,
                       disposition: str = "BLOCK") -> dict[str, Any]:
    if class_id not in EXCEPTION_CLASSES:
        raise ValueError(f"unknown exception class {class_id!r}")
    return {
        "exception_id": class_id,
        "exception_name": EXCEPTION_CLASSES[class_id],
        "exception_class": f"{class_id} {EXCEPTION_CLASSES[class_id]}",
        "task_id": "A2",
        "run_id": "native-openflowkit-scip",
        "component": "native-openflowkit-scip",
        "exact_sha": source_sha,
        "failed_gate": failed_gate,
        "root_cause": root_cause,
        "evidence_reference": evidence_reference,
        "impact": "SCIP qualification not accepted; existing native search and OpenFlowKit remain available",
        "retry_eligibility": "RETRY after the cited root cause is corrected",
        "fallback": "existing OpenFlowKit discovery, drift and native source search",
        "owner_action": "correct the SCIP artifact/binding or record a non-qualification decision",
        "resolution_criteria": "all required SCIP capabilities verify with bound source SHA",
        "expiration_review_point": "next A2 verification run",
        "disposition": disposition,
    }


def evaluate_anchor_dataset(index: ScipIndex, dataset: dict[str, Any],
                            source_sha: str) -> dict[str, Any]:
    if not isinstance(dataset, dict) or dataset.get("schema") != ANCHOR_DATASET_SCHEMA:
        raise ScipError(f"anchor dataset schema must be {ANCHOR_DATASET_SCHEMA}")
    queries = dataset.get("queries")
    if not isinstance(queries, list) or not queries:
        raise ScipError("anchor dataset requires a non-empty queries list")
    expected_total = predicted_total = matched_total = 0
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for entry in queries:
        if not isinstance(entry, dict) or not entry.get("id"):
            raise ScipError("anchor dataset query requires id")
        qid = str(entry["id"])
        if qid in seen_ids:
            raise ScipError(f"duplicate anchor dataset query id: {qid}")
        seen_ids.add(qid)
        if entry.get("symbol"):
            lookup = index.lookup_symbol(str(entry["symbol"]), source_sha)
        elif entry.get("path") and entry.get("line") is not None:
            lookup = index.navigate(str(entry["path"]), int(entry["line"]), source_sha)
        else:
            raise ScipError(f"anchor query {qid} requires symbol or path+line")
        kinds = entry.get("kinds") or ["definitions", "references"]
        predicted: dict[tuple[str, int], dict[str, Any]] = {}
        for block in lookup.get("symbols", []):
            for kind in kinds:
                values = block.get(kind, [])
                if kind == "implementations":
                    for implementation in values:
                        for anchor in implementation.get("definitions", []):
                            predicted[(anchor["path"], anchor["line"])] = anchor
                else:
                    for anchor in values:
                        predicted[(anchor["path"], anchor["line"])] = anchor
        for navigation in lookup.get("navigations", []):
            for kind in kinds:
                if kind == "definitions":
                    for anchor in navigation.get("definitions", []):
                        predicted[(anchor["path"], anchor["line"])] = anchor
                elif navigation.get("from") and kind in {"references", "definitions"}:
                    anchor = navigation["from"]
                    predicted[(anchor["path"], anchor["line"])] = anchor
        expected_items = entry.get("expected")
        if not isinstance(expected_items, list) or not expected_items:
            raise ScipError(f"anchor query {qid} requires expected anchors")
        expected: dict[tuple[str, int], dict[str, Any]] = {}
        for item in expected_items:
            if not isinstance(item, dict) or not item.get("path") or item.get("line") is None:
                raise ScipError(f"anchor query {qid} expected entries need path and line")
            expected[(str(item["path"]), int(item["line"]))] = item
        matches = sorted(set(predicted) & set(expected))
        expected_total += len(expected)
        predicted_total += len(predicted)
        matched_total += len(matches)
        rows.append({
            "id": qid,
            "expected": [{"path": key[0], "line": key[1]} for key in sorted(expected)],
            "predicted": [{"path": key[0], "line": key[1]} for key in sorted(predicted)],
            "matched": [{"path": key[0], "line": key[1]} for key in matches],
            "recall": round(len(matches) / len(expected), 4) if expected else 0.0,
            "precision": round(len(matches) / len(predicted), 4) if predicted else 0.0,
        })
    recall = matched_total / expected_total if expected_total else 0.0
    precision = matched_total / predicted_total if predicted_total else 0.0
    return {
        "schema": "alpha-wiki.scip-critical-anchor-metrics/v1",
        "queries": rows,
        "matched": matched_total,
        "expected": expected_total,
        "predicted": predicted_total,
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "thresholds": {"recall": 0.95, "precision": 0.90},
        "pass": recall >= 0.95 and precision >= 0.90,
        "provenance": PROVENANCE,
        "source_sha": source_sha,
    }


def qualify(index: ScipIndex, source_sha: str, *, artifact_path: str,
            binding_basis: str, dataset: dict[str, Any] | None = None,
            meta_sha256: str | None = None) -> dict[str, Any]:
    validate_source_sha(source_sha)
    capabilities = inspect_capabilities(index, source_sha)
    required = ("definitions", "symbol_identity", "references", "implementations",
                "imports", "cross_file_navigation", "canonical_source_paths")
    missing = [name for name in required if not capabilities[name]["available"]]
    metrics = None
    metrics_ok = True
    if dataset is not None:
        metrics = evaluate_anchor_dataset(index, dataset, source_sha)
        metrics_ok = bool(metrics["pass"])
    gates = {
        "required_capabilities": not missing,
        "critical_anchor_recall": metrics_ok if dataset is not None else None,
        "critical_anchor_precision": metrics_ok if dataset is not None else None,
        "canonical_source_paths": capabilities["canonical_source_paths"]["available"],
        "source_sha_binding": bool(source_sha and binding_basis),
        "no_cloud_graph": True,
    }
    qualified = (all(value for value in gates.values() if value is not None)
                 and not missing and metrics_ok)
    decision = DECISION_QUALIFIED if qualified else DECISION_NOT_QUALIFIED
    exception = None
    if not qualified:
        invalid_paths = capabilities["canonical_source_paths"].get("invalid_paths", [])
        if invalid_paths:
            exception = _exception_receipt(
                class_id="EX-07",
                root_cause="SCIP artifact contains noncanonical relative path(s)",
                source_sha=source_sha,
                evidence_reference=artifact_path,
                failed_gate="canonical_source_paths",
            )
        elif missing:
            exception = _exception_receipt(
                class_id="EX-06",
                root_cause="missing SCIP capabilities: " + ", ".join(missing),
                source_sha=source_sha,
                evidence_reference=artifact_path,
                failed_gate="required_capabilities",
            )
        else:
            exception = _exception_receipt(
                class_id="EX-06",
                root_cause="critical anchor recall/precision below threshold",
                source_sha=source_sha,
                evidence_reference=artifact_path,
                failed_gate="critical_anchor_metrics",
            )
    report: dict[str, Any] = {
        "schema": QUALIFICATION_SCHEMA,
        "decision": decision,
        "provenance": PROVENANCE,
        "source_sha": source_sha,
        "binding_basis": binding_basis,
        "artifact": {
            "path": artifact_path,
            "sha256": index.artifact_sha256,
            "bytes": index.artifact_bytes,
        },
        "metadata": {
            "project_root": index.metadata.project_root,
            "tool_name": index.metadata.tool_name,
            "tool_version": index.metadata.tool_version,
            "documents": len(index.documents),
        },
        "capabilities": capabilities,
        "limitations": dict(LIMITATIONS),
        "gates": gates,
        "metrics": metrics,
        "exception": exception,
        "spannercg": {
            "required": False,
            "used": False,
            "status": "OPTIONAL_NOT_REQUIRED",
        },
        "next_action": ("admit native SCIP references through existing OpenFlowKit receipts"
                        if qualified else "do not claim SCIP qualification; resolve the exception receipt"),
    }
    if meta_sha256:
        report["artifact"]["meta_sha256"] = meta_sha256
    return report


def capabilities_inventory() -> dict[str, Any]:
    return {
        "schema": CAPABILITIES_SCHEMA,
        "framework_required": False,
        "new_database_required": False,
        "new_memory_system": False,
        "mandatory_cloud_graph_database": False,
        "available_without_new_framework": {
            "native-search": {
                "status": "AVAILABLE",
                "tools": ["git grep", "rg", "direct file read"],
                "used_by": ["FAST", "fallback"],
                "graph_calls": 0,
            },
            "alpha-wiki": {
                "status": "AVAILABLE",
                "tools": ["wiki/graph/context_brief.md", "wiki/** markdown",
                          "tools.status", "tools.lint", "tools.document_worker"],
                "used_by": ["SMART", "DEEP"],
            },
            "openflowkit": {
                "status": "AVAILABLE",
                "tools": ["openflowkit 0.3.0 discover/map/render/validate/convert/drift/build",
                          "scripts/openflowkit_pilot.py",
                          "scripts/openflowkit_smoke.sh",
                          "factory read_openflowkit receipt reader"],
                "used_by": ["SMART", "DEEP"],
            },
            "scip": {
                "status": "AVAILABLE",
                "tools": ["scripts/scip_lookup.py direct protobuf reader",
                          "existing local .scip artifacts"],
                "used_by": ["SMART", "DEEP"],
                "cloud_required": False,
                "call_graph_claim": False,
            },
            "spannercg": {
                "status": "OPTIONAL",
                "tools": ["optional injected provider interface (available/query; disabled by default)"],
                "used_by": ["DEEP when explicitly needed and available"],
                "required": False,
                "absence_behavior": "continue with SCIP and source verification; record EX-05 fallback",
            },
        },
        "scip_capabilities": [
            "definitions", "symbol_identity", "references", "implementations",
            "imports", "cross_file_navigation", "canonical_source_paths",
        ],
        "scip_limitations": dict(LIMITATIONS),
        "duplicate_architecture_map": False,
    }


def _load_dataset(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ScipError(f"cannot read anchor dataset: {path}") from exc


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    lookup = sub.add_parser("lookup", help="lookup symbols, files or source lines")
    lookup.add_argument("--scip", required=True, type=Path)
    lookup.add_argument("--source-sha", help="exact 40-hex source SHA")
    lookup.add_argument("--meta", type=Path, help="metadata sidecar with sourceSha")
    lookup.add_argument("--symbol")
    lookup.add_argument("--file", dest="file_path")
    lookup.add_argument("--navigate", metavar="PATH:LINE")
    lookup.add_argument("--dataset", type=Path, help="evaluate critical anchors too")

    verify = sub.add_parser("verify", help="verify SCIP capabilities and decision")
    verify.add_argument("--scip", required=True, type=Path)
    verify.add_argument("--source-sha", help="exact 40-hex source SHA")
    verify.add_argument("--meta", type=Path, help="metadata sidecar with sourceSha")
    verify.add_argument("--dataset", type=Path, help="critical anchor dataset")

    sub.add_parser("capabilities", help="show existing capability inventory")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "capabilities":
        _emit(capabilities_inventory())
        return 0
    try:
        index, source_sha, basis = load_scip(
            args.scip, source_sha=getattr(args, "source_sha", None),
            meta_path=args.meta, strict_paths=args.command != "verify")
        if args.command == "lookup":
            query: dict[str, Any] = {}
            if args.symbol is not None:
                query["symbol"] = args.symbol
            elif args.navigate:
                path, sep, line = args.navigate.rpartition(":")
                if not sep or not line.isdigit():
                    raise ScipError("--navigate expects PATH:LINE")
                query["path"], query["line"] = path, int(line)
            elif args.file_path is not None:
                query["path"] = args.file_path
            else:
                raise ScipError("lookup requires --symbol, --file or --navigate")
            result = index.lookup(source_sha=source_sha, symbol=args.symbol,
                                  path=query.get("path"), line=query.get("line"))
            if args.dataset:
                dataset = _load_dataset(args.dataset)
                result["metrics"] = evaluate_anchor_dataset(index, dataset, source_sha)
            _emit(result)
            return 0
        dataset = _load_dataset(args.dataset)
        report = qualify(index, source_sha, artifact_path=str(args.scip),
                         binding_basis=basis, dataset=dataset)
        _emit(report)
        return 0 if report["decision"] == DECISION_QUALIFIED else 1
    except (ScipError, OSError, ValueError, TypeError) as exc:
        error = {
            "schema": QUALIFICATION_SCHEMA,
            "decision": DECISION_NOT_QUALIFIED,
            "provenance": PROVENANCE,
            "error": str(exc),
            "exception": _exception_receipt(
                class_id="EX-06" if "SHA" not in str(exc) and "noncanonical" not in str(exc) else
                ("EX-04" if "SHA" in str(exc) else "EX-07"),
                root_cause=str(exc),
                source_sha=getattr(args, "source_sha", None),
                evidence_reference=str(getattr(args, "scip", "")),
                failed_gate="scip_verification",
            ),
        }
        print(json.dumps(error, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
