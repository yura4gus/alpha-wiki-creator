"""Run the optional Alpha-Wiki architecture pilot against a pinned Git tree."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

try:  # pragma: no cover - direct script and package import paths
    from scripts import scip_lookup
except ImportError:  # pragma: no cover
    import scip_lookup  # type: ignore[no-redef]

PACKAGE = "openflowkit@0.3.0"
DIAGRAMS = Path(__file__).resolve().parents[1] / "docs/alphawiki-openflowkit-v1/architecture"
SCIP_REFERENCES_SCHEMA = "alpha-wiki.openflowkit-scip-references/v1"


def run(*args: str, allow_drift: bool = False) -> subprocess.CompletedProcess:
    result = subprocess.run(args, text=True, capture_output=True, timeout=120)
    if result.returncode and not (allow_drift and result.returncode == 1):
        raise ValueError(result.stderr.strip() or result.stdout.strip() or f"{args[0]} failed")
    return result


def ofk(*args: str, allow_drift: bool = False) -> subprocess.CompletedProcess:
    return run("npx", "--yes", PACKAGE, *args, allow_drift=allow_drift)


def git(repo: Path, *args: str) -> str:
    return run("git", "-C", str(repo), *args).stdout.strip()


def check_checkout(repo: Path, sha: str) -> None:
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("use the root of a Git checkout")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or git(repo, "rev-parse", "HEAD") != sha:
        raise ValueError("HEAD must match the requested full Git SHA")
    if git(repo, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("use a clean checkout; untracked and modified files are present")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drift(snapshot: Path, model: Path) -> dict:
    result = ofk("drift", str(snapshot), "--model", str(model), "--json", allow_drift=True)
    report = json.loads(result.stdout)
    if type(report.get("drift")) is not bool or result.returncode != int(report["drift"]):
        raise ValueError("OpenFlowKit did not return a consistent drift report")
    return report


def render(model: Path, out: Path) -> None:
    ofk("validate", str(model), "--strict")
    ofk("render", str(model), "--strict", "-o", str(out / (model.stem + ".svg")))
    ofk("convert", str(model), "--strict", "-o", str(out / (model.stem + ".openflow.json")))


def _unique_anchor_key(anchor: dict) -> tuple:
    return (anchor.get("path"), anchor.get("line"), tuple(anchor.get("range", ())),
            anchor.get("symbol"), tuple(anchor.get("roles", ())))


def build_scip_extension(index: scip_lookup.ScipIndex, *, source_sha: str,
                         artifact_path: Path, binding_basis: str,
                         out: Path,
                         symbols: list[str] | None = None,
                         max_references: int = 200,
                         dataset: dict | None = None) -> dict:
    """Return the additive ``report.json['scip']`` block and write references.

    The discovery model (``discovery.ofk``) and existing report keys are not
    modified. References bind every anchor to the exact source SHA and artifact
    digest; no second architecture map is created.
    """
    if max_references < 0:
        raise ValueError("--scip-max-references cannot be negative")
    dataset_copy = json.loads(json.dumps(dataset)) if isinstance(dataset, dict) else dataset
    qualification = scip_lookup.qualify(
        index, source_sha, artifact_path=str(artifact_path),
        binding_basis=binding_basis, dataset=dataset_copy)
    selected_symbols = [str(value) for value in (symbols or [])]
    anchors: list[dict] = []
    unmatched: list[str] = []
    if selected_symbols:
        for query in selected_symbols:
            result = index.lookup_symbol(query, source_sha)
            if not result.get("found"):
                unmatched.append(query)
                continue
            for block in result["symbols"]:
                for key in ("definitions", "references", "imports"):
                    anchors.extend(block.get(key, []))
                for implementation in block.get("implementations", []):
                    anchors.extend(implementation.get("definitions", []))
    else:
        for document in index.documents:
            for occurrence in document.occurrences:
                if occurrence.symbol:
                    anchors.append(index.anchor(occurrence, source_sha))
    deduped = {}
    for anchor in anchors:
        deduped.setdefault(_unique_anchor_key(anchor), anchor)
    ordered = [deduped[key] for key in sorted(deduped, key=lambda key: (
        key[0] or "", key[1] or 0, str(key[2]), key[3] or "", str(key[4])))]
    total = len(ordered)
    truncated = max_references > 0 and total > max_references
    selected = ordered[:max_references] if max_references > 0 else ordered
    references_file = out / "scip-references.json"
    references_doc = {
        "schema": SCIP_REFERENCES_SCHEMA,
        "provenance": scip_lookup.PROVENANCE,
        "source_sha": source_sha,
        "binding_basis": binding_basis,
        "artifact": qualification["artifact"],
        "capabilities": qualification["capabilities"],
        "limitations": qualification["limitations"],
        "decision": qualification["decision"],
        "metrics": qualification["metrics"],
        "selection": {
            "symbols": selected_symbols,
            "unmatched_symbols": unmatched,
            "max_references": max_references,
            "total": total,
            "selected": len(selected),
            "truncated": truncated,
        },
        "references": selected,
    }
    references_file.write_text(json.dumps(references_doc, indent=2) + "\n")
    references_sha = sha256(references_file)
    report_scip = {
        **qualification,
        "references_file": references_file.name,
        "references_sha256": references_sha,
        "reference_count": len(selected),
        "total_references": total,
        "references_truncated": truncated,
        "unmatched_symbols": unmatched,
        "references": selected,
    }
    return report_scip


def main() -> int:
    if sys.version_info < (3, 12):
        print("UNKNOWN use Python 3.12 or later", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="clean checkout root")
    parser.add_argument("--sha", required=True, help="exact expected HEAD")
    parser.add_argument("--out", required=True, type=Path, help="new directory outside both checkouts")
    parser.add_argument("--baseline", type=Path, help="report.json from an earlier discovery of this repo")
    parser.add_argument("--scip", type=Path,
                        help="optional SCIP index; extends the discovery receipt with precise references")
    parser.add_argument("--scip-symbol", action="append", default=[],
                        help="select SCIP symbol references (repeatable; default all anchors bounded)")
    parser.add_argument("--scip-max-references", type=int, default=200,
                        help="maximum selected SCIP references in receipts (0 means unbounded)")
    parser.add_argument("--scip-critical-anchors", type=Path,
                        help="critical anchor dataset JSON for SCIP recall/precision metrics")
    args = parser.parse_args()

    report_path = None
    try:
        repo = args.repo.resolve()
        out = args.out.resolve()
        if any(out.is_relative_to(root) for root in (repo, DIAGRAMS.parents[2])):
            raise ValueError("output must be outside the source and harness checkouts")
        check_checkout(repo, args.sha)
        git_dir = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        if out.is_relative_to(git_dir):
            raise ValueError("output must be outside Git metadata")
        source = {"git_common_dir": str(git_dir), "sha": args.sha, "checkout": str(repo)}
        baseline_sha = None
        if args.baseline:
            baseline = json.loads(args.baseline.read_text())
            model = args.baseline.resolve().parent / "discovery.ofk"
            if (baseline.get("kind") != "repo-observed" or baseline.get("result") != "PASS"
                    or baseline["source"]["git_common_dir"] != source["git_common_dir"]
                    or baseline["model_sha256"] != sha256(model)):
                raise ValueError("baseline must be a passing, unchanged discovery from the same repository")
            baseline_sha = baseline["source"]["sha"]

        version = ofk("--version").stdout.strip()
        if version != "openflowkit 0.3.0":
            raise ValueError(f"unexpected CLI version: {version}")
        out.mkdir(parents=True, exist_ok=False)
        report_path = out / "report.json"
        with tempfile.TemporaryDirectory(prefix="openflowkit-") as temp:
            snapshot = Path(temp) / "source"
            snapshot.mkdir()
            archive = Path(temp) / "source.tar"
            git(repo, "archive", "--format=tar", f"--output={archive}", args.sha)
            with tarfile.open(archive) as tree:
                tree.extractall(snapshot, filter="data")

            if args.baseline is None:
                model = out / "discovery.ofk"
                discovery = ofk("discover", str(snapshot), "--name", repo.name,
                                "--out", str(model), "--no-svg").stdout
                (out / "discovery.txt").write_text(discovery)
                mapping = ofk("map", str(snapshot), "--depth", "detailed",
                              "--html", str(out / "repo-map.html")).stdout
                (out / "map.txt").write_text(mapping)
                render(model, out)
                for curated in sorted(DIAGRAMS.glob("*.ofk")):
                    render(curated, out)
                ofk("build", str(DIAGRAMS), "--out", str(out / "canvas-site"))

            report = drift(snapshot, model)
            check_checkout(repo, args.sha)
            scip_extension = None
            if args.scip is not None:
                scip_path = args.scip.resolve()
                index, source_sha, binding_basis = scip_lookup.load_scip(
                    scip_path, source_sha=args.sha)
                dataset = None
                if args.scip_critical_anchors is not None:
                    dataset = json.loads(args.scip_critical_anchors.read_text())
                scip_extension = build_scip_extension(
                    index, source_sha=source_sha, artifact_path=scip_path,
                    binding_basis=binding_basis, out=out,
                    symbols=args.scip_symbol,
                    max_references=args.scip_max_references,
                    dataset=dataset)
                snapshot_root = snapshot.resolve()
                for reference in scip_extension["references"]:
                    target = (snapshot / reference["path"]).resolve()
                    if (not target.is_relative_to(snapshot_root)
                            or not target.is_file()):
                        raise ValueError(
                            f"SCIP reference path is not in the pinned snapshot: {reference['path']}")
        receipt = {
            "result": "DRIFT" if report["drift"] else "PASS",
            "kind": "repo-drift" if args.baseline else "repo-observed",
            "source": source,
            "baseline_sha": baseline_sha,
            "model_sha256": sha256(model),
            "tool": version,
            "drift": report,
            "next_action": "review the reported topology differences" if report["drift"]
                           else "review source evidence and coverage before using the model",
        }
        if scip_extension is not None:
            receipt["scip"] = scip_extension
        report_path.write_text(json.dumps(receipt, indent=2) + "\n")
        print(f"{receipt['result']} {report_path}")
        return int(report["drift"])
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
        if report_path is not None:
            failure = {"result": "UNKNOWN", "source": source, "diagnostic": str(exc),
                       "next_action": "resolve the diagnostic and rerun with a new output directory"}
            try:
                report_path.write_text(json.dumps(failure, indent=2) + "\n")
            except OSError as write_error:
                print(f"could not save the failure receipt: {write_error}", file=sys.stderr)
        print(f"UNKNOWN {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
