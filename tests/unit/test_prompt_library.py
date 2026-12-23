"""Tests for the versioned lifecycle prompt index and read-only resolver."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tools import prompt_library as pl

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "references/prompts/registry.json"
PROMPT_DIR = ROOT / "references/prompts"
WRAPPER_DIR = PROMPT_DIR / "stages"
WRAPPER_STAGES = {"plan", "implement", "test", "recover"}
SECRET_RE = re.compile(
    r"(?i)(?:"
    r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}"
    r"|ghp_[A-Za-z0-9]{8,}"
    r"|xox[baprs]-[A-Za-z0-9-]+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?:api[_-]?key|access[_-]?token|token|secret|password)\s*[:=]\s*\S+"
    r")"
)
ABSOLUTE_PATH_RE = re.compile(r"(?<![\w.-])(?:/Users/|/private/var/|/home/|/root/|[A-Za-z]:\\)")


def _registry() -> dict:
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def _entry(registry: dict, stage: str) -> dict:
    return next(entry for entry in registry["entries"] if entry["stage"] == stage)


def _all_sources(registry: dict) -> list[dict]:
    sources: list[dict] = []
    for entry in registry["entries"]:
        sources.append(entry["primary"])
        sources.extend(entry["supports"])
    return sources


def _strings(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _copy_fixture(destination: Path) -> Path:
    registry = _registry()
    for source in _all_sources(registry):
        target = destination / source["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / source["path"]).read_bytes())
    registry_target = destination / pl.REGISTRY_RELATIVE_PATH
    registry_target.parent.mkdir(parents=True, exist_ok=True)
    registry_target.write_bytes(REGISTRY_PATH.read_bytes())
    return destination


def test_registry_schema_and_all_eight_stages_present():
    registry = pl.load_registry(ROOT)

    assert registry["schema"] == pl.SCHEMA == "alphadev.prompt-registry/1"
    assert registry["version"] == 1
    assert registry["stages"] == list(pl.STAGES)
    assert registry["assembly_slots"] == list(pl.ASSEMBLY_SLOTS)
    assert [entry["stage"] for entry in registry["entries"]] == list(pl.STAGES)
    assert len(registry["entries"]) == 8
    assert set(pl.STAGES) >= {
        "startup", "plan", "implement", "review", "test", "release", "handoff", "recover"
    }

    for entry in registry["entries"]:
        assert entry["version"] >= 1
        assert entry["description"]
        assert entry["owner"]
        assert entry["side_effects"] == "none"
        assert set(entry["project_slots"]) == set(pl.NON_BASE_SLOTS)
        assert entry["inputs"] and entry["outputs"]
        for slot_pointers in entry["project_slots"].values():
            assert slot_pointers
        for source in [entry["primary"], *entry["supports"]]:
            assert set(source) >= {"path", "sha256", "source_type", "description"}
            assert re.fullmatch(r"[0-9a-f]{64}", source["sha256"])
            assert source["source_type"] in pl.SOURCE_TYPES
            assert not Path(source["path"]).is_absolute()
            assert ".." not in Path(source["path"]).parts
        assert entry["supports"]

    assert pl.validate_registry(_registry()) == _registry()


def test_all_registry_sources_verify_and_hashes_match():
    result = pl.verify_registry(ROOT)

    assert result["schema"] == "alphadev.prompt-verification/1"
    assert result["ok"] is True and result["status"] == "OK"
    assert result["issues"] == []
    assert [stage["stage"] for stage in result["stages"]] == list(pl.STAGES)
    assert result["registry"]["schema"] == pl.SCHEMA
    assert result["registry"]["version"] == 1
    assert result["registry"]["path"] == pl.REGISTRY_RELATIVE_PATH
    assert result["registry"]["sha256"] == hashlib.sha256(REGISTRY_PATH.read_bytes()).hexdigest()

    for stage_result in result["stages"]:
        assert stage_result["ok"] is True
        assert stage_result["status"] == "OK"
        checks = [stage_result["primary"], *stage_result["supports"]]
        for check in checks:
            assert check["status"] == "OK"
            assert check["actual_sha256"] == check["expected_sha256"]
            assert check["actual_sha256"] == pl.sha256_file(ROOT / check["path"]) or "selector" in check

    only_review = pl.verify_registry(ROOT, stage="review")
    assert only_review["ok"] is True
    assert [stage["stage"] for stage in only_review["stages"]] == ["review"]


def test_prompt_library_uses_only_stdlib_and_never_reads_environment():
    source = (ROOT / "tools/prompt_library.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= (sys.stdlib_module_names | {"__future__"})
    assert "os" not in imported
    assert not imported & {"subprocess", "socket", "urllib", "http", "requests", "httpx"}
    assert "os.environ" not in source and "getenv" not in source


def test_selector_sources_hash_exact_python_constant():
    registry = pl.load_registry(ROOT)
    review = _entry(registry, "review")["primary"]
    assert review["path"] == "factory/src/agent_factory/reviewer.py"
    assert review["selector"] == "PROMPT"
    assert review["source_type"] == "code_prompt"

    source_text = (ROOT / review["path"]).read_text(encoding="utf-8")
    extracted = pl.extract_python_string_constant(source_text, review["selector"])
    assert pl.sha256_text(extracted) == review["sha256"]
    check = pl.verify_source(ROOT, review)
    assert check["ok"] is True and check["status"] == "OK"
    assert check["selector"] == "PROMPT"
    assert check["actual_sha256"] == pl.sha256_text(extracted)


def test_reviewer_prompt_parity_and_review_semantics_unchanged():
    factory_src = str(ROOT / "factory" / "src")
    sys.path.insert(0, factory_src)
    try:
        from agent_factory import reviewer
    finally:
        sys.path.remove(factory_src)

    registry = pl.load_registry(ROOT)
    review_primary = _entry(registry, "review")["primary"]
    digest = hashlib.sha256(reviewer.PROMPT.encode("utf-8")).hexdigest()

    assert digest == review_primary["sha256"]
    assert pl.extract_python_string_constant(
        (ROOT / review_primary["path"]).read_text(encoding="utf-8"),
        review_primary["selector"],
    ) == reviewer.PROMPT
    assert '{"verdict": "APPROVE" | "CHANGES", "findings": "<text>"}' in reviewer.PROMPT
    assert "You are an independent code reviewer." in reviewer.PROMPT
    # Fail-closed review semantics remain intact.
    empty = reviewer.stub_review(["app"], "", True, "a" * 40)
    assert empty["verdict"] == "CHANGES" and empty["findings"] == "empty diff"
    failed = reviewer.stub_review(["app"], "diff", False, "a" * 40)
    assert failed["verdict"] == "CHANGES" and failed["findings"] == "tests did not pass"
    assert reviewer.stub_review(["app"], "diff", True, "a" * 40)["verdict"] == "APPROVE"
    assert "You are an independent code reviewer" not in REGISTRY_PATH.read_text(encoding="utf-8")


def test_thin_wrappers_only_where_no_canonical_prompt_exists():
    registry = pl.load_registry(ROOT)
    wrapped = [
        entry["stage"]
        for entry in registry["entries"]
        if entry["primary"]["source_type"] == "stage_wrapper"
    ]
    assert set(wrapped) == WRAPPER_STAGES
    assert {path.stem for path in WRAPPER_DIR.glob("*.md")} == WRAPPER_STAGES

    gaps = {gap["stage"]: gap for gap in registry["gaps"] if gap["kind"] == "no_canonical_prompt"}
    assert set(gaps) == WRAPPER_STAGES
    for stage, gap in gaps.items():
        assert gap["status"] == "MITIGATED"
        assert gap["mitigation"] == f"references/prompts/stages/{stage}.md"
        assert (ROOT / gap["mitigation"]).is_file()
        assert "canonical lifecycle prompt" in gap["note"]

    for entry in registry["entries"]:
        primary = entry["primary"]
        stage = entry["stage"]
        if stage in WRAPPER_STAGES:
            wrapper = ROOT / primary["path"]
            text = wrapper.read_text(encoding="utf-8")
            assert text.startswith("# Lifecycle Prompt")
            assert len(text) <= 2600, f"{wrapper} is too long for a thin wrapper"
            assert len(text.splitlines()) <= 60
            for heading in (
                "## Purpose",
                "## Inputs (project slots)",
                "## Contract",
                "## Forbidden actions",
                "## Output",
                "## References",
            ):
                assert heading in text, f"{wrapper} missing {heading}"
            assert "Alpha-Wiki context" in text and "Acceptance criteria" in text
            for support in entry["supports"]:
                assert support["path"] in text
            assert "# wiki:" not in text
            assert "## Name Contract" not in text
            assert "You are an independent code reviewer" not in text
        else:
            assert primary["source_type"] != "stage_wrapper"
            assert not (WRAPPER_DIR / f"{stage}.md").exists()
            assert (ROOT / primary["path"]).is_file()


def test_registry_strings_are_short_and_do_not_duplicate_prompt_bodies():
    registry_text = REGISTRY_PATH.read_text(encoding="utf-8")
    registry = _registry()

    assert len(registry_text) <= 30000
    for text in _strings(registry):
        assert len(text) <= pl.MAX_TEXT, f"registry string too long: {text[:80]!r}"
        assert "\n" not in text and "\r" not in text

    assert "You are an independent code reviewer" not in registry_text
    assert "## Mission" not in registry_text
    assert "# wiki:" not in registry_text

    entries = registry["entries"]
    primary_hashes = [entry["primary"]["sha256"] for entry in entries]
    primary_paths = [entry["primary"]["path"] for entry in entries]
    assert len(set(primary_hashes)) == len(entries)
    assert len(set(primary_paths)) == len(entries)

    # Shared support files must use one consistent hash; no body is copied twice.
    seen: dict[tuple[str, str | None], str] = {}
    for source in _all_sources(registry):
        key = (source["path"], source.get("selector"))
        assert seen.setdefault(key, source["sha256"]) == source["sha256"]

    for wrapper in sorted(WRAPPER_DIR.glob("*.md")):
        text = wrapper.read_text(encoding="utf-8")
        assert "## Name Contract" not in text
        assert "You are an independent code reviewer" not in text
        assert len(text) <= 2600


def test_no_secrets_or_absolute_paths_in_metadata_and_output(monkeypatch, capsys):
    scan_files = [REGISTRY_PATH, PROMPT_DIR / "README.md", *sorted(WRAPPER_DIR.glob("*.md"))]
    for path in scan_files:
        text = path.read_text(encoding="utf-8")
        assert not SECRET_RE.search(text), f"secret-shaped text in {path}"
        assert not ABSOLUTE_PATH_RE.search(text), f"absolute path in {path}"

    secret_values = {
        "OPENAI_API_KEY": "sk-test-secret-value-1234567890",
        "TEMPORAL_API_KEY": "temporal-secret-value-xyz",
        "FACTORY_API_TOKEN": "factory-token-secret-abc",
    }
    for name, value in secret_values.items():
        monkeypatch.setenv(name, value)

    bundle = pl.resolve_stage("implement", root=ROOT)
    serialized = json.dumps(bundle, indent=2)
    for value in secret_values.values():
        assert value not in serialized

    assert pl.main(["resolve", "--stage", "plan", "--root", str(ROOT)]) == 0
    captured = capsys.readouterr()
    assert not SECRET_RE.search(captured.out)
    assert not ABSOLUTE_PATH_RE.search(captured.out)
    for value in secret_values.values():
        assert value not in captured.out
        assert value not in captured.err
    assert pl.verify_registry(ROOT)["ok"] is True


@pytest.mark.parametrize(
    "bad_pointer",
    [
        "api_key=supersecret123",
        "task token: abcdef123456",
        "sk-1234567890abcdef",
        "-----BEGIN PRIVATE KEY-----",
        "/absolute/example/private",
        "../escape/pointer",
        "line1\nline2",
        "x" * (pl.MAX_POINTER + 1),
    ],
)
def test_sanitize_pointer_rejects_secrets_absolute_paths_and_control_chars(bad_pointer):
    with pytest.raises(pl.PromptLibraryError):
        pl.sanitize_pointer(bad_pointer, "test pointer")


def test_stale_source_detection_and_resolve_rejection(tmp_path, capsys):
    root = _copy_fixture(tmp_path / "fixture")
    assert pl.verify_registry(root)["ok"] is True

    agents = root / "AGENTS.md"
    agents.write_text(agents.read_text(encoding="utf-8") + "\nstale mutation\n", encoding="utf-8")
    wrapper = root / "references/prompts/stages/implement.md"
    wrapper.write_text(wrapper.read_text(encoding="utf-8") + "\nchanged prompt\n", encoding="utf-8")

    result = pl.verify_registry(root)
    assert result["ok"] is False and result["status"] == "FAIL"
    assert any("CHANGED" in issue for issue in result["issues"])

    startup = pl.verify_stage("startup", root=root)
    assert startup["ok"] is False
    changed_support = next(
        check for check in startup["supports"] if check["path"] == "AGENTS.md"
    )
    assert changed_support["status"] == "CHANGED"
    assert changed_support["expected_sha256"] != changed_support["actual_sha256"]
    assert any("AGENTS.md" in issue and "CHANGED" in issue for issue in startup["issues"])

    implement = pl.verify_stage("implement", root=root)
    assert implement["ok"] is False
    assert implement["primary"]["status"] == "CHANGED"
    assert any("implement.md" in issue for issue in implement["issues"])

    with pytest.raises(pl.PromptVerificationError, match="CHANGED"):
        pl.resolve_stage("startup", root=root)
    with pytest.raises(pl.PromptVerificationError, match="CHANGED"):
        pl.resolve_stage("implement", root=root)
    # Unrelated stages still resolve while global verification reports failure.
    assert pl.resolve_stage("review", root=root)["stage"] == "review"

    assert pl.main(["verify", "--root", str(root)]) == 1
    verify_output = json.loads(capsys.readouterr().out)
    assert verify_output["ok"] is False and verify_output["issues"]
    assert pl.main(["resolve", "--stage", "startup", "--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "failed verification" in captured.err


def test_selector_change_is_detected_and_missing_selector_is_reported(tmp_path):
    changed_root = _copy_fixture(tmp_path / "changed")
    reviewer_path = changed_root / "factory/src/agent_factory/reviewer.py"
    text = reviewer_path.read_text(encoding="utf-8")
    reviewer_path.write_text(
        text.replace("independent code reviewer", "independent code reviewer v2", 1),
        encoding="utf-8",
    )
    changed = pl.verify_stage("review", root=changed_root)
    assert changed["ok"] is False
    assert changed["primary"]["status"] == "CHANGED"
    with pytest.raises(pl.PromptVerificationError, match="CHANGED"):
        pl.resolve_stage("review", root=changed_root)

    missing_root = _copy_fixture(tmp_path / "missing-selector")
    missing_reviewer = missing_root / "factory/src/agent_factory/reviewer.py"
    text = missing_reviewer.read_text(encoding="utf-8")
    missing_reviewer.write_text(text.replace("PROMPT = ", "OTHER_PROMPT = ", 1), encoding="utf-8")
    missing = pl.verify_stage("review", root=missing_root)
    assert missing["ok"] is False
    assert missing["primary"]["status"] == "MISSING_SELECTOR"
    assert any("PROMPT" in issue for issue in missing["issues"])
    with pytest.raises(pl.PromptVerificationError, match="MISSING_SELECTOR"):
        pl.resolve_stage("review", root=missing_root)


def test_missing_source_handling_is_explicit_not_a_crash(tmp_path, capsys):
    root = _copy_fixture(tmp_path / "fixture")
    (root / "factory/TELEMETRY.md").unlink()

    result = pl.verify_registry(root)
    assert result["ok"] is False
    implement = pl.verify_stage("implement", root=root)
    missing = next(
        check for check in implement["supports"] if check["path"] == "factory/TELEMETRY.md"
    )
    assert missing["status"] == "MISSING"
    assert missing["actual_sha256"] is None
    assert missing["ok"] is False
    assert "does not exist" in missing["detail"]

    fetched = pl.get_stage("implement", root=root)
    assert fetched["stage"] == "implement"
    assert fetched["verification"]["ok"] is False
    assert any("MISSING" in issue for issue in fetched["verification"]["issues"])
    with pytest.raises(pl.PromptVerificationError, match="MISSING"):
        pl.resolve_stage("implement", root=root)

    assert pl.main(["get", "--stage", "implement", "--root", str(root)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verification"]["ok"] is False

    assert pl.main(["verify", "--root", str(tmp_path / "does-not-exist")]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot read registry" in captured.err
    with pytest.raises(pl.PromptRegistryError):
        pl.load_registry(tmp_path / "does-not-exist")


def test_get_list_and_resolve_render_six_slot_pointer_metadata():
    stages = pl.list_stages(ROOT)
    assert [stage["stage"] for stage in stages] == list(pl.STAGES)
    assert [stage["stage"] for stage in stages if stage["has_wrapper"]] == [
        "plan", "implement", "test", "recover"
    ]
    for stage in stages:
        assert stage["version"] >= 1
        assert re.fullmatch(r"[0-9a-f]{64}", stage["primary"]["sha256"])
        assert stage["gap_ids"]

    fetched = pl.get_stage("review", root=ROOT)
    assert fetched["schema"] == "alphadev.prompt-stage/1"
    assert fetched["entry"]["stage"] == "review"
    assert fetched["verification"]["ok"] is True
    assert "You are an independent code reviewer" not in json.dumps(fetched)

    bundle = pl.resolve_stage("implement", root=ROOT)
    assert bundle == pl.resolve_stage("implement", root=ROOT)
    assert bundle == pl.render_bundle("implement", root=ROOT)
    assert bundle["schema"] == "alphadev.prompt-bundle/1"
    assert bundle["stage"] == "implement" and bundle["stage_version"] == 1
    assert bundle["policy"]["read_only"] is True
    assert bundle["policy"]["model_calls"] == "none"
    assert bundle["policy"]["contains_prompt_bodies"] is False
    assert [slot["slot"] for slot in bundle["slots"]] == list(pl.ASSEMBLY_SLOTS)
    assert bundle["slots"][0]["status"] == "RESOLVED"
    assert all(slot["status"] == "POINTER" for slot in bundle["slots"][1:])
    assert bundle["base_prompt"]["primary"]["path"] == "references/prompts/stages/implement.md"
    assert bundle["base_prompt"]["primary"]["sha256"] == _entry(
        _registry(), "implement"
    )["primary"]["sha256"]
    assert any(gap["id"] == "GAP-02" for gap in bundle["gaps"])
    assert any(gap["stage"] == "all" for gap in bundle["gaps"])

    serialized = json.dumps(bundle)
    wrapper_text = (WRAPPER_DIR / "implement.md").read_text(encoding="utf-8")
    assert "Thin stage wrapper for the `implement` prompt bundle." not in serialized
    assert wrapper_text not in serialized
    agents_text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "Alpha-Wiki plugin repository and release-hardening workspace." not in serialized
    assert agents_text[:120] not in serialized
    assert "You are an independent code reviewer" not in serialized

    extended = pl.resolve_stage(
        "plan",
        root=ROOT,
        pointers={
            "Task Specification": ["X-Plan issue binding X2B-69"],
            "Acceptance criteria": "frozen acceptance criteria",
        },
    )
    slots = {slot["slot"]: slot for slot in extended["slots"]}
    assert "X-Plan issue binding X2B-69" in slots["Task Specification"]["pointers"]
    assert "frozen acceptance criteria" in slots["Acceptance criteria"]["pointers"]
    assert len(slots) == 6

    with pytest.raises(pl.PromptLibraryError, match="unknown project slot"):
        pl.resolve_stage("plan", root=ROOT, pointers={"Base prompt": ["x"]})
    with pytest.raises(pl.PromptLibraryError, match="credential or secret"):
        pl.resolve_stage(
            "plan",
            root=ROOT,
            pointers={"Acceptance criteria": ["api_key=do-not-embed"]},
        )


def test_cli_list_get_verify_resolve_and_subprocess_entrypoint(capsys):
    assert pl.main(["list", "--root", str(ROOT)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert [line.split("\t")[0] for line in lines] == list(pl.STAGES)
    assert any("factory/src/agent_factory/reviewer.py::PROMPT" in line for line in lines)

    assert pl.main(["list", "--json", "--root", str(ROOT)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["schema"] == "alphadev.prompt-list/1"
    assert [stage["stage"] for stage in listed["stages"]] == list(pl.STAGES)

    assert pl.main(["get", "--stage", "review", "--root", str(ROOT)]) == 0
    fetched = json.loads(capsys.readouterr().out)
    assert fetched["entry"]["stage"] == "review"
    assert fetched["verification"]["ok"] is True
    assert "You are an independent code reviewer" not in json.dumps(fetched)

    assert pl.main(["verify", "--stage", "review", "--root", str(ROOT)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["ok"] is True
    assert [stage["stage"] for stage in verified["stages"]] == ["review"]

    assert (
        pl.main(
            [
                "resolve",
                "--stage",
                "recover",
                "--root",
                str(ROOT),
                "--repo-state",
                "receipt entries and checkpoint SHAs",
                "--acceptance-criteria",
                "remaining gates",
            ]
        )
        == 0
    )
    bundle = json.loads(capsys.readouterr().out)
    assert bundle["stage"] == "recover"
    assert [slot["slot"] for slot in bundle["slots"]] == list(pl.ASSEMBLY_SLOTS)
    slots = {slot["slot"]: slot for slot in bundle["slots"]}
    assert "remaining gates" in slots["Acceptance criteria"]["pointers"]

    process = subprocess.run(
        [sys.executable, "-m", "tools.prompt_library", "list", "--root", str(ROOT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode == 0, process.stderr
    assert process.stdout.strip().splitlines()[0].startswith("startup\tv1\t")


def test_invalid_registry_schema_is_rejected():
    base = _registry()

    def mutate_entry(registry: dict, stage: str):
        return next(entry for entry in registry["entries"] if entry["stage"] == stage)

    mutations = []

    def add(name, fn):
        mutations.append((name, fn))

    add("wrong schema", lambda reg: reg.__setitem__("schema", "alphadev.prompt-registry/2"))
    add("zero version", lambda reg: reg.__setitem__("version", 0))
    add("bad updated", lambda reg: reg.__setitem__("updated", "23-12-2026"))
    add("missing stage", lambda reg: reg["stages"].remove("recover"))
    add("wrong order", lambda reg: reg.__setitem__("entries", list(reversed(reg["entries"]))))
    add("missing entries", lambda reg: reg["entries"].pop())
    add("unknown key", lambda reg: reg.__setitem__("extra", True))
    add("long description", lambda reg: reg.__setitem__("description", "x" * 300))
    add(
        "bad sha",
        lambda reg: mutate_entry(reg, "startup")["primary"].__setitem__("sha256", "ABC"),
    )
    add(
        "absolute path",
        lambda reg: mutate_entry(reg, "startup")["primary"].__setitem__(
            "path", "/absolute/STARTUP.md"
        ),
    )
    add(
        "parent path",
        lambda reg: mutate_entry(reg, "startup")["primary"].__setitem__("path", "../AGENTS.md"),
    )
    add(
        "selector on markdown",
        lambda reg: mutate_entry(reg, "startup")["primary"].__setitem__("selector", "PROMPT"),
    )
    add(
        "duplicate primary hash",
        lambda reg: mutate_entry(reg, "implement")["primary"].__setitem__(
            "sha256", mutate_entry(reg, "plan")["primary"]["sha256"]
        ),
    )
    add(
        "conflicting shared support",
        lambda reg: mutate_entry(reg, "implement")["supports"][1].__setitem__("sha256", "0" * 64),
    )
    add(
        "missing project slot",
        lambda reg: mutate_entry(reg, "startup")["project_slots"].pop("Acceptance criteria"),
    )
    add(
        "secret pointer",
        lambda reg: mutate_entry(reg, "startup")["project_slots"]["Project Standard"].__setitem__(
            0, "api_key=supersecret"
        ),
    )
    add(
        "absolute pointer",
        lambda reg: mutate_entry(reg, "startup")["project_slots"]["Project Standard"].__setitem__(
            0, "/absolute/secret"
        ),
    )
    add(
        "bad gap stage",
        lambda reg: reg["gaps"][0].__setitem__("stage", "unknown"),
    )
    add(
        "partial gap",
        lambda reg: reg["gaps"][0].pop("mitigation"),
    )
    add(
        "bad wrapper path",
        lambda reg: mutate_entry(reg, "plan")["primary"].__setitem__(
            "path", "references/prompts/stages/other.md"
        ),
    )
    add(
        "wrong side effects",
        lambda reg: mutate_entry(reg, "startup").__setitem__("side_effects", "write"),
    )

    for name, mutation in mutations:
        candidate = copy.deepcopy(base)
        mutation(candidate)
        with pytest.raises(pl.PromptRegistryError):
            pl.validate_registry(candidate)
