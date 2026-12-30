"""Wave 3 in-process coverage tests for tools.database_governance (AD-03E-WAVE3-DB-CANON).

All tests operate only on tmp_path directories or in-memory inputs. Live psql
boundaries are mocked; no database server or network access is used.
"""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
from pathlib import Path

import pytest

from tools import database_governance as dg

NOW = "2026-12-31T00:00:00Z"


def _codes(violations):
    return {v["code"] for v in violations}


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Profiles and generic helpers
# ---------------------------------------------------------------------------


def test_helpers_and_json_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert dg.utc_now().endswith("Z")
    assert dg._is_sha40("a" * 40) is True
    assert dg._is_sha40(123) is False
    assert dg._sha40_or_unresolved("bad") == "UNRESOLVED"
    assert dg.resolve_git_sha(None) is None
    assert dg.resolve_git_sha("") is None

    # Git subprocess error and non-SHA output paths.
    def raise_oserror(*args, **kwargs):
        raise OSError("git missing")

    monkeypatch.setattr(dg.subprocess, "run", raise_oserror)
    assert dg.resolve_git_sha(tmp_path) is None

    class _Proc:
        returncode = 0
        stdout = "not-a-sha\n"

    monkeypatch.setattr(dg.subprocess, "run", lambda *a, **k: _Proc())
    assert dg.resolve_git_sha(tmp_path) is None

    normalized = dg._normalize_violations([
        {"code": None, "severity": "WEIRD", "path": None, "rule": None, "message": None, "evidence": None},
        {"code": "A", "severity": "LOW", "path": "p", "rule": "r", "message": "m"},
    ])
    assert normalized[0]["code"] == "" and normalized[0]["severity"] == "HIGH"
    assert normalized[0]["message"] == ""
    assert normalized[1]["code"] == "A" and normalized[1]["severity"] == "LOW"

    payload_file = _write(tmp_path / "in.json", '{"schema_version": "3"}')
    assert dg._load_json_input(payload_file, label="catalog") == {"schema_version": "3"}
    assert dg._load_json_input({"schema_version": "4"}, label="catalog")["schema_version"] == "4"
    assert dg.get_profile({"profile": "custom"}, {"version": 9})["version"] == 9
    with pytest.raises(ValueError, match="catalog: expected JSON path"):
        dg._load_json_input(123, label="catalog")


def test_validate_profile_errors_and_resolve(tmp_path: Path) -> None:
    assert dg.validate_profile("bad") == ["profile must be an object"]

    base = dg.get_profile("generic-postgres")
    broken = copy.deepcopy(base)
    for key in list(broken):
        del broken[key]
    errors = dg.validate_profile(broken)
    assert "missing profile field: schema" in errors
    assert "checks must be an object" in errors
    assert "migration_rules must be an object" in errors
    assert "compatibility must be an object" in errors

    cases = []
    p = copy.deepcopy(base)
    p["schema"] = "wrong"
    cases.append((p, "invalid profile schema: 'wrong'"))
    p = copy.deepcopy(base)
    p["kind"] = "other"
    cases.append((p, "profile kind must be 'profile'"))
    p = copy.deepcopy(base)
    p["profile"] = "other-db"
    cases.append((p, "profile must be generic-postgres or financial-postgres"))
    p = copy.deepcopy(base)
    p["version"] = 2
    cases.append((p, "profile version must be 1"))
    p = copy.deepcopy(base)
    p["engine"] = "mysql"
    cases.append((p, "profile engine must be postgresql"))
    p = copy.deepcopy(base)
    del p["checks"]["critical_indexes"]
    cases.append((p, "missing checks field: critical_indexes"))
    p = copy.deepcopy(base)
    del p["migration_rules"]["filename_pattern"]
    cases.append((p, "missing migration_rules field: filename_pattern"))
    p = copy.deepcopy(base)
    p["migration_rules"]["destructive_change"] = {}
    cases.append((p, "migration_rules.destructive_change.require_approval required"))
    p = copy.deepcopy(base)
    p["migration_rules"]["destructive_change"] = "bad"
    cases.append((p, "migration_rules.destructive_change.require_approval required"))
    p = copy.deepcopy(base)
    del p["compatibility"]["require_additive"]
    cases.append((p, "missing compatibility field: require_additive"))
    p = copy.deepcopy(base)
    p["financial_controls"] = {"ledger_invariants": {}}
    cases.append((p, "generic-postgres must not enable financial_controls"))
    for doc, expected_msg in cases:
        assert expected_msg in dg.validate_profile(doc), expected_msg

    fin = dg.get_profile("financial-postgres")
    p = copy.deepcopy(fin)
    p["financial_controls"] = None
    assert "financial-postgres requires financial_controls" in dg.validate_profile(p)
    p = copy.deepcopy(fin)
    del p["financial_controls"]["ledger_invariants"]
    assert "missing financial_control: ledger_invariants" in dg.validate_profile(p)
    p = copy.deepcopy(fin)
    p["financial_controls"]["writer_guard"]["policy_only"] = False
    assert any("writer_guard must be policy_only" in e for e in dg.validate_profile(p))
    p = copy.deepcopy(fin)
    p["financial_controls"]["atomic_postings"]["x2b_verification_claimed"] = True
    assert any("atomic_postings must be policy_only" in e for e in dg.validate_profile(p))

    # _resolve_profile from file and invalid profile raising ValueError.
    profile_path = _write(tmp_path / "profile.json", json.dumps(base))
    assert dg._resolve_profile(profile_path)["profile"] == "generic-postgres"
    assert dg._resolve_profile(base) == base
    with pytest.raises(ValueError, match="invalid database governance profile"):
        dg._resolve_profile({"schema": "bad"})
    with pytest.raises(ValueError, match="unknown-database-governance-profile"):
        dg.get_profile("nonexistent")


# ---------------------------------------------------------------------------
# SQL splitting, parens and type classification
# ---------------------------------------------------------------------------


def test_split_sql_statements_quoting_comments_and_dollars() -> None:
    sql = (
        "-- leading comment\n"
        "/* outer /* nested */ still comment */ SELECT 1; -- trailing\n"
        "/* multi\nline */ SELECT/* inline */1-- tail comment\n+ 2;"
        "'start string; with ''quote'' and \\' backslash\nline';"
        '"Quoted""Ident\nName" AS alias;\n'
        '$func$ body; $inner$ inner $inner$ still $func$;\n'
        '$$ plain $$;'
        '$unclosed$ trailing body'
    )
    stmts = dg.split_sql_statements(sql)
    assert len(stmts) == 7
    assert stmts[0].text == "SELECT 1"
    assert stmts[0].line == 2 and stmts[0].end_line == 2
    assert stmts[1].text == "SELECT 1 + 2"
    assert stmts[2].text.startswith("'start string;")
    assert "\\' backslash" in stmts[2].text
    assert "''quote''" in stmts[2].text
    assert stmts[3].text.startswith('"Quoted""Ident')
    assert "Name\"" in stmts[3].text
    assert stmts[4].text == "$func$ body; $inner$ inner $inner$ still $func$"
    assert stmts[5].text == "$$ plain $$"
    assert stmts[6].text == "$unclosed$ trailing body"
    assert dg.split_sql_statements("  -- only comment\n /* also */  ") == []


def test_paren_matching_and_split_top_level() -> None:
    assert dg._find_matching_paren("(a, 'it''s \\' ok', \"col\"\"x\", $t$ ) $t$, (b))", 0) == len(
        "(a, 'it''s \\' ok', \"col\"\"x\", $t$ ) $t$, (b))"
    ) - 1
    assert dg._find_matching_paren("($tag$ never closed", 0) is None
    assert dg._find_matching_paren("(a, (b)", 0) is None

    parts = dg._split_top_level(
        "a, 'x,y''z\\'w', \"i,d\"\"q\", $tag$a,b$tag$, $$c,d$$, fn(1, (2,3)), ) tail,,"
    )
    assert parts == [
        "a",
        "'x,y''z\\'w'",
        '"i,d""q"',
        "$tag$a,b$tag$",
        "$$c,d$$",
        "fn(1, (2,3))",
        ") tail",
    ]
    assert dg._split_top_level("$open$ unclosed, still") == ["$open$ unclosed", "still"]
    assert dg._split_top_level("") == []
    assert dg._strip_outer_parens("((a > 1))") == "a > 1"
    assert dg._strip_outer_parens("(a) OR (b)") == "(a) OR (b)"


@pytest.mark.parametrize(
    "old,new,expected",
    [
        ("numeric(abc)", "numeric(5)", "unknown"),
        ("int(4)", "integer(8)", "same"),
        ("smallint", "bigint", "widening"),
        ("bigint", "int2", "narrowing"),
        ("int[]", "int", "narrowing"),
        ("int", "int[]", "unknown"),
        ("text", "varchar(10)", "narrowing"),
        ("char(5)", "text", "widening"),
        ("varchar", "varchar(10)", "narrowing"),
        ("varchar(10)", "varchar", "widening"),
        ("varchar(10)", "varchar(5)", "narrowing"),
        ("varchar(5)", "varchar(10)", "widening"),
        ("varchar(5)", "char(5)", "unknown"),
        ("integer", "numeric(10,2)", "widening"),
        ("numeric(10,2)", "smallint", "narrowing"),
        ("numeric", "numeric(10,2)", "narrowing"),
        ("numeric(10,2)", "numeric", "widening"),
        ("numeric(10,2)", "numeric(8,2)", "narrowing"),
        ("numeric(8,2)", "numeric(8,1)", "narrowing"),
        ("numeric(8,2)", "numeric(10,3)", "widening"),
        ("numeric(10)", "numeric(10,0)", "same"),
        ("timestamptz", "timestamp", "narrowing"),
        ("timestamp", "timestamptz", "widening"),
        ("jsonb", "json", "narrowing"),
        ("json", "jsonb", "unknown"),
        ("uuid", "text", "unknown"),
    ],
)
def test_classify_type_change_matrix(old: str, new: str, expected: str) -> None:
    assert dg.classify_type_change(old, new) == expected


# ---------------------------------------------------------------------------
# Column / constraint / GRANT parsing
# ---------------------------------------------------------------------------


def test_constraint_from_definition_variants() -> None:
    c1 = dg._constraint_from_definition("pk1", "PRIMARY KEY (id, org_id)")
    assert c1 == {
        "name": "pk1", "kind": "primary_key", "columns": ["id", "org_id"],
        "expression": None, "references": None,
    }
    c2 = dg._constraint_from_definition("", "UNIQUE (email)", "app")
    assert c2["kind"] == "unique" and c2["name"] == "app_unique" and c2["columns"] == ["email"]
    c3 = dg._constraint_from_definition("ck", "CHECK ((amount > 0) AND (amount < 100))")
    assert c3["kind"] == "check" and c3["expression"] == "(amount > 0) AND (amount < 100)"
    c3b = dg._constraint_from_definition("ck2", "CHECK x > 0")
    assert c3b["kind"] == "check" and c3b["expression"] is not None
    c3c = dg._constraint_from_definition("ck3", "CHECK (x > 0")
    assert c3c["kind"] == "check" and c3c["expression"] is not None
    c4 = dg._constraint_from_definition("", "FOREIGN KEY (uid) REFERENCES auth.users (id)", "app")
    assert c4["kind"] == "foreign_key"
    assert c4["references"] == "auth.users(id)"
    assert c4["name"] == "app_foreign_key"
    c5 = dg._constraint_from_definition("fk_col", "owner_id integer REFERENCES users(id)")
    assert c5["kind"] == "foreign_key" and c5["references"] == "public.users(id)"
    c6 = dg._constraint_from_definition("ex", "EXCLUDE USING gist (room WITH =)")
    assert c6["kind"] == "check" and c6["expression"].startswith("EXCLUDE USING")


def test_parse_column_and_constraint_tails() -> None:
    assert dg._parse_column_definition("justname", "public.t") is None
    col = dg._parse_column_definition(
        '"User" numeric(10, 2) CONSTRAINT custom_pk PRIMARY KEY',
        "public.orders",
    )
    assert col is not None
    assert col["column"]["name"] == "user"
    assert col["column"]["type"] == "numeric(10,2)"
    assert col["column"]["not_null"] is True
    assert col["constraints"][0]["name"] == "custom_pk"

    col2 = dg._parse_column_definition(
        "email varchar(100) NULL DEFAULT (lower('a,b')) UNIQUE NULL CHECK (length(email) > 3) "
        "CONSTRAINT fk_custom REFERENCES auth.users(email) ON DELETE CASCADE ON UPDATE RESTRICT MATCH SIMPLE "
        "DEFERRABLE INITIALLY DEFERRED COLLATE \"C\"",
        "public.users",
        "auth",
    )
    assert col2 is not None
    assert col2["has_default"] is True
    kinds = [c["kind"] for c in col2["constraints"]]
    assert kinds == ["unique", "check", "foreign_key"]
    assert col2["constraints"][2]["name"] == "fk_custom"
    assert col2["constraints"][2]["references"] == "auth.users(email)"

    # Default numeric value followed by NOT NULL.
    col2b = dg._parse_column_definition("qty int DEFAULT 5 NOT NULL", "public.items")
    assert col2b is not None and col2b["column"]["not_null"] is True and col2b["has_default"] is True

    # Default at end without following constraint -> break out of loop.
    col3 = dg._parse_column_definition("note text DEFAULT 42", "t")
    assert col3 is not None and col3["has_default"] is True and col3["constraints"] == []

    # Generated expression then CHECK: GENERATED branch consumes token.
    col4 = dg._parse_column_definition("g int GENERATED ALWAYS CHECK (g > 0) SOMETHING_ELSE", "t")
    assert col4 is not None
    assert [c["kind"] for c in col4["constraints"]] == ["check"]

    # _extract_type_and_tail inner branches (quotes, parens depth, escapes).
    assert dg._extract_type_and_tail("integer") == ("integer", "")
    t1, tail1 = dg._extract_type_and_tail("'a\\'b''c' DEFAULT 1")
    assert t1 == "'a\\'b''c'" and tail1 == "DEFAULT 1"
    t2, tail2 = dg._extract_type_and_tail('"My""Type"(10) CHECK (x > 0)')
    assert t2 == '"My""Type"(10)' and tail2 == "CHECK (x > 0)"
    t3, tail3 = dg._extract_type_and_tail("numeric(10, 2) NOT NULL")
    assert t3 == "numeric(10, 2)" and tail3 == "NOT NULL"

    # _find_next_column_constraint inner branches.
    assert dg._find_next_column_constraint("('a\\'b''c') NOT NULL") is not None
    assert dg._find_next_column_constraint('("Col"(1)) UNIQUE') is not None
    assert dg._find_next_column_constraint("0 + 1") is None

    ref, rest = dg._parse_reference_clause("NOT REFERENCES", "public")
    assert ref is None and rest == "NOT REFERENCES"
    ref2, rest2 = dg._parse_reference_clause("REFERENCES other SCHEMA? no", "public")
    # Regex matches table name 'other' then rest 'SCHEMA? no'.
    assert ref2 == "public.other" and rest2.startswith("SCHEMA?")
    ref3, _ = dg._parse_reference_clause('REFERENCES "App"."Users" ("ID") ON DELETE SET NULL')
    assert ref3 == "app.users(id)"
    assert dg._normalize_columns_list(None) == []
    assert dg._normalize_columns_list("(a, b)") == ["a", "b"]
    assert dg._normalize_columns_list(["a", " ", "b"]) == ["a", "b"]
    assert dg._normalize_columns_list(123) == []
    assert dg._normalize_references("   ") is None
    assert dg._normalize_references("123bad (a)") == "123bad (a)"
    assert dg._normalize_references("schema.tbl (a, b)") == "schema.tbl(a,b)"
    assert dg._expand_privileges("ALL, SELECT", "schema") == {"USAGE", "CREATE"}
    assert dg._expand_privileges("all privileges", "function") == {"EXECUTE"}

    assert dg._parse_constraint_tail("LIKE other_table", "public.t") is None
    fk_no_cols = dg._parse_constraint_tail("FOREIGN KEY (a) REFERENCES parent", "public.t")
    assert fk_no_cols is not None
    assert fk_no_cols["references"] == "public.parent"
    assert fk_no_cols["name"] == "t_a_fkey"
    fk_missing_ref = dg._parse_constraint_tail("FOREIGN KEY (a) ON DELETE CASCADE", "public.t")
    assert fk_missing_ref is not None and fk_missing_ref["references"] is None
    uniq = dg._parse_constraint_tail("UNIQUE NULLS NOT DISTINCT (x, y)", "public.t")
    assert uniq is not None and uniq["name"] == "t_x_y_key"


def test_parse_sql_grants_functions_triggers() -> None:
    sql = """
BEGIN;
CREATE TABLE public.accounts (id integer PRIMARY KEY, email text UNIQUE);
CREATE TABLE app.schema_only (x int);
GRANT SELECT, INSERT ON TABLE public.accounts TO alice, PUBLIC WITH GRANT OPTION;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO reader;
GRANT EXECUTE ON FUNCTION public.f(int), public.g(text) TO alice;
GRANT USAGE, CREATE ON SCHEMA public TO bob;
GRANT DELETE ON public.accounts TO carol;
REVOKE SELECT ON public.accounts FROM alice CASCADE;
REVOKE ALL ON SCHEMA public FROM bob RESTRICT;
CREATE OR REPLACE FUNCTION public.f(IN a int, INOUT b text DEFAULT 'x', VARIADIC c int[] = ARRAY[1])
RETURNS int LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$ SELECT 1; $$;
CREATE FUNCTION empty_path() RETURNS int SET search_path TO '' LANGUAGE sql AS $fn$ SELECT 1 $fn$;
CREATE CONSTRAINT TRIGGER trg AFTER INSERT ON public.accounts FOR EACH ROW EXECUTE FUNCTION public.f();
COMMIT;
"""
    parsed = dg.parse_sql(sql, path="mig.sql")
    assert parsed["schema"] == dg.SQL_PARSE_SCHEMA
    assert parsed["transaction"]["wrapped"] is True
    cat = parsed["catalog"]
    assert set(cat["tables"]) == {"public.accounts", "app.schema_only"}
    assert cat["tables"]["public.accounts"]["rls_enabled"] is False
    fns = cat["functions"]
    assert fns["public.f(integer,text,integer[])"]["security_definer"] is True
    assert fns["public.f(integer,text,integer[])"]["search_path"] == "public, pg_temp"
    assert fns["public.empty_path()"]["search_path"] is None
    trigs = cat["tables"]["public.accounts"]["triggers"]
    assert [t["name"] for t in trigs] == ["trg"]

    grant_tuples = {(g["role"], g["object_type"], g["object"]): g["privileges"] for g in cat["grants"]}
    # PUBLIC received SELECT+INSERT via WITH GRANT OPTION; PUBLIC was never revoked.
    assert grant_tuples[("PUBLIC", "table", "public.accounts")] == ["INSERT", "SELECT"]
    # alice lost SELECT via REVOKE but kept INSERT on accounts, plus EXECUTE on functions.
    assert "SELECT" not in grant_tuples[("alice", "table", "public.accounts")]
    assert "INSERT" in grant_tuples[("alice", "table", "public.accounts")]
    assert ("bob", "schema", "public") not in grant_tuples
    assert ("reader", "table", "public.accounts") in grant_tuples

    # Direct _parse_grant failure branches and empty role token skip.
    state = dg._new_state()
    assert dg._parse_grant("NOT A GRANT", state, "public") == []
    assert dg._parse_grant("GRANT SELECT", state, "public") == []
    assert dg._parse_grant("GRANT SELECT ON t", state, "public") == []
    ops = dg._parse_grant("GRANT SELECT ON public.accounts TO , alice , ", state, "public")
    assert len(ops) == 1 and ops[0]["role"] == "alice"
    assert dg._extract_arg_type("") == ""
    assert dg._extract_arg_type("INOUT") == "inout"
    assert dg._extract_arg_type("INOUT int") == "integer"
    assert dg._parse_create_function("CREATE FUNCTION f(int) AS $x$body$x$", "public") is not None
    assert dg._parse_create_function("CREATE FUNCTION broken(int", "public") is None
    assert dg._normalize_search_path(None) is None
    assert dg._normalize_search_path("'  '") is None
    assert dg._normalize_search_path('"Public", "pg_temp"') == "public, pg_temp"
    tx = dg.parse_sql("START TRANSACTION; SELECT 1; COMMIT;", path="t.sql")
    assert tx["transaction"]["wrapped"] is True and tx["transaction"]["begin_count"] == 1
    # _state_to_catalog skips empty grant privilege sets defensively.
    st_empty = dg._new_state()
    st_empty["grants"][("r", "table", "public.t")] = set()
    assert dg._state_to_catalog(st_empty)["grants"] == []
    assert dg._extract_arg_type("custom_arg custom_domain") == "custom_domain"
    assert dg._parse_arg_types("") == []
    assert dg._parse_create_trigger("CREATE TRIGGER bad", "public") is None
    assert dg._parse_create_table("CREATE TABLE bad", state, "public") is None
    assert dg._parse_create_table("CREATE TABLE bad (", state, "public") is None
    assert dg._parse_create_index("DROP INDEX x", "public") is None
    assert dg._parse_create_index("CREATE INDEX x ON t NOT_PAREN", "public") is None
    assert dg._parse_create_index("CREATE INDEX x ON t (a", "public") is None
    bodies = dg._extract_dollar_bodies("$a$one$a$ $$two$$ $unclosed$never")
    assert bodies == ["one", "two"]


# ---------------------------------------------------------------------------
# _apply_sql_state DDL/DML branches and state removal
# ---------------------------------------------------------------------------


def test_apply_sql_state_alter_drop_and_destructive_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    state = dg._new_state()
    sql = """
START TRANSACTION;
CREATE TABLE t1 (id int PRIMARY KEY, a int, b text, c int);
CREATE TABLE s2.keepme (x int);
CREATE SCHEMA IF NOT EXISTS unused_s;
CREATE TABLE dropschema.inner_t (k int CONSTRAINT inner_pk PRIMARY KEY, CONSTRAINT uq_inner UNIQUE (k));
CREATE TABLE public.t2 (y int);
CREATE INDEX idx_a ON t1 (a);
CREATE INDEX idx_drop ON t2 (y);
CREATE FUNCTION f(int) RETURNS int LANGUAGE sql AS 'SELECT 1';
CREATE FUNCTION f(text) RETURNS text LANGUAGE sql AS 'SELECT $1';
CREATE TRIGGER trg1 AFTER INSERT ON t1 FOR EACH ROW EXECUTE FUNCTION f();
ALTER TABLE t1 ADD COLUMN nn_col int NOT NULL;
ALTER TABLE t1 ADD COLUMN uq_col int UNIQUE;
ALTER TABLE t1 ADD COLUMN IF NOT EXISTS a text;
ALTER TABLE missing_table ADD COLUMN z int;
ALTER TABLE t1 ADD CONSTRAINT uq_a UNIQUE (a), ADD PRIMARY KEY (b);
ALTER TABLE t1 ALTER COLUMN a TYPE bigint, ALTER COLUMN ghost TYPE text, ALTER COLUMN c TYPE int USING c::int;
ALTER TABLE t1 ALTER COLUMN a TYPE smallint;
ALTER TABLE t1 ALTER COLUMN a SET NOT NULL, ALTER COLUMN b DROP NOT NULL;
ALTER TABLE t1 ENABLE ROW LEVEL SECURITY, DISABLE ROW LEVEL SECURITY;
ALTER TABLE ONLY t1 OWNER TO postgres;
ALTER TABLE t1 DROP COLUMN a, DROP CONSTRAINT uq_a, DROP COLUMN IF EXISTS missing_col;
ALTER TYPE mood ADD VALUE 'happy';
ALTER TYPE mood DROP VALUE 'sad';
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_u ON ONLY t1 USING btree (b) WHERE b IS NOT NULL;
CREATE INDEX broken_idx ON t1 (b;
DROP TRIGGER IF EXISTS trg1 ON t1;
DROP TRIGGER bare_trigger;
DROP FUNCTION IF EXISTS f(int), f CASCADE;
DROP INDEX CONCURRENTLY IF EXISTS idx_drop, missing_idx CASCADE;
DROP TABLE IF EXISTS public.t2 CASCADE;
DROP TABLE s2.keepme;
DROP SCHEMA IF EXISTS dropschema CASCADE;
DROP TYPE mood, domain_x;
DROP DOMAIN d_only;
DROP VIEW v1;
DROP MATERIALIZED VIEW mv1;
DROP SEQUENCE seq1;
TRUNCATE TABLE t1 CASCADE;
DO $$ BEGIN EXECUTE 'DROP TABLE evil'; END $$;
DO $safe$ BEGIN RAISE NOTICE 'safe; body'; END $safe$;
INSERT INTO t1 VALUES (1);
UPDATE t1 SET b = 'x';
DELETE FROM t1;
WITH q AS (SELECT 1) SELECT * FROM q;
VACUUM;
123
COMMIT;
"""
    result = dg._apply_sql_state(state, sql, path="rich.sql")
    unsafe_codes = {u["code"] for u in result["unsafe_changes"]}
    assert "UPGRADE_UNSAFE_NOT_NULL_ADD" in unsafe_codes
    assert "UPGRADE_UNSAFE_NOT_NULL_TIGHTENING" in unsafe_codes

    classes = {(t["column"], t["classification"]) for t in result["type_changes"]}
    assert ("a", "widening") in classes
    assert ("ghost", "unknown") in classes
    assert ("a", "narrowing") in classes

    destr_codes = {d["code"] for d in result["destructives"]}
    for expected in (
        "DESTRUCTIVE_DROP_COLUMN",
        "DESTRUCTIVE_DROP_CONSTRAINT",
        "DESTRUCTIVE_ALTER_TYPE_NARROWING",
        "DESTRUCTIVE_ALTER_TYPE",
        "DESTRUCTIVE_DROP_TRIGGER",
        "DESTRUCTIVE_DROP_FUNCTION",
        "DESTRUCTIVE_DROP_INDEX",
        "DESTRUCTIVE_DROP_TABLE",
        "DESTRUCTIVE_DROP_SCHEMA",
        "DESTRUCTIVE_DROP_TYPE",
        "DESTRUCTIVE_DROP_VIEW",
        "DESTRUCTIVE_DROP_MATERIALIZED_VIEW",
        "DESTRUCTIVE_TRUNCATE",
        "DESTRUCTIVE_DYNAMIC_SQL",
    ):
        assert expected in destr_codes, expected

    warning_codes = {w["code"] for w in result["warnings"]}
    assert "DYNAMIC_SQL_REVIEW_REQUIRED" in warning_codes
    # Two DO blocks -> two review warnings, only one dynamic SQL destructive.
    assert sum(1 for w in result["warnings"] if w["code"] == "DYNAMIC_SQL_REVIEW_REQUIRED") == 2
    assert sum(1 for d in result["destructives"] if d["code"] == "DESTRUCTIVE_DYNAMIC_SQL") == 1

    assert "dropschema.inner_t" not in state["tables"]
    assert "public.t2" not in state["tables"]
    assert "public.t1" in state["tables"]
    assert "idx_drop" not in state["tables"]["public.t1"]["indexes"]
    assert any(c["columns"] == ["uq_col"] for c in state["tables"]["public.t1"]["constraints"].values())
    assert "public.f(integer)" not in state["functions"]
    kinds = {p["kind"] for p in result["parsed_statements"]}
    assert {"transaction", "create_table", "alter_table", "alter_type", "create_index",
            "create_function", "create_trigger", "drop", "truncate", "do", "dml", "other"} <= kinds

    # Defensive parser exception branch records warning and continues.
    def boom(*args, **kwargs):
        raise RuntimeError("parser failure")

    monkeypatch.setattr(dg, "_parse_create_table", boom)
    res2 = dg._apply_sql_state(dg._new_state(), "CREATE TABLE x (a int); SELECT 2;")
    assert any(w["code"] == "SQL_PARSE_WARNING" and w["detail"] == "RuntimeError" for w in res2["warnings"])
    assert res2["parsed_statements"][-1]["kind"] == "dml"


def test_drop_remove_from_state_direct_variants() -> None:
    state = dg._new_state()
    state["tables"]["public.a"] = {
        "name": "public.a",
        "columns": {"id": {"name": "id", "type": "int", "not_null": True, "position": 1}},
        "constraints": {"pk_a": {"name": "pk_a", "kind": "primary_key", "columns": ["id"]}},
        "indexes": {"idx_shared": {"name": "idx_shared", "columns": ["id"]}},
        "triggers": {"tr_a": {"name": "tr_a"}},
        "rls_enabled": False,
    }
    state["tables"]["public.b"] = {
        "name": "public.b",
        "columns": {},
        "constraints": {},
        "indexes": {"idx_elsewhere": {"name": "idx_elsewhere", "columns": []}},
        "triggers": {},
        "rls_enabled": False,
    }
    state["functions"]["public.f(int)"] = {"name": "public.f"}
    state["functions"]["public.f(text)"] = {"name": "public.f"}

    # Column drop removes dependent constraint and index, renumbers remaining columns.
    t = state["tables"]["public.a"]
    t["columns"]["extra"] = {"name": "extra", "type": "int", "not_null": False, "position": 2}
    targets = dg._drop_remove_from_state(state, "column", "public.a.id")
    assert targets[0] == "column:public.a.id"
    assert "constraint:public.a.pk_a" in targets
    assert "index:public.a.idx_shared" in targets
    assert t["columns"]["extra"]["position"] == 1
    assert dg._drop_remove_from_state(state, "column", "public.missing.col") == ["column:public.missing.col"]

    # Constraint found and deleted (line 1600).
    state["tables"]["public.a"]["constraints"]["live_c"] = {"name": "live_c", "kind": "check", "columns": []}
    assert dg._drop_remove_from_state(state, "constraint", "public.a.live_c") == ["constraint:public.a.live_c"]
    assert "live_c" not in state["tables"]["public.a"]["constraints"]

    # Index found in exact table (1605-1607) and fallback search across other tables and missing index.
    state["tables"]["public.b"]["indexes"]["idx_exact"] = {"name": "idx_exact", "columns": []}
    assert dg._drop_remove_from_state(state, "index", "public.b.idx_exact") == ["index:public.b.idx_exact"]
    assert "idx_exact" not in state["tables"]["public.b"]["indexes"]
    t_idx = dg._drop_remove_from_state(state, "index", "public.a.idx_elsewhere")
    assert "idx_elsewhere" not in state["tables"]["public.b"]["indexes"]
    assert "index:public.a.idx_elsewhere" in t_idx
    assert dg._drop_remove_from_state(state, "index", "public.a.nope_idx") == ["index:public.a.nope_idx"]

    # Trigger, constraint missing, function overload removal, schema, type.
    assert dg._drop_remove_from_state(state, "trigger", "public.a.tr_a") == ["trigger:public.a.tr_a"]
    assert "tr_a" not in state["tables"]["public.a"]["triggers"]
    assert dg._drop_remove_from_state(state, "constraint", "public.a.ghost_c") == ["constraint:public.a.ghost_c"]
    fn_targets = dg._drop_remove_from_state(state, "function", "public.f(int)")
    # obj_base is public.f so both overloads are removed.
    assert state["functions"] == {}
    assert set(fn_targets) >= {"function:public.f(int)", "function:public.f(text)", "function:public.f(int)"}
    schema_targets = dg._drop_remove_from_state(state, "schema", "public")
    assert "public.a" not in state["tables"] and "schema:public" in schema_targets
    assert dg._drop_remove_from_state(state, "type", "mood") == ["type:mood"]


def test_drop_remove_by_index_name_and_table_drop_targets() -> None:
    state = dg._new_state()
    for tname in ("public.t1", "public.t2"):
        state["tables"][tname] = {
            "name": tname, "columns": {}, "constraints": {"pk": {"name": "pk", "kind": "primary_key", "columns": []}},
            "indexes": {"same_idx": {"name": "same_idx", "columns": []}},
            "triggers": {"tr": {"name": "tr", "table": tname}}, "rls_enabled": False,
        }
    table_targets = dg._drop_remove_from_state(state, "table", "public.t1")
    assert table_targets[0] == "table:public.t1"
    assert {"constraint:public.t1.pk", "index:public.t1.same_idx", "trigger:public.t1.tr"} <= set(table_targets)
    assert dg._drop_remove_from_state(state, "table", "public.ghost_table") == ["table:public.ghost_table"]
    targets = dg._drop_remove_by_index_name(state, "same_idx")
    assert set(targets) == {"index:public.t2.same_idx", "index:same_idx"}


# ---------------------------------------------------------------------------
# normalize_catalog and comparison / critical checks
# ---------------------------------------------------------------------------


def test_normalize_constraint_and_index_input_helpers() -> None:
    c1 = dg._normalize_constraint_input({"column": "a", "type": "pk"}, "public.orders")
    assert c1["name"] == "orders_pkey" and c1["columns"] == ["a"] and c1["references"] is None
    c2 = dg._normalize_constraint_input({"constraint_type": "uq", "columns": ["x", "y"]}, "public.orders")
    assert c2["name"] == "orders_x_y_key"
    c2b = dg._normalize_constraint_input({"kind": "u"}, "public.orders")
    assert c2b["name"] == "orders_unique_key"
    c3 = dg._normalize_constraint_input({"kind": "fk", "references": "customers (id)"}, "public.orders")
    assert c3["name"] == "orders_fk_fkey" and c3["references"] == "public.customers(id)"
    c3b = dg._normalize_constraint_input({"kind": "foreign_key"}, "public.orders")
    assert c3b["name"] == "orders_fk_fkey" and c3b["columns"] == []
    c4 = dg._normalize_constraint_input({"definition": "CHECK (price > 0)"}, "public.orders")
    assert c4["kind"] == "check" and c4["expression"] == "price > 0" and c4["name"] == "orders_check"
    c5 = dg._normalize_constraint_input({"kind": "check", "definition": "CHECK (qty <> 0)", "expression": None}, "t")
    assert c5["expression"] == "qty <> 0"
    c6 = dg._normalize_constraint_input({"kind": "check", "columns": 123, "expression": " x = 1 "}, "t")
    assert c6["columns"] == [] and c6["expression"] == "x = 1"
    c7 = dg._normalize_constraint_input({"kind": "unmapped_kind", "columns": ["a"]}, "public.t")
    assert c7["kind"] == "check" and c7["name"] == "t_check"
    c8 = dg._normalize_constraint_input({"kind": "check", "definition": "PRIMARY KEY (id)"}, "public.t")
    assert c8["kind"] == "check" and c8["expression"] is None

    row = dg._parse_index_definition("CREATE UNIQUE INDEX ix1 ON app.t USING btree (a, b) WHERE a > 0", "app")
    assert row is not None and row["unique"] is True and row["where"] == "a > 0"
    assert dg._parse_index_definition("DROP INDEX ix1", "app") is None
    assert dg._parse_index_definition("CREATE INDEX ix1 ON t (a", "app") is None

    assert dg._normalize_index_input({}, "", "public") is None
    assert dg._normalize_index_input({"name": "ix_no_table"}, "", "public") is None
    ix1 = dg._normalize_index_input({"definition": "CREATE INDEX ix ON t (a, b) WHERE a > 1"}, "", "public")
    assert ix1 == {"name": "ix", "table": "public.t", "unique": False, "columns": ["a", "b"], "where": "a > 1"}
    ix2 = dg._normalize_index_input(
        {"definition": "CREATE UNIQUE INDEX ix ON t (a)", "table": "other", "columns": "x, y", "unique": False, "where": " x>2 "},
        "hint_table",
    )
    assert ix2["table"] == "public.other" and ix2["columns"] == ["x", "y"] and ix2["unique"] is False and ix2["where"] == "x>2"
    ix3 = dg._normalize_index_input({"name": "ix3"}, "public.hinted")
    assert ix3["table"] == "public.hinted" and ix3["columns"] == []
    ix4 = dg._normalize_index_input({"definition": "CREATE INDEX ix4 ON t (a)"}, "public.hinted")
    assert ix4["table"] == "public.t" and ix4["columns"] == ["a"]


def test_normalize_catalog_objects_export_variants() -> None:
    payload = {
        "schema_revision": "7",
        "objects": [
            "not-a-mapping",
            {"kind": "relation", "name": "accounts", "definition": '{"kind": "r"}'},
            {"kind": "relation", "name": "views.vw", "definition": {"kind": "v"}},
            {"kind": "relation", "name": "parts", "definition": "not-json"},
            {"kind": "column", "name": "no_dot_col", "definition": {}},
            {"kind": "column", "name": "accounts.id", "definition": {"type": "int8", "not_null": True, "position": 2}},
            {"kind": "column", "name": "accounts.label", "definition": {"type": "varchar(50)", "position": 0}},
            {"kind": "column", "name": "parts.id", "definition": "bad-def"},
            {"kind": "constraint", "name": "no_dot_c", "definition": "PRIMARY KEY (id)"},
            {"kind": "constraint", "name": "accounts.accounts_pkey",
             "definition": {"definition": "PRIMARY KEY (id)"}},
            {"kind": "constraint", "name": "accounts.ck_label", "definition": "CHECK (label <> '')"},
            {"kind": "index", "name": "ix_acc_label",
             "definition": {"definition": "CREATE INDEX ix_acc_label ON accounts (label)"}},
            {"kind": "index", "name": "ix_raw", "definition": "CREATE UNIQUE INDEX ix_raw ON accounts (id)"},
            {"kind": "index", "name": "ix_bad", "definition": "NOT AN INDEX"},
            {"kind": "function", "name": "f_ok(int)",
             "definition": {"definition": "CREATE FUNCTION f_ok(int) RETURNS int LANGUAGE sql AS 'SELECT 1'",
                            "security_definer": True}},
            {"kind": "function", "name": "f_fallback(text)",
             "definition": {"definition": "INVALID SQL", "security_definer": True}},
            {"kind": "trigger", "name": "tr_ok",
             "definition": {"definition": "CREATE TRIGGER tr_ok AFTER INSERT ON accounts EXECUTE FUNCTION f_ok()"}},
            {"kind": "trigger", "name": "accounts.tr_fallback", "definition": {"definition": "INVALID"}},
            {"kind": "trigger", "name": "bare_tr_invalid", "definition": {"definition": "INVALID"}},
        ],
    }
    cat = dg.normalize_catalog(payload)
    assert cat["schema_version"] == "7"
    assert set(cat["tables"]) == {"public.accounts", "public.parts"}
    acc = cat["tables"]["public.accounts"]
    cols = {c["name"]: c for c in acc["columns"]}
    assert cols["id"]["type"] == "bigint" and cols["id"]["not_null"] is True and cols["id"]["position"] == 1
    assert cols["label"]["type"] == "varchar(50)" and cols["label"]["position"] == 2
    assert {i["name"] for i in acc["indexes"]} == {"ix_acc_label", "ix_raw"}
    assert [t["name"] for t in acc["triggers"]] == ["tr_fallback", "tr_ok"]
    assert cat["functions"]["public.f_ok(integer)"]["security_definer"] is True
    assert cat["functions"]["public.f_fallback(text)"]["security_definer"] is True
    assert cat["tables"]["public.parts"]["columns"][0]["type"] == "text"


def test_normalize_catalog_mapping_shapes_and_grants(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="catalog snapshot must be a JSON object"):
        dg.normalize_catalog([1, 2, 3])

    payload = {
        "metadata": {"schema_version": 12},
        "tables": {
            "t_str_cols": {"columns": {"id": "int NOT NULL", "txt": {"data_type": "character varying(20)", "nullable": False}}},
            "t_list_direct": [{"name": "k", "type": "int"}, "not-col-mapping", {"name": "", "type": "text"}],
            "skip_scalar": "ignore-me",
        },
        "functions": {
            "ignored_name": "not-a-mapping",
            "public.fn1": {"args": "a int, b text", "search_path": ["pg_catalog", "public"], "security definer": True},
            "public.fn2": {"name": "ignored", "args": ["IN x uuid", "y int"], "security_definer": False},
        },
        "grants": {
            "reader_role": {"role": "reader_role", "object_type": "schema", "object": "public", "privileges": "USAGE"},
            "extra_entry": {"role": "explicit_role", "object_type": "function", "object_name": "public.fn1",
                            "privilege": ["EXECUTE"]},
            "bad_entry_without_role": {"privileges": "SELECT"},
        },
        "triggers": ["not-mapping", {"name": "top_trg", "table": "t_str_cols"}, {"name": "no_table"}],
    }
    cat = dg.normalize_catalog(payload)
    assert cat["schema_version"] == "12"
    assert "skip_scalar" not in cat["tables"]
    t1 = cat["tables"]["public.t_str_cols"]
    c1 = {c["name"]: c for c in t1["columns"]}
    assert c1["id"]["type"] == "integer" and c1["id"]["not_null"] is True
    assert c1["txt"]["type"] == "varchar(20)" and c1["txt"]["not_null"] is True
    assert [t["name"] for t in t1["triggers"]] == ["top_trg"]
    assert list(cat["tables"]["public.t_list_direct"]["columns"])[0]["name"] == "k"
    assert len(cat["tables"]["public.t_list_direct"]["columns"]) == 1
    assert cat["functions"]["public.fn1(integer,text)"]["search_path"] == "pg_catalog, public"
    assert cat["functions"]["public.fn1(integer,text)"]["security_definer"] is True
    assert cat["functions"]["public.ignored(uuid,integer)"]["name"] == "public.ignored"
    gmap = {(g["role"], g["object_type"], g["object"]): g["privileges"] for g in cat["grants"]}
    assert gmap[("reader_role", "schema", "public")] == ["USAGE"]
    assert gmap[("explicit_role", "function", "public.fn1()")] == ["EXECUTE"]

    # Grants wrapped in {"grants": [...]}, top-level indexes mapping, triggers mapping, PK not_null propagation.
    cat2 = dg.normalize_catalog({
        "version": "5",
        "tables": [{
            "name": "public.items",
            "columns": [{"name": "id", "type": "int"}, {"name": "code", "type": "text"}],
            "constraints": {
                "items_pkey": "PRIMARY KEY (id)",
                "items_code_key": {"kind": "u", "columns": "code"},
            },
            "indexes": {
                "ix_items_code": {"definition": "CREATE INDEX ix_items_code ON items (code)"},
                "ix_ignored": "string-spec-not-mapping",
            },
            "triggers": {"trg1": {"when": "AFTER"}, "trg2": "non-mapping"},
            "rls": True,
        }],
        "indexes": {
            "ix_top_map": {"table": "items", "columns": ["code"]},
            "ix_top_bad": "not-mapping",
        },
        "grants": {"grants": [
            {"role": "PUBLIC", "object_type": "table", "object": "items", "privileges": ["SELECT", "ALL"]},
            {"role": "", "object": "items", "privileges": "SELECT"},
            {"role": "r", "object": "", "privileges": "SELECT"},
            {"role": "r", "object": "items", "privileges": None},
        ]},
    })
    t = cat2["tables"]["public.items"]
    assert t["rls_enabled"] is True
    assert t["columns"][0]["not_null"] is True  # propagated from PK
    assert {i["name"] for i in t["indexes"]} == {"ix_items_code", "ix_top_map"}
    assert {tr["name"] for tr in t["triggers"]} == {"trg1", "trg2"}
    assert len(cat2["grants"]) == 1
    assert cat2["grants"][0]["role"] == "PUBLIC"
    assert set(cat2["grants"][0]["privileges"]) >= {"SELECT", "INSERT"}

    # Invalid tables type and non-mapping index items inside table sequence.
    cat3 = dg.normalize_catalog({"tables": 42, "functions": ["bad", {"name": ""}]})
    assert cat3["tables"] == {} and cat3["functions"] == {}
    cat4 = dg.normalize_catalog({
        "tables": [
            {"columns": []},  # missing name -> skipped (2254)
            {"name": "public.a", "columns": [], "indexes": ["bad", {}], "triggers": ["bad"], "rls_enabled": False},
        ],
        "indexes": [{"name": "top_seq_idx", "table": "public.a", "columns": "code"}],
    })
    assert {i["name"] for i in cat4["tables"]["public.a"]["indexes"]} == {"top_seq_idx"}
    assert cat4["tables"]["public.a"]["rls_enabled"] is False


def test_compare_catalogs_full_drift_matrix() -> None:
    expected = {
        "schema_version": "2",
        "tables": {
            "public.missing_tbl": {"columns": []},
            "public.common": {
                "columns": [
                    {"name": "gone", "type": "int"},
                    {"name": "typechg", "type": "int"},
                    {"name": "nullchg", "type": "text"},
                ],
                "constraints": [
                    {"name": "c_gone", "kind": "unique", "columns": ["typechg"]},
                    {"name": "c_chg", "kind": "check", "expression": "typechg > 0"},
                ],
                "indexes": [{"name": "i_gone"}, {"name": "i_chg", "unique": True, "columns": ["typechg"]}],
                "triggers": [{"name": "tr_gone"}],
                "rls_enabled": False,
            },
        },
        "functions": {
            "public.f_gone(int)": {"name": "public.f_gone", "signature": "public.f_gone(int)"},
            "public.f_chg(int)": {"name": "public.f_chg", "signature": "public.f_chg(int)", "security_definer": False},
        },
        "grants": [
            {"role": "r_gone", "object_type": "table", "object": "public.common", "privileges": ["SELECT"]},
            {"role": "r_red", "object_type": "table", "object": "public.common", "privileges": ["SELECT", "UPDATE"]},
            {"role": "r_exp", "object_type": "table", "object": "public.common", "privileges": ["SELECT"]},
            {"role": "r_both", "object_type": "table", "object": "public.common", "privileges": ["SELECT", "UPDATE"]},
        ],
    }
    observed = {
        "schema_version": "3",
        "tables": {
            "public.unexpected_tbl": {"columns": []},
            "public.common": {
                "columns": [
                    {"name": "new_col", "type": "int"},
                    {"name": "typechg", "type": "text"},
                    {"name": "nullchg", "type": "text", "not_null": True},
                ],
                "constraints": [
                    {"name": "c_new", "kind": "unique", "columns": ["new_col"]},
                    {"name": "c_chg", "kind": "check", "expression": "typechg >= 0"},
                ],
                "indexes": [{"name": "i_new"}, {"name": "i_chg", "unique": False, "columns": ["typechg"]}],
                "triggers": [{"name": "tr_new"}],
                "rls_enabled": True,
            },
        },
        "functions": {
            "public.f_new(int)": {"name": "public.f_new", "signature": "public.f_new(int)"},
            "public.f_chg(int)": {"name": "public.f_chg", "signature": "public.f_chg(int)", "security_definer": True},
        },
        "grants": [
            {"role": "r_new", "object_type": "table", "object": "public.common", "privileges": ["SELECT"]},
            {"role": "r_red", "object_type": "table", "object": "public.common", "privileges": ["SELECT"]},
            {"role": "r_exp", "object_type": "table", "object": "public.common", "privileges": ["SELECT", "INSERT"]},
            {"role": "r_both", "object_type": "table", "object": "public.common", "privileges": ["SELECT", "DELETE"]},
        ],
    }
    profile = dg.get_profile("generic-postgres")
    profile["checks"]["critical_triggers"] = [{"table": "public.common", "name": "required_tr"}]
    v = dg.compare_catalogs(expected, observed, profile, expected_label="exp", observed_label="obs")
    codes = _codes(v)
    expected_codes = {
        "CATALOG_SCHEMA_VERSION_MISMATCH",
        "SCHEMA_DRIFT_TABLE_MISSING",
        "SCHEMA_DRIFT_TABLE_UNEXPECTED",
        "SCHEMA_DRIFT_RLS_CHANGED",
        "SCHEMA_DRIFT_COLUMN_MISSING",
        "SCHEMA_DRIFT_COLUMN_UNEXPECTED",
        "SCHEMA_DRIFT_COLUMN_TYPE",
        "SCHEMA_DRIFT_COLUMN_NULLABILITY",
        "SCHEMA_DRIFT_CONSTRAINT_MISSING",
        "SCHEMA_DRIFT_CONSTRAINT_UNEXPECTED",
        "SCHEMA_DRIFT_CONSTRAINT_CHANGED",
        "SCHEMA_DRIFT_INDEX_MISSING",
        "SCHEMA_DRIFT_INDEX_UNEXPECTED",
        "SCHEMA_DRIFT_INDEX_CHANGED",
        "SCHEMA_DRIFT_TRIGGER_MISSING",
        "SCHEMA_DRIFT_TRIGGER_UNEXPECTED",
        "SCHEMA_DRIFT_FUNCTION_MISSING",
        "SCHEMA_DRIFT_FUNCTION_UNEXPECTED",
        "SCHEMA_DRIFT_FUNCTION_CHANGED",
        "SCHEMA_DRIFT_GRANT_MISSING",
        "SCHEMA_DRIFT_GRANT_UNEXPECTED",
        "SCHEMA_DRIFT_GRANT_EXCESSIVE",
        "CRITICAL_TRIGGER_MISSING",
    }
    assert expected_codes <= codes, expected_codes - codes
    assert all(x["rule"].startswith("comparison.exp_vs_obs") for x in v)

    # Missing observed schema version with schema_version_required=True -> HIGH missing violation.
    prof_req = dg.get_profile("generic-postgres")
    prof_req["catalog"]["schema_version_required"] = True
    v2 = dg.compare_catalogs({"schema_version": "2", "tables": {}}, {"tables": {}}, prof_req)
    assert "CATALOG_SCHEMA_VERSION_MISSING" in _codes(v2)


def test_run_critical_checks_custom_profile_all_branches() -> None:
    catalog = {
        "schema_version": "1",
        "tables": {
            "public.t": {
                "columns": [
                    {"name": "id", "type": "integer", "not_null": True},
                    {"name": "val", "type": "text", "not_null": False},
                ],
                "constraints": [
                    {"name": "t_ck", "kind": "check", "expression": "id > 0"},
                    {"name": "t_uq", "kind": "unique", "columns": ["val"]},
                ],
                "indexes": [{"name": "ix_t", "unique": False, "columns": ["id"]}],
                "triggers": [],
                "rls_enabled": False,
            },
        },
        "functions": {
            "public.f(integer)": {"name": "public.f", "signature": "public.f(integer)",
                                  "security_definer": False, "search_path": "public"},
        },
        "grants": [
            {"role": "app", "object_type": "table", "object": "public.t", "privileges": ["SELECT", "DELETE"]},
        ],
    }
    prof = dg.get_profile("generic-postgres")
    checks = prof["checks"]
    checks["critical_constraints"] = [
        {"table": "public.absent_table", "name": "c1"},
        {"table": "public.t", "name": "absent_c"},
        {"table": "public.t", "name": "t_ck", "kind": "primary_key", "columns": ["id"], "expression": "id > 10"},
    ]
    checks["critical_indexes"] = [{"table": "public.t", "name": "ix_t", "unique": True, "columns": ["val"]}]
    checks["critical_functions"] = [
        {"name": "public.absent_fn"},
        {"name": "public.f", "signature": "public.f(int)", "security_definer": True, "search_path": "pg_catalog"},
    ]
    checks["critical_triggers"] = [{"table": "public.t", "name": "absent_trg"}]
    checks["required_columns"] = [
        {"table": "public.t", "column": "absent_col"},
        {"table": "public.t", "column": "val", "not_null": True, "type": "integer"},
    ]
    checks["required_grants"] = [
        {"role": "app", "object_type": "schema", "object": "myschema", "privileges": ["USAGE"]},
        {"role": "app", "object_type": "table", "object": "public.t", "privileges": ["INSERT"]},
    ]
    checks["forbidden_grants"] = [
        {"role": "app", "object_type": "table", "object": "public.t", "privileges": ["DELETE"]},
        {"role": "PUBLIC", "object_type": "function", "object": "public.f(int)", "privileges": ["EXECUTE"]},
    ]
    checks["required_rls_tables"] = ["public.t"]
    checks["require_primary_key"] = [{"table": "public.t"}]
    checks["require_not_null"] = [{"table": "public.t", "column": "val"}]
    checks["require_unique"] = [{"table": "public.t", "columns": ["id"]}]
    checks["require_check"] = [
        {"table": "public.t", "columns": []},
        {"table": "public.t", "columns": ["nonexistent_col_in_expr"]},
    ]
    checks["require_foreign_key"] = [{"table": "public.t", "column": "val"}]

    violations = dg.run_critical_checks(catalog, prof, source_label="obs", rule_prefix="custom.checks")
    codes = _codes(violations)
    assert {
        "CRITICAL_CONSTRAINT_MISSING",
        "CRITICAL_CONSTRAINT_MISMATCH",
        "CRITICAL_INDEX_MISMATCH",
        "CRITICAL_FUNCTION_MISSING",
        "CRITICAL_FUNCTION_INSECURE",
        "CRITICAL_TRIGGER_MISSING",
        "CRITICAL_COLUMN_MISSING",
        "CRITICAL_COLUMN_NOT_NULL",
        "CRITICAL_COLUMN_TYPE_MISMATCH",
        "CRITICAL_GRANT_MISSING",
        "CRITICAL_GRANT_FORBIDDEN",
        "MISSING_ROW_LEVEL_SECURITY",
        "MISSING_PRIMARY_KEY",
        "MISSING_NOT_NULL",
        "MISSING_UNIQUE_CONSTRAINT",
        "MISSING_CHECK_CONSTRAINT",
        "MISSING_FOREIGN_KEY",
    } <= codes, codes
    # require_check with columns=[] matched existing check constraint t_ck (line 2930-2931).
    check_missing = [v for v in violations if v["code"] == "MISSING_CHECK_CONSTRAINT"]
    assert len(check_missing) == 1
    assert "nonexistent_col_in_expr" in check_missing[0]["evidence"]
    assert all(v["rule"].startswith("custom.checks.") for v in violations)


# ---------------------------------------------------------------------------
# Migration discovery, manifests, approvals
# ---------------------------------------------------------------------------


def test_discover_migrations_edge_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = dg.discover_migrations(tmp_path / "does_not_exist")
    assert _codes(missing.violations) == {"MIGRATION_DIR_MISSING"}
    assert missing.to_dict()["migrations"] == []

    root = tmp_path / "migs"
    _write(root / "0001_init.sql", "CREATE TABLE t (id int);")
    _write(root / "0001_init.rollback.sql", "DROP TABLE t;")
    _write(root / "notes.txt", "ignored non-sql")
    _write(root / "bad-name.sql", "SELECT 1;")
    _write(root / "0000_zero.sql", "SELECT 0;")
    _write(root / "0003_broken.sql", "SELECT 3;")
    _write(root / "abc_alpha.sql", "SELECT 'abc';")

    orig_read_text = Path.read_text

    def fake_read_text(self: Path, *args, **kwargs):
        if self.name == "0003_broken.sql":
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fake_read_text)
    disc = dg.discover_migrations(root, revision_zero_pad=6, repo_root=tmp_path)
    codes = _codes(disc.violations)
    assert "MIGRATION_FILENAME_UNRECOGNIZED" in codes
    assert "MIGRATION_VERSION_INVALID" in codes
    assert "MIGRATION_READ_ERROR" in codes
    assert [m.version for m in disc.migrations] == [1]
    assert disc.migrations[0].revision_id == "000001"
    assert disc.migrations[0].source_path == "migs/0001_init.sql"
    assert disc.migrations[0].metadata == {}

    # Custom regex matching non-integer version and version <= 0.
    d2 = dg.discover_migrations(root, pattern=r"(?P<version>[A-Za-z0-9]+)_(?P<name>[a-z]+)\.sql")
    assert sum(1 for v in d2.violations if v["code"] == "MIGRATION_VERSION_INVALID") >= 2

    # Rollback inclusion.
    d3 = dg.discover_migrations(root, include_rollbacks=True)
    assert any(".rollback" in m.name or m.name.startswith("init") for m in d3.migrations) or len(d3.migrations) >= 2

    # _display_source_path relative non-repo path and absolute outside base.
    rel_disp = dg._display_source_path(Path("relative/file.sql"), None, tmp_path)
    assert rel_disp == "relative/file.sql"
    abs_disp = dg._display_source_path(Path("/outside/nowhere/file.sql"), tmp_path, tmp_path)
    assert abs_disp == "file.sql"
    # Non-absolute path with non-matching base returns as_posix; relative_to(ValueError) continue branch hit.
    assert dg._display_source_path(Path("rel2/x.sql"), Path("/nonexistent-base"), tmp_path / "other") == "rel2/x.sql"


def test_load_migration_manifest_variants(tmp_path: Path) -> None:
    m_missing = dg.load_migration_manifest(tmp_path / "missing.json")
    assert _codes(m_missing.violations) == {"MIGRATION_MANIFEST_MISSING"}

    bad_json = _write(tmp_path / "bad.json", "{not json")
    assert _codes(dg.load_migration_manifest(bad_json).violations) == {"MIGRATION_MANIFEST_INVALID"}

    arr_json = _write(tmp_path / "arr.json", "[1, 2]")
    assert "must be a JSON object" in dg.load_migration_manifest(arr_json).violations[0]["message"]

    wrong_schema = _write(tmp_path / "ws.json", json.dumps({"schema": "bad", "migrations": "not-list"}))
    vs = dg.load_migration_manifest(wrong_schema).violations
    assert _codes(vs) == {"MIGRATION_MANIFEST_SCHEMA_INVALID", "MIGRATION_MANIFEST_INVALID"}

    sql_file = _write(tmp_path / "0002_add.sql", "ALTER TABLE t ADD COLUMN x int;")
    non_utf8 = tmp_path / "0003_bin.sql"
    non_utf8.write_bytes(b"\xff\xfe invalid utf8")
    manifest_doc = {
        "schema": dg.MIGRATION_MANIFEST_SCHEMA,
        "target_schema_version": "2",
        "revision_id": "rev-2",
        "base_revision": 1,
        "migrations": [
            "not-an-object",
            {"path": "0002_add.sql", "version": True},
            {"path": "", "version": 0},
            {"path": "0009_missing.sql", "version": 9},
            {"path": "0003_bin.sql", "version": 3},
            {"path": "0002_add.sql", "version": 2, "sha256": "0" * 64, "source_path": "custom/src.sql"},
            {"path": str(sql_file), "version": 2, "content_sha256": dg.sha256_bytes(sql_file.read_bytes()),
             "schema_revision_id": "rev-2-entry", "name": "add_x"},
        ],
    }
    mpath = _write(tmp_path / "manifest.json", json.dumps(manifest_doc))
    loaded = dg.load_migration_manifest(mpath)
    codes = _codes(loaded.violations)
    assert {
        "MIGRATION_MANIFEST_INVALID",
        "MIGRATION_FILE_MISSING",
        "MIGRATION_READ_ERROR",
        "MIGRATION_CONTENT_HASH_MISMATCH",
    } <= codes
    assert len(loaded.migrations) == 2
    assert loaded.migrations[0].source_path == "custom/src.sql"
    assert loaded.migrations[1].revision_id == "rev-2-entry"
    assert loaded.migrations[1].name == "add_x"
    assert loaded.target_revision == "rev-2"
    assert loaded.schema_version == "2"
    assert loaded.base_revision == "1"
    assert "migrations" not in loaded.metadata

    # Valid manifest with default revision_id and name from stem.
    m2_doc = {"schema": dg.MIGRATION_MANIFEST_SCHEMA, "migrations": [{"path": "0002_add.sql", "version": 2}]}
    _write(tmp_path / "manifest2.json", json.dumps(m2_doc))
    m2 = dg.load_migration_manifest(tmp_path / "manifest2.json")
    assert m2.violations == []
    assert m2.migrations[0].revision_id == "0002" and m2.migrations[0].name == "0002_add"


def test_load_approvals_and_approval_matches(tmp_path: Path) -> None:
    assert dg.load_approvals(None) == []
    p = _write(tmp_path / "ap.json", json.dumps({"approvals": [{"path": "a.sql", "approved_by": "me"}]}))
    assert dg.load_approvals(p) == [{"path": "a.sql", "approved_by": "me"}]
    assert dg.load_approvals({"schema": dg.APPROVALS_SCHEMA}) == []
    assert dg.load_approvals({"path": "x.sql"}) == [{"path": "x.sql"}]
    assert dg.load_approvals(({"path": "t.sql"},)) == [{"path": "t.sql"}]

    with pytest.raises(ValueError, match="approvals must be a JSON path, list or object"):
        dg.load_approvals(123)
    scalar_json = _write(tmp_path / "scalar.json", "123")
    with pytest.raises(ValueError, match="approvals JSON must contain a list"):
        dg.load_approvals(scalar_json)
    bad_list_json = _write(tmp_path / "badlist.json", '["not-an-object"]')
    with pytest.raises(ValueError, match="approvals must be a list of objects"):
        dg.load_approvals(bad_list_json)
    bad_entries_obj = {"approvals": "not-a-list"}
    with pytest.raises(ValueError, match="approvals must be a list of objects"):
        dg.load_approvals(bad_entries_obj)

    mig = dg.MigrationFile(version=3, name="drop_old", path=Path("/repo/db/003_drop_old.sql"),
                           source_path="db/003_drop_old.sql", content="DROP TABLE old;")
    finding = {
        "code": "DESTRUCTIVE_DROP_TABLE", "category": "drop_table",
        "statement_sha256": "abc123", "object": "public.old",
        "targets": ["table:public.old", "constraint:public.old.pk"],
    }
    good = {"path": "003_drop_old.sql", "migration_version": "3", "migration_name": "drop_old",
            "statement_sha256": "abc123", "codes": "DESTRUCTIVE_DROP_TABLE", "object": "constraint:public.old.pk"}
    assert dg._approval_matches(good, finding, mig) is True
    assert dg._approval_matches({**good, "path": "other_dir/003_drop_old.sql"}, finding, mig) is True
    assert dg._approval_matches({**good, "path": "different.sql"}, finding, mig) is False
    assert dg._approval_matches({**good, "migration_version": 4}, finding, mig) is False
    assert dg._approval_matches({**good, "migration_version": "not-int"}, finding, mig) is False
    assert dg._approval_matches({**good, "migration_name": "other_name"}, finding, mig) is False
    assert dg._approval_matches({}, finding, mig) is False
    assert dg._approval_matches({**good, "statement_sha256": "zzz"}, finding, mig) is False
    assert dg._approval_matches({**good, "codes": ["other_code"]}, finding, mig) is False
    assert dg._approval_matches({**good, "codes": ["drop_table"]}, finding, mig) is True
    assert dg._approval_matches({**good, "object": "public.unrelated"}, finding, mig) is False


def test_replay_migrations_approvals_and_critical_objects(tmp_path: Path) -> None:
    mdir = tmp_path / "migs"
    _write(mdir / "0001_create.sql",
           "BEGIN;\nCREATE TABLE protected_t (id int CONSTRAINT protected_pk PRIMARY KEY);\nCOMMIT;")
    _write(mdir / "0002_drop.sql",
           "BEGIN;\nDROP TABLE protected_t;\nALTER TABLE protected_t DROP CONSTRAINT protected_pk;\nCOMMIT;")

    # Unapproved drop fails.
    r_unapproved = dg.replay_migrations(mdir, "generic-postgres", observed_at=NOW)
    assert r_unapproved["status"] == "FAIL"
    assert "DESTRUCTIVE_CHANGE_UNAPPROVED" in _codes(r_unapproved["violations"])

    # Approved drop with aliases and field matching passes generic profile.
    approvals = [
        {"migration_version": 2, "codes": ["drop_table"], "approver": "dba", "ticket": "CHG-1", "justification": "cleanup"},
        # Incomplete approval (missing reason) that matches drop_constraint -> goes to invalid_approvals.
        {"migration_version": 2, "codes": ["drop_constraint"], "approved_by": "dba", "approval_ref": "CHG-2"},
        # Category-mismatched (detected but outside detect_set when custom profile used below).
    ]
    r = dg.replay_migrations(mdir, "generic-postgres", approvals=approvals, observed_at=NOW)
    assert r["approvals"]["invalid"] == ["CHG-2:missing=reason"]
    assert len(r["approvals"]["used"]) == 1
    assert r["approvals"]["used"][0]["approval_ref"] == "CHG-1"
    assert r["status"] == "FAIL"
    assert "CRITICAL_OBJECT_DESTRUCTION" not in _codes(r["violations"])

    # Custom profile: narrow detect set skips TRUNCATE findings (line 3713-3714), blocks critical objects.
    prof = dg.get_profile("generic-postgres")
    prof["migration_rules"]["destructive_change"]["detect"] = ["truncate"]
    prof["checks"]["critical_triggers"] = []
    m_single = tmp_path / "m_single"
    _write(m_single / "0001_mix.sql",
           "BEGIN;\nCREATE TABLE ct (id int PRIMARY KEY);\nTRUNCATE ct;\nCOMMIT;")
    r_trunc = dg.replay_migrations(m_single, prof, observed_at=NOW)
    # Only truncate category is detected/approved; TRUNCATE requires approval and fails.
    assert r_trunc["status"] == "FAIL"
    assert all(d["code"] == "DESTRUCTIVE_TRUNCATE" for d in r_trunc["migration_validation"]["destructive"])

    # Financial profile blocks destruction of protected/critical objects even when approved.
    fin = dg.get_profile("financial-postgres")
    fin["migration_rules"]["require_contiguous_from_one"] = False
    m_fin = tmp_path / "m_fin"
    _write(m_fin / "0001_drop.sql", "BEGIN;\nDROP TABLE ledger_accounts;\nCOMMIT;")
    appr = [{"migration_version": 1, "codes": ["drop_table"], "approved_by": "dba",
             "approval_ref": "F-1", "reason": "emergency"}]
    r_fin = dg.replay_migrations(m_fin, fin, approvals=appr, observed_at=NOW)
    # protected_objects or critical_constraints includes ledger constraints; verify critical protection behavior.
    fin_targets = dg._critical_targets(fin)
    assert "function:public.x2b_post_ledger" in fin_targets
    assert "column:public.ledger_accounts.tenant_id" in fin_targets
    m_fin2 = tmp_path / "m_fin2"
    _write(m_fin2 / "0001_drop_col.sql",
           "BEGIN;\nCREATE TABLE ledger_accounts (tenant_id text);\nALTER TABLE ledger_accounts DROP COLUMN tenant_id;\nCOMMIT;")
    r_fin2 = dg.replay_migrations(m_fin2, fin, approvals=[{**appr[0], "codes": "drop_column"}], observed_at=NOW)
    assert "CRITICAL_OBJECT_DESTRUCTION" in _codes(r_fin2["violations"])
    assert r_fin2["status"] == "FAIL"


# ---------------------------------------------------------------------------
# Upgrade compatibility
# ---------------------------------------------------------------------------


def test_upgrade_violations_matrix(tmp_path: Path) -> None:
    base = {
        "schema_version": "10",
        "tables": {
            "public.gone_t": {"columns": []},
            "public.keep": {
                "columns": [
                    {"name": "gone_c", "type": "int"},
                    {"name": "wide", "type": "int"},
                    {"name": "narrow", "type": "bigint"},
                    {"name": "nn", "type": "text", "not_null": False},
                ],
                "constraints": [{"name": "ck_keep", "kind": "check", "expression": "nn <> ''"},
                                {"name": "ck_chg", "kind": "check", "expression": "wide > 0"}],
                "indexes": [{"name": "ix_gone"}, {"name": "ix_chg", "columns": ["wide"], "unique": False}],
                "triggers": [{"name": "tr_gone"}],
            },
        },
        "functions": {
            "public.f_gone(int)": {"name": "public.f_gone", "signature": "public.f_gone(int)", "search_path": "public"},
            "public.f_chg(int)": {"name": "public.f_chg", "signature": "public.f_chg(int)", "search_path": "public"},
        },
        "grants": [
            {"role": "r1", "object_type": "table", "object": "public.keep", "privileges": ["SELECT", "INSERT"]},
            {"role": "r2", "object_type": "table", "object": "public.keep", "privileges": ["SELECT"]},
        ],
    }
    target = {
        "schema_version": "2",
        "tables": {
            "public.keep": {
                "columns": [
                    {"name": "wide", "type": "bigint"},
                    {"name": "narrow", "type": "integer"},
                    {"name": "nn", "type": "text", "not_null": True},
                ],
                "constraints": [{"name": "ck_chg", "kind": "check", "expression": "wide >= 0"}],
                "indexes": [{"name": "ix_chg", "columns": ["narrow"], "unique": False}],
                "triggers": [],
            },
        },
        "functions": {
            "public.f_chg(int)": {"name": "public.f_chg", "signature": "public.f_chg(int)", "search_path": "pg_catalog"},
        },
        "grants": [
            {"role": "r1", "object_type": "table", "object": "public.keep", "privileges": ["SELECT", "UPDATE"]},
            {"role": "r2", "object_type": "table", "object": "public.keep", "privileges": ["SELECT"]},
        ],
    }
    prof = dg.get_profile("generic-postgres")
    prof["compatibility"]["supported_base_revisions"] = ["9"]
    prof["compatibility"]["supported_target_revisions"] = ["3"]
    prof["compatibility"]["allow_type_widening"] = False
    type_changes = [
        {"table": "public.keep", "column": "wide", "old_type": "int", "new_type": "bigint",
         "classification": "widening", "path": "m.sql"},
        {"table": "public.keep", "column": "narrow", "old_type": "bigint", "new_type": "int",
         "classification": "narrowing", "path": "m.sql"},
    ]
    unsafe = [{"code": "UPGRADE_UNSAFE_NOT_NULL_ADD", "table": "public.keep", "column": "x", "path": "m.sql"}]
    base_n = dg.normalize_catalog(base)
    target_n = dg.normalize_catalog(target)
    v = dg._upgrade_violations(base_n, target_n, prof, type_changes=type_changes, unsafe_changes=unsafe,
                               base_revision="10", target_revision="2")
    codes = _codes(v)
    assert {
        "UPGRADE_TABLE_REMOVED", "UPGRADE_COLUMN_REMOVED", "UPGRADE_COLUMN_TYPE_CHANGED",
        "UPGRADE_COLUMN_TYPE_INCOMPATIBLE", "UPGRADE_COLUMN_NOT_NULL_TIGHTENED",
        "UPGRADE_CONSTRAINT_REMOVED", "UPGRADE_CONSTRAINT_CHANGED", "UPGRADE_INDEX_REMOVED",
        "UPGRADE_INDEX_CHANGED", "UPGRADE_TRIGGER_REMOVED", "UPGRADE_FUNCTION_REMOVED",
        "UPGRADE_FUNCTION_CHANGED", "UPGRADE_GRANT_REDUCED", "UPGRADE_GRANT_EXPANDED",
        "UPGRADE_UNSAFE_NOT_NULL_ADD", "UPGRADE_UNSUPPORTED_BASE_REVISION",
        "UPGRADE_UNSUPPORTED_TARGET_REVISION", "UPGRADE_DOWNGRADE_NOT_ALLOWED",
    } <= codes, codes

    # Non-numeric schema_version triggers ValueError -> caught in downgrade comparison (3592-3593).
    v_nonnum = dg._upgrade_violations(
        dg.normalize_catalog({"schema_version": "abc", "tables": {}}),
        dg.normalize_catalog({"schema_version": "def", "tables": {}}),
        prof, type_changes=[], unsafe_changes=[],
    )
    assert "UPGRADE_DOWNGRADE_NOT_ALLOWED" not in _codes(v_nonnum)

    # require_additive=True overrides permissive allow_* flags and allow_type_widening=False.
    prof_add = dg.get_profile("generic-postgres")
    prof_add["compatibility"].update({
        "require_additive": True, "allow_table_removal": True, "allow_column_removal": True,
        "allow_constraint_removal": True, "allow_index_removal": True, "allow_function_removal": True,
        "allow_type_widening": False, "allow_grant_reduction": True,
    })
    v_add = dg._upgrade_violations(base_n, target_n, prof_add, type_changes=type_changes, unsafe_changes=[])
    assert "UPGRADE_TABLE_REMOVED" in _codes(v_add)
    assert "UPGRADE_COLUMN_TYPE_CHANGED" in _codes(v_add)
    assert "UPGRADE_GRANT_REDUCED" not in _codes(v_add)  # allow_grant_reduction=True respected


def test_check_upgrade_compatibility_input_forms(tmp_path: Path) -> None:
    base_sql = "CREATE TABLE t (id int);"
    base_sql_path = _write(tmp_path / "base.sql", base_sql)
    base_json_path = _write(tmp_path / "base.json", json.dumps({
        "schema_version": "1", "tables": {"public.t": {"columns": [{"name": "id", "type": "int"}]}}
    }))
    cand_cat = {"schema_version": "2", "tables": {"public.t": {"columns": [{"name": "id", "type": "bigint"}]}}}

    # Candidate Mapping with schema_version from target_schema_version arg and without.
    r1 = dg.check_upgrade_compatibility(base_sql, cand_cat, base_schema_version="1", target_schema_version="2")
    assert r1["kind"] == "upgrade-compatibility" and r1["status"] == "PASS"
    assert r1["target_revision"] == "2" and r1["base_revision"] == "1"

    r2 = dg.check_upgrade_compatibility(base_sql, cand_cat, base_schema_version="1")
    assert r2["target_revision"] == "2"

    # Candidate from .json catalog file path? Candidate only Mapping is special; str path is migration input.
    # Base input variants: .json file, .sql file, inline SQL string.
    cand_dir = tmp_path / "migs"
    _write(cand_dir / "0001_add_col.sql", "BEGIN;\nALTER TABLE t ADD COLUMN extra text;\nCOMMIT;")
    rj = dg.check_upgrade_compatibility(base_json_path, str(cand_dir), base_schema_version="1")
    assert rj["status"] == "PASS"
    rs = dg.check_upgrade_compatibility(base_sql_path, str(cand_dir), base_schema_version="1")
    assert rs["status"] == "PASS"
    r_inline = dg.check_upgrade_compatibility(base_sql, str(cand_dir / "0001_add_col.sql"),
                                              target_schema_version="5", base_schema_version="1")
    assert r_inline["target_catalog"]["schema_version"] == "5"
    assert r_inline["target_revision"] == "5"

    # Candidate path is a single .sql file; target_schema_version None preserves computed target revision.
    r_single = dg.check_upgrade_compatibility(base_sql, str(cand_dir / "0001_add_col.sql"), base_schema_version="1")
    assert r_single["base_catalog"]["schema_version"] == "1"

    # Invalid approvals argument is swallowed into empty approvals list (5055-5056).
    r_bad_appr = dg.check_upgrade_compatibility(base_sql, str(cand_dir), approvals=123, base_schema_version="1")
    assert r_bad_appr["kind"] == "upgrade-compatibility"

    # Narrowing candidate catalog returns FAIL with upgrade_violations populated.
    cand_narrow = {"tables": {"public.t": {"columns": [{"name": "id", "type": "smallint"}]}}}
    r_fail = dg.check_upgrade_compatibility(cand_cat, cand_narrow)
    assert r_fail["status"] == "FAIL"
    assert any(v["code"] == "UPGRADE_COLUMN_TYPE_INCOMPATIBLE" for v in r_fail["upgrade_violations"])

    with pytest.raises(ValueError, match="unsupported base input"):
        dg.check_upgrade_compatibility(12345, cand_cat)
    r_inline_no_ver = dg.check_upgrade_compatibility("CREATE TABLE x (a int);\n", cand_cat, target_schema_version="3")
    assert r_inline_no_ver["target_catalog"]["schema_version"] == "3"


# ---------------------------------------------------------------------------
# Live psql boundary (mocked), _run_psql_query and probe_live_catalog
# ---------------------------------------------------------------------------


def test_run_psql_query_timeout_oserror_and_pgoptions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGOPTIONS", "-c statement_timeout=1000")

    def fake_timeout(*args, **kwargs):
        # Verify read-only PGOPTIONS was appended without losing existing options.
        env = kwargs.get("env", {})
        assert "statement_timeout=1000" in env["PGOPTIONS"]
        assert "default_transaction_read_only=on" in env["PGOPTIONS"]
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=1)

    monkeypatch.setattr(dg.subprocess, "run", fake_timeout)
    assert dg._run_psql_query("psql", "postgresql://example", "SELECT 1", 1) == (None, "", "timeout")

    def fake_oserror(*args, **kwargs):
        raise OSError("no psql")

    monkeypatch.setattr(dg.subprocess, "run", fake_oserror)
    assert dg._run_psql_query("psql", "postgresql://example", "SELECT 1", 1) == (None, "", "oserror")

    class _Res:
        returncode = 3
        stdout = ""
        stderr = "boom"

    monkeypatch.setattr(dg.subprocess, "run", lambda *a, **k: _Res())
    assert dg._run_psql_query("psql", "postgresql://example", "SELECT 1", 1) == (3, "", "failed")


def test_probe_live_catalog_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    # Invalid schema identifier -> UNKNOWN invalid_schema without calling which().
    r = dg.probe_live_catalog("postgresql://u:p@h/db", schema="bad;schema")
    assert r["status"] == "UNKNOWN" and r["reason"] == "invalid_schema"
    # Missing DSN -> NOT_RUN dsn_not_provided.
    r = dg.probe_live_catalog("   ")
    assert r["status"] == "NOT_RUN" and r["reason"] == "dsn_not_provided" and r["dsn_present"] is False
    # psql binary missing -> NOT_RUN psql_unavailable.
    monkeypatch.setattr(dg.shutil, "which", lambda name: None)
    r = dg.probe_live_catalog("postgresql://h/db")
    assert r["status"] == "NOT_RUN" and r["reason"] == "psql_unavailable"

    monkeypatch.setattr(dg.shutil, "which", lambda name: "/usr/bin/psql")
    dsn = "postgresql://secret-user:supersecretpass@db.internal:5432/app"

    # Timeout / failed / invalid JSON / invalid payload shapes / normalize error.
    monkeypatch.setattr(dg, "_run_psql_query", lambda *a, **k: (None, "", "timeout"))
    r = dg.probe_live_catalog(dsn)
    assert r["reason"] == "psql_timeout" and r["status"] == "UNKNOWN"
    assert "supersecretpass" not in json.dumps(r)

    monkeypatch.setattr(dg, "_run_psql_query", lambda *a, **k: (2, "", "failed"))
    r = dg.probe_live_catalog(dsn)
    assert r["reason"] == "psql_failed" and r["returncode"] == 2

    monkeypatch.setattr(dg, "_run_psql_query", lambda *a, **k: (0, "{not json", "ok"))
    r = dg.probe_live_catalog(dsn)
    assert r["reason"] == "invalid_catalog_json"

    monkeypatch.setattr(dg, "_run_psql_query", lambda *a, **k: (0, json.dumps({"foo": 1}), "ok"))
    r = dg.probe_live_catalog(dsn)
    assert r["reason"] == "invalid_catalog_payload"

    # Monkeypatch normalize_catalog to raise ValueError on payload -> invalid_catalog_payload.
    orig_norm = dg.normalize_catalog
    monkeypatch.setattr(dg, "normalize_catalog", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")))
    monkeypatch.setattr(dg, "_run_psql_query", lambda *a, **k: (0, json.dumps({"tables": []}), "ok"))
    r = dg.probe_live_catalog(dsn)
    assert r["reason"] == "invalid_catalog_payload" and r["status"] == "UNKNOWN"
    monkeypatch.setattr(dg, "normalize_catalog", orig_norm)

    # schema_version_table invalid identifier.
    r = dg.probe_live_catalog(dsn, schema_version_table="bad;table")
    assert r["reason"] == "invalid_schema_version_table"

    # schema_version_table exists and returns version.
    calls = []

    def fake_query(psql, d, sql, timeout):
        calls.append(sql)
        if "json_build_object" in sql:
            return 0, json.dumps({"tables": [], "functions": [], "grants": []}), "ok"
        if sql.startswith("SELECT to_regclass("):
            return 0, "t\n", "ok"
        if "max(version)" in sql:
            return 0, "42\n", "ok"
        return 1, "", "failed"

    monkeypatch.setattr(dg, "_run_psql_query", fake_query)
    r = dg.probe_live_catalog(dsn, schema_version_table="schema_migrations")
    assert r["status"] == "PASS" and r["catalog"]["schema_version"] == "42"
    assert any("public.schema_migrations" in sql for sql in calls)
    assert "schema_migrations" in json.dumps(r["catalog"]) or r["catalog"]["schema_version"] == "42"

    # Dotted schema_version_table and table absent branch (check_out != "t").
    def fake_query_absent(psql, d, sql, timeout):
        if "to_regclass" in sql:
            return 0, "f\n", "ok"
        return 0, json.dumps({"tables": []}), "ok"

    monkeypatch.setattr(dg, "_run_psql_query", fake_query_absent)
    r2 = dg.probe_live_catalog(dsn, schema_version_table="public.versions")
    assert r2["status"] == "PASS" and r2["catalog"]["schema_version"] is None

    # Version query returns non-ok or empty -> catalog unchanged.
    def fake_query_empty_v(psql, d, sql, timeout):
        if "to_regclass" in sql:
            return 0, "t", "ok"
        if "max(version)" in sql:
            return 0, "   \n", "ok"
        return 0, json.dumps({"tables": []}), "ok"

    monkeypatch.setattr(dg, "_run_psql_query", fake_query_empty_v)
    r3 = dg.probe_live_catalog(dsn, schema_version_table="public.versions")
    assert r3["status"] == "PASS" and r3["catalog"]["schema_version"] is None


# ---------------------------------------------------------------------------
# _resolve_migration_input, _load_base_catalog, evaluate_governance core paths
# ---------------------------------------------------------------------------


def test_resolve_migration_input_and_manifest_mapping(tmp_path: Path) -> None:
    prof = dg.get_profile("generic-postgres")
    assert dg._resolve_migration_input(None, profile_doc=prof) == ([], [], {})

    mpath = _write(tmp_path / "migs" / "0005_five.sql", "BEGIN;\nSELECT 5;\nCOMMIT;")
    manifest = dg.load_migration_manifest(
        _write(tmp_path / "migs" / "m.json", json.dumps({
            "schema": dg.MIGRATION_MANIFEST_SCHEMA,
            "target_revision": "r5", "schema_version": "5", "base_revision": "4",
            "migrations": [{"path": "0005_five.sql", "version": 5}],
        }))
    )
    # MigrationManifest passed via manifest kwarg.
    items, viols, meta = dg._resolve_migration_input(manifest=manifest, profile_doc=prof)
    assert len(items) == 1 and viols == [] and meta["target_revision"] == "r5"
    # MigrationManifest passed positionally as migrations.
    items2, _, meta2 = dg._resolve_migration_input(manifest, profile_doc=prof)
    assert len(items2) == 1 and meta2["base_revision"] == "4"
    # Mapping manifest passed via manifest kwarg (relative paths resolved against repo_root).
    items3, viols3, meta3 = dg._resolve_migration_input(
        manifest={"schema": dg.MIGRATION_MANIFEST_SCHEMA, "target_revision": "mr",
                  "migrations": [{"path": "migs/0005_five.sql", "version": 5}]},
        repo=tmp_path, profile_doc=prof,
    )
    assert len(items3) == 1 and viols3 == [] and meta3["target_revision"] == "mr"
    # Unsupported manifest input type.
    items4, viols4, meta4 = dg._resolve_migration_input(manifest=12345, profile_doc=prof)
    assert items4 == [] and viols4[0]["code"] == "MIGRATION_MANIFEST_INVALID" and meta4 == {}
    # manifest_path precedence.
    items5, _, meta5 = dg._resolve_migration_input(
        manifest_path=tmp_path / "migs" / "m.json", manifest={"ignored": 1}, profile_doc=prof
    )
    assert len(items5) == 1 and meta5["schema_version"] == "5"

    # MigrationDiscovery passed as migrations.
    disc = dg.discover_migrations(tmp_path / "migs")
    disc.metadata["custom"] = True
    items6, _, meta6 = dg._resolve_migration_input(disc, profile_doc=prof)
    assert len(items6) >= 1 and meta6["custom"] is True

    # String path to missing input.
    items7, viols7, _ = dg._resolve_migration_input(tmp_path / "nonexistent", profile_doc=prof)
    assert items7 == [] and viols7[0]["code"] == "MIGRATION_DIR_MISSING"

    # Single .sql file with matching filename and non-matching filename, plus bad regex pattern profile.
    items8, viols8, _ = dg._resolve_migration_input(str(mpath), profile_doc=prof)
    assert len(items8) == 1 and viols8 == [] and items8[0].version == 5 and items8[0].revision_id == "0005"
    odd_sql = _write(tmp_path / "odd.sql", "SELECT 1;")
    items9, _, _ = dg._resolve_migration_input(odd_sql, profile_doc=prof)
    assert items9[0].version == 1 and items9[0].name == "odd"
    bad_re_prof = copy.deepcopy(prof)
    bad_re_prof["migration_rules"]["filename_pattern"] = "([unclosed"
    items10, viols10, _ = dg._resolve_migration_input(str(mpath), profile_doc=bad_re_prof)
    assert len(items10) == 1 and viols10 == [] and items10[0].version == 1

    # Sequence of mixed items: MigrationFile, valid dict, missing dict path, bad version dict,
    # valid str path, missing str path, bad regex str path, unsupported int item.
    m_existing = items8[0]
    seq_in = [
        m_existing,
        {"path": str(mpath), "version": 7, "revision_id": "r7"},
        {"path": str(tmp_path / "missing_a.sql"), "version": 1},
        {"path": str(mpath), "version": 0},
        str(odd_sql),
        str(tmp_path / "missing_b.sql"),
        99,
    ]
    out_items, out_viols, _ = dg._resolve_migration_input(seq_in, profile_doc=prof)
    assert [m.version for m in out_items] == [5, 7, 5]
    assert out_viols and {v["code"] for v in out_viols} == {
        "MIGRATION_FILE_MISSING", "MIGRATION_VERSION_INVALID", "MIGRATION_INPUT_INVALID"
    }

    # Regex error and version ValueError inside sequence str path branch.
    pat_alpha_prof = copy.deepcopy(prof)
    pat_alpha_prof["migration_rules"]["filename_pattern"] = r"(?P<version>[a-z]+)_[^/]+\.sql"
    seq_alpha = tmp_path / "abc_item.sql"
    _write(seq_alpha, "SELECT 1;")
    out_a, _, _ = dg._resolve_migration_input([str(seq_alpha)], profile_doc=pat_alpha_prof)
    assert len(out_a) == 1 and out_a[0].version == 1  # ValueError on int('abc') caught
    out_b, _, _ = dg._resolve_migration_input([str(mpath)], profile_doc=bad_re_prof)
    assert len(out_b) == 1 and out_b[0].version == 1  # re.error caught

    # Unsupported non-sequence input.
    _, viols_bad, _ = dg._resolve_migration_input(42, profile_doc=prof)
    assert viols_bad[0]["code"] == "MIGRATION_INPUT_INVALID"
    _, viols_bytes, _ = dg._resolve_migration_input(b"bytes", profile_doc=prof)
    assert viols_bytes[0]["code"] == "MIGRATION_INPUT_INVALID"


def test_load_base_catalog_variants(tmp_path: Path) -> None:
    sql_file = _write(tmp_path / "b.sql", "CREATE TABLE bt (id int PRIMARY KEY);")
    assert "public.bt" in dg._load_base_catalog(None, sql_file)["tables"]
    # Single-line string pointing to existing file (no newline).
    assert "public.bt" in dg._load_base_catalog(None, str(sql_file))["tables"]
    # Inline SQL with newline.
    assert "public.c" in dg._load_base_catalog(None, "CREATE TABLE c (x int);\n")["tables"]
    assert dg._load_base_catalog(None, None) is None
    assert "public.t" in dg._load_base_catalog({"tables": {"public.t": {}}}, None)["tables"]


def test_evaluate_governance_core_edge_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Approvals load failure -> APPROVALS_INVALID in both replay_migrations and evaluate_governance.
    bad_appr_file = _write(tmp_path / "bad_appr.json", "{broken")
    r_ap = dg.replay_migrations(None, approvals=bad_appr_file, observed_at=NOW)
    assert "APPROVALS_INVALID" in _codes(r_ap["violations"])
    r_ap2 = dg.evaluate_governance("generic-postgres", approvals=bad_appr_file, observed_at=NOW)
    assert "APPROVALS_INVALID" in _codes(r_ap2["violations"])

    # Base catalog invalid JSON path -> BASE_CATALOG_INVALID.
    bad_base = _write(tmp_path / "bad_base.json", "{broken")
    r_base = dg.evaluate_governance("generic-postgres", base_catalog=bad_base, observed_at=NOW)
    assert "BASE_CATALOG_INVALID" in _codes(r_base["violations"])
    assert r_base["status"] == "FAIL"

    # Invalid expected/reproduced/observed catalog inputs -> specific violation codes.
    r_inv = dg.evaluate_governance(
        "generic-postgres",
        expected_catalog=[1, 2],  # not a Mapping -> ValueError
        reproduced_catalog=[3],
        observed_catalog=[4],
        observed_at=NOW,
    )
    codes_inv = _codes(r_inv["violations"])
    assert {"EXPECTED_CATALOG_INVALID", "REPRODUCED_CATALOG_INVALID", "OBSERVED_CATALOG_INVALID"} <= codes_inv

    # Only expected snapshot provided -> expected_source=expected_snapshot, critical checks run,
    # reproduced None -> reproduced_status NOT_RUN; require_observed_catalog=True -> PARTIAL.
    exp_snap = {"schema_version": "1", "tables": {"public.a": {"columns": [{"name": "id", "type": "int"}]}}}
    r_exp_only = dg.evaluate_governance(
        "generic-postgres", expected_catalog=exp_snap, require_observed_catalog=True, observed_at=NOW,
    )
    assert r_exp_only["status"] == "PARTIAL"
    assert r_exp_only["catalogs"]["expected"]["source"] == "expected_snapshot"
    assert r_exp_only["catalogs"]["reproduced"]["status"] == "NOT_RUN"
    assert r_exp_only["catalogs"]["observed"]["status"] == "NOT_RUN"

    # No inputs at all -> status NOT_RUN, scope_mode none, fallback evidence and notes.
    r_none = dg.evaluate_governance("generic-postgres", observed_at=NOW)
    assert r_none["status"] == "NOT_RUN" and r_none["verdict"] == "INCOMPLETE"
    assert r_none["scope"]["mode"] == "none"
    assert r_none["evidence"] == [{"kind": "input", "reference": "no-sql-or-catalog-input", "sha256": None}]
    assert "no migrations or expected catalog provided" in r_none["notes"]

    # Discovery violations only (missing migrations_dir) with no migrations/base -> static None branch (4415-4417).
    r_disc = dg.evaluate_governance("generic-postgres", migrations_dir=tmp_path / "no_such_dir", observed_at=NOW)
    assert "MIGRATION_DIR_MISSING" in _codes(r_disc["violations"])
    assert r_disc["migration_validation"]["status"] == "NOT_RUN"
    assert r_disc["status"] == "FAIL"  # CRITICAL violation present

    # Discovery violations with target_revision metadata and static None: pass manifest metadata via _evaluate_core.
    prof = dg.get_profile("generic-postgres")
    r_core = dg._evaluate_core(
        prof, [], [{"code": "CUSTOM_PRE", "severity": "LOW", "path": "p", "rule": "r", "message": "m", "evidence": ""}],
        manifest_metadata={"target_revision": "T9", "schema_version": "8",
                           "affected_api_contracts": "api.x", "affected_tasks": "T-1", "affected_agents": "ag-1"},
        expected_catalog_input=exp_snap, observed_at=NOW,
    )
    assert r_core["migration_validation"]["target_revision"] == "T9"
    assert r_core["migration_validation"]["status"] == "NOT_RUN"

    # Empty migrations + manifest target_revision None -> migration_validation target_revision None (4602).
    r_core2 = dg._evaluate_core(prof, [], [], expected_catalog_input=exp_snap, observed_at=NOW)
    assert r_core2["migration_validation"]["target_revision"] is None

    # static is None and source_sha/baseline_sha invalid -> SOURCE_SHA_INVALID / BASELINE_SHA_INVALID added at 4621-4643.
    r_sha = dg._evaluate_core(
        prof, [], [], expected_catalog_input=exp_snap, source_sha="badsha", baseline_sha="alsobad",
        repo=tmp_path, observed_at=NOW,
    )
    assert r_sha["source_sha"] == "UNRESOLVED" and r_sha["baseline_sha"] == "UNRESOLVED"
    assert {"SOURCE_SHA_INVALID", "BASELINE_SHA_INVALID"} <= _codes(r_sha["violations"])
    assert r_sha["status"] == "FAIL"
    sha40 = "a" * 40
    r_sha_ok = dg._evaluate_core(prof, [], [], expected_catalog_input=exp_snap, source_sha=sha40,
                                 baseline_sha=sha40, observed_at=NOW)
    assert r_sha_ok["source_sha"] == sha40 and r_sha_ok["baseline_sha"] == sha40
    # source_sha None resolves from repo (non-git tmp_path -> None -> UNRESOLVED, line 4630-4631).
    r_sha_repo = dg._evaluate_core(prof, [], [], expected_catalog_input=exp_snap, repo=tmp_path, observed_at=NOW)
    assert r_sha_repo["source_sha"] == "UNRESOLVED"

    # Explicit expected compared against SQL-derived expected (line 4434-4438).
    sql_mig = tmp_path / "m1" / "0001_a.sql"
    _write(sql_mig, "BEGIN;\nCREATE TABLE a (id integer);\nCOMMIT;")
    diff_exp = {"tables": {"public.a": {"columns": [{"name": "id", "type": "bigint"}]}}}
    r_both_exp = dg.evaluate_governance("generic-postgres", migrations=[str(sql_mig)],
                                        expected_catalog=diff_exp, observed_at=NOW)
    assert "SCHEMA_DRIFT_COLUMN_TYPE" in _codes(r_both_exp["violations"])

    # Reproduced catalog with expected=None (4546-4547 -> reproduced_status PASS).
    r_rep_only = dg.evaluate_governance("generic-postgres", reproduced_catalog=exp_snap, observed_at=NOW)
    assert r_rep_only["catalogs"]["reproduced"]["status"] == "PASS"
    assert r_rep_only["catalogs"]["expected"]["status"] == "NOT_RUN"

    # Live probe PASS without observed snapshot -> observed from live (live_read_only scope), then with observed snapshot -> compare (4495-4503).
    live_cat = dg.normalize_catalog(exp_snap)
    monkeypatch.setattr(dg, "probe_live_catalog", lambda dsn, schema_version_table=None: {
        "status": "PASS", "catalog": live_cat, "method": "psql_read_only", "dsn_present": True, "returncode": 0, "reason": None,
    })
    r_live = dg.evaluate_governance("generic-postgres", expected_catalog=exp_snap, dsn="postgresql://x",
                                    observed_at=NOW)
    assert r_live["status"] == "PASS"
    assert r_live["scope"]["mode"] == "live_read_only"
    assert r_live["catalogs"]["observed"]["source"] == "live_read_only"
    assert r_live["live_inspection"]["status"] == "PASS"

    # Live probe PASS + observed snapshot differs -> compare_catalogs on observed vs live (4496-4499).
    obs_diff = {"schema_version": "1", "tables": {"public.a": {"columns": [{"name": "id", "type": "text"}]}}}
    r_live_cmp = dg.evaluate_governance("generic-postgres", expected_catalog=exp_snap,
                                        observed_catalog=obs_diff, dsn="postgresql://x", observed_at=NOW)
    assert r_live_cmp["status"] == "FAIL"
    assert r_live_cmp["catalogs"]["observed"]["source"] == "observed_snapshot"

    # Live probe UNKNOWN: require_live False -> PARTIAL (observed_status UNKNOWN, note live unavailable, live evidence not PASS).
    monkeypatch.setattr(dg, "probe_live_catalog", lambda dsn, schema_version_table=None: {
        "status": "UNKNOWN", "catalog": None, "method": "psql_read_only", "dsn_present": True,
        "returncode": 1, "reason": "psql_failed",
    })
    r_part = dg.evaluate_governance("generic-postgres", expected_catalog=exp_snap, dsn="postgresql://x",
                                    observed_at=NOW)
    assert r_part["status"] == "PARTIAL" and r_part["verdict"] == "INCOMPLETE"
    assert r_part["catalogs"]["observed"]["status"] == "UNKNOWN"
    assert r_part["checks"][-1]["status"] == "UNKNOWN"

    # require_live=True with failing live -> BLOCKED; require_live=True with live NOT_RUN (dsn None) -> BLOCKED (4566-4567).
    r_block = dg.evaluate_governance("generic-postgres", expected_catalog=exp_snap, dsn="postgresql://x",
                                     require_live=True, observed_at=NOW)
    assert r_block["status"] == "BLOCKED" and r_block["verdict"] == "BLOCKED"
    r_block2 = dg.evaluate_governance("generic-postgres", expected_catalog=exp_snap,
                                      require_live=True, observed_at=NOW)
    assert r_block2["status"] == "BLOCKED"

    # base_catalog with non-integer schema_version -> base_version None branch (3649-3650).
    mig_v2 = tmp_path / "mv2" / "0002_b.sql"
    _write(mig_v2, "BEGIN;\nALTER TABLE a ADD COLUMN b int;\nCOMMIT;")
    r_base_ver = dg.evaluate_governance(
        "generic-postgres",
        migrations=[str(mig_v2)],
        base_catalog={"schema_version": "non-numeric", "tables": {"public.a": {"columns": [{"name": "id", "type": "int"}]}}},
        observed_at=NOW,
    )
    assert r_base_ver["upgrade_compatibility"]["configured"] is True

    # _load_base_catalog/base_schema_version gap validation base_version skips 1 -> gaps start after base_version.
    m_gap = tmp_path / "mgap" / "0003_c.sql"
    _write(m_gap, "BEGIN;\nCREATE TABLE c (x int);\nCOMMIT;")
    r_gap = dg.replay_migrations([str(m_gap)], base_catalog={"schema_version": "1"}, observed_at=NOW)
    assert r_gap["migration_validation"]["sequence"]["gaps"] == [2]


def test_main_cli_in_process(tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    # profile subcommand writes to output file and stdout.
    out_prof = tmp_path / "out" / "profile.json"
    rc = dg.main(["profile", "--name", "financial-postgres", "--output", str(out_prof)])
    assert rc == dg.EXIT_PASS
    assert json.loads(out_prof.read_text())["profile"] == "financial-postgres"
    out = capsys.readouterr().out
    assert json.loads(out)["schema"] == dg.PROFILE_SCHEMA

    # fingerprint subcommand.
    cat_file = _write(tmp_path / "cat.json", json.dumps({"schema_version": "1", "tables": {"public.t": {"columns": []}}}))
    rc_fp = dg.main(["fingerprint", "--catalog", str(cat_file)])
    assert rc_fp == dg.EXIT_PASS
    fp_doc = json.loads(capsys.readouterr().out)
    assert fp_doc["schema"] == dg.CATALOG_SCHEMA and len(fp_doc["fingerprint"]) == 64

    # validate subcommand PASS and FAIL exit codes with output file.
    mdir = tmp_path / "migs"
    _write(mdir / "0001_ok.sql", "BEGIN;\nCREATE TABLE ok_t (id int PRIMARY KEY);\nCOMMIT;")
    out_rec = tmp_path / "out" / "receipt.json"
    rc_val = dg.main(["validate", "--profile", "generic-postgres", "--migrations-dir", str(mdir),
                      "--schema-version", "1", "--observed-at", NOW, "--output", str(out_rec)])
    assert rc_val == dg.EXIT_PASS
    assert json.loads(out_rec.read_text())["status"] == "PASS"
    capsys.readouterr()

    _write(mdir / "0002_bad.sql", "DROP TABLE ok_t;")  # unwrapped + unapproved destructive -> FAIL
    rc_fail = dg.main(["validate", "--profile", "generic-postgres", "--migrations-dir", str(mdir),
                       "--require-observed", "--observed-at", NOW])
    assert rc_fail == dg.EXIT_FAIL
    assert json.loads(capsys.readouterr().out)["status"] == "FAIL"

    # Error branch: ValueError from unknown profile -> EXIT_INCOMPLETE and JSON error on stderr.
    rc_err = dg.main(["profile", "--name", "no-such-profile"])
    assert rc_err == dg.EXIT_INCOMPLETE
    err = json.loads(capsys.readouterr().err)
    assert err["kind"] == "error" and err["status"] == "BLOCKED" and err["error_code"] == "ValueError"

    # OSError on missing catalog file -> EXIT_INCOMPLETE.
    rc_os = dg.main(["fingerprint", "--catalog", str(tmp_path / "missing.json")])
    assert rc_os == dg.EXIT_INCOMPLETE
    assert json.loads(capsys.readouterr().err)["error_code"] == "FileNotFoundError"

    # Fallback return EXIT_INCOMPLETE after try (line 5216) via fake parser with unknown command.
    class _FakeParser:
        def parse_args(self, argv):
            return argparse.Namespace(command="unexpected")

    monkeypatch.setattr(dg, "_build_parser", lambda: _FakeParser())
    assert dg.main([]) == dg.EXIT_INCOMPLETE


def test_manifest_from_mapping_error_branches_and_misc_targets(tmp_path: Path) -> None:
    prof = dg.get_profile("generic-postgres")
    non_utf8 = tmp_path / "bad_utf8.sql"
    non_utf8.write_bytes(b"\xff\xfe")
    good_sql = _write(tmp_path / "ok.sql", "SELECT 1;")
    doc = {
        "schema": "wrong-schema",
        "target_revision": "t-rev",
        "target_schema_version": "4",
        "migrations": [
            123,
            {"path": "", "version": True},
            {"path": "missing-rel.sql", "version": 1},
            {"path": str(non_utf8), "version": 2},
            {"path": str(good_sql), "version": 3, "sha256": "f" * 64},
            {"path": str(good_sql), "version": 4, "name": "named_mig"},
        ],
    }
    items, viols, meta = dg._resolve_migration_input(manifest=doc, profile_doc=prof, repo=tmp_path)
    assert len(items) == 2 and items[-1].name == "named_mig" and items[-1].revision_id == "0004"
    assert items[0].version == 3
    assert meta["target_revision"] == "t-rev" and meta["schema_version"] == "4"
    codes = _codes(viols)
    assert {
        "MIGRATION_MANIFEST_SCHEMA_INVALID", "MIGRATION_MANIFEST_INVALID",
        "MIGRATION_FILE_MISSING", "MIGRATION_READ_ERROR", "MIGRATION_CONTENT_HASH_MISMATCH",
    } <= codes

    doc_bad_list = {"migrations": "not-a-list"}
    _, viols_bl, _ = dg._resolve_migration_input(manifest=doc_bad_list, profile_doc=prof, repo=tmp_path)
    assert _codes(viols_bl) == {"MIGRATION_MANIFEST_SCHEMA_INVALID", "MIGRATION_MANIFEST_INVALID"}

    # discover_migrations skips directory whose name ends with .sql (path.is_file() False at 3053-3054).
    mdir = tmp_path / "m_dir"
    (mdir / "0009_fake.sql").mkdir(parents=True)
    _write(mdir / "0001_real.sql", "BEGIN;\nCREATE TABLE real_t (id int);\nCOMMIT;")
    d = dg.discover_migrations(mdir)
    assert len(d.migrations) == 1 and d.migrations[0].version == 1

    # _normalize_affected str branch via replay_migrations affected_* strings.
    r_aff = dg.replay_migrations([str(mdir / "0001_real.sql")], affected_tasks="TASK-ONLY",
                                 affected_api_contracts="api.one", affected_agents="agent-one", observed_at=NOW)
    assert r_aff["registry"][0]["affected_tasks"] == ["TASK-ONLY"]
    assert r_aff["registry"][0]["affected_api_contracts"] == ["api.one"]
    assert r_aff["registry"][0]["affected_agents"] == ["agent-one"]

    # _catalog_to_state copies triggers, functions and grants; used via base_catalog in replay.
    base_cat = {
        "schema_version": "1",
        "tables": {
            "public.bt": {
                "columns": [{"name": "id", "type": "int", "not_null": True}],
                "triggers": [{"name": "btrig", "table": "public.bt"}],
            }
        },
        "functions": {"public.bf(int)": {"name": "public.bf", "signature": "public.bf(int)", "security_definer": False}},
        "grants": [{"role": "r", "object_type": "table", "object": "public.bt", "privileges": ["SELECT"]}],
    }
    c_state = dg._catalog_to_state(dg.normalize_catalog(base_cat))
    assert "btrig" in c_state["tables"]["public.bt"]["triggers"]
    assert "public.bf(integer)" in c_state["functions"]
    r_base_replay = dg.replay_migrations([str(mdir / "0001_real.sql")], base_catalog=base_cat, observed_at=NOW)
    assert r_base_replay["upgrade_compatibility"]["configured"] is True

    # Empty migration (only comments) triggers MIGRATION_EMPTY in _run_static.
    empty_m = _write(tmp_path / "empty_m" / "0001_empty.sql", "-- only a comment\n/* nothing */\n")
    r_empty = dg.replay_migrations(str(empty_m.parent), observed_at=NOW)
    assert "MIGRATION_EMPTY" in _codes(r_empty["violations"])

    # detect_set filtering skips drop_table when detect=['truncate'] (line 3713-3714).
    prof_narrow = dg.get_profile("generic-postgres")
    prof_narrow["migration_rules"]["destructive_change"]["detect"] = ["truncate"]
    m_narrow = _write(tmp_path / "narrow" / "0001_n.sql",
                      "BEGIN;\nCREATE TABLE nt (id int);\nDROP TABLE nt;\nTRUNCATE nt;\nCOMMIT;")
    r_narrow = dg.replay_migrations(str(m_narrow.parent), prof_narrow, observed_at=NOW)
    codes_found = [d["code"] for d in r_narrow["migration_validation"]["destructive"]]
    assert codes_found == ["DESTRUCTIVE_TRUNCATE"]

    # _run_static with migrations_list empty and base_catalog set -> migration_status NOT_RUN (3844).
    r_static_empty = dg.replay_migrations([], base_catalog={"schema_version": "1", "tables": {}}, observed_at=NOW)
    assert r_static_empty["migration_validation"]["status"] == "NOT_RUN"
    assert r_static_empty["catalogs"]["expected"]["status"] == "PASS"

    # Single .sql path string with pattern version group failing int() (4267-4268).
    alpha_sql = _write(tmp_path / "xyz_name.sql", "SELECT 1;")
    prof_alpha = dg.get_profile("generic-postgres")
    prof_alpha["migration_rules"]["filename_pattern"] = r"(?P<version>[a-z]+)_(?P<name>[a-z]+)\.sql"
    items_alpha, viols_alpha, _ = dg._resolve_migration_input(str(alpha_sql), profile_doc=prof_alpha)
    assert len(items_alpha) == 1 and items_alpha[0].version == 1 and viols_alpha == []
    # Version group empty string (groups.get("version") falsy -> "" -> int("") ValueError).
    empty_v_sql = _write(tmp_path / "_name.sql", "SELECT 1;")
    prof_empty_v = dg.get_profile("generic-postgres")
    prof_empty_v["migration_rules"]["filename_pattern"] = r"(?P<version>\d*)_(?P<name>[a-z]+)\.sql"
    items_ev, _, _ = dg._resolve_migration_input(str(empty_v_sql), profile_doc=prof_empty_v)
    assert len(items_ev) == 1 and items_ev[0].version == 1

    # _evaluate_core allow_static_pass=False with expected only and observed None -> PARTIAL (4575-4576).
    mig_obj = dg.MigrationFile(version=1, name="m1", path=Path("m1.sql"), source_path="m1.sql",
                               content="BEGIN;\nCREATE TABLE core_t (id int);\nCOMMIT;", revision_id="0001")
    r_no_static_pass = dg._evaluate_core(prof, [mig_obj], [], allow_static_pass=False, observed_at=NOW)
    assert r_no_static_pass["status"] == "PARTIAL" and r_no_static_pass["verdict"] == "INCOMPLETE"
