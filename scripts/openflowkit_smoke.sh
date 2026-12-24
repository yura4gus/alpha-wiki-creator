#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
out="${1:?pass a new directory outside the checkout}"
python3 - "$root" "$out" <<'PYOUT'
from pathlib import Path
import sys
if Path(sys.argv[2]).resolve().is_relative_to(Path(sys.argv[1])):
    raise SystemExit("fixture output must be outside the checkout")
PYOUT
mkdir "$out"
out="$(cd "$out" && pwd -P)"
source="$out/fixture"
git init --quiet "$source"

# Keep the fixture isolated and exercise OpenFlowKit with a real changed source.
cat > "$source/compose.yaml" <<'YAML'
services:
  alpha-fixture:
    image: alpine:3.22
YAML
printf '%s\n' '"""Source file for the offline repository map fixture."""' > "$source/main.py"
mkdir -p "$source/src"
printf '%s\n' 'export interface Renderer {' '  render(): void;' '}' > "$source/src/contracts.ts"
printf '%s\n' 'export class Widget implements Renderer {' '  render(): void {}' '}' > "$source/src/core.ts"
printf '%s\n' "import { Widget } from './core';" 'export class Service {' '  run(): void {}' '}' > "$source/src/service.ts"
printf '%s\n' "import { Service } from './service';" 'export function createService(): Service {' '  return new Service();' '}' > "$source/src/index.ts"
commit_fixture() {
  git -C "$source" add compose.yaml main.py src
  git -C "$source" -c core.hooksPath=/dev/null -c user.name='Alpha-Wiki CI' \
    -c user.email=ci@example.invalid commit --quiet -m "$1"
}
commit_fixture baseline
sha="$(git -C "$source" rev-parse HEAD)"
baseline_sha="$sha"
python3 "$root/scripts/openflowkit_pilot.py" "$source" --sha "$sha" --out "$out/baseline"
cat >> "$source/compose.yaml" <<'YAML'
  drift-fixture:
    image: alpine:3.22
    depends_on:
      - alpha-fixture
YAML
commit_fixture drift
sha="$(git -C "$source" rev-parse HEAD)"
status=0
python3 "$root/scripts/openflowkit_pilot.py" "$source" --sha "$sha" --out "$out/drift" \
  --baseline "$out/baseline/report.json" || status=$?
test "$status" -eq 1
python3 - "$out/drift/report.json" <<'PY'
import json
import sys
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text())
assert report["result"] == "DRIFT", report
matches = [row for row in report["drift"]["missing"] if row["name"] == "drift-fixture"]
assert len(matches) == 1 and matches[0]["evidence"][0]["file"] == "compose.yaml", report
PY

# Native SCIP qualification and discovery extension on the same pinned baseline.
scip_repo="$out/scip-repo/fixture"
mkdir -p "$out/scip-repo"
git clone --quiet "$source" "$scip_repo"
git -C "$scip_repo" checkout --quiet "$baseline_sha"
scip_dir="$out/scip-fixture"
mkdir -p "$scip_dir"
python3 - "$root" "$scip_dir" "$baseline_sha" <<'PY'
import json
import sys
from pathlib import Path

root, out, sha = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(root))
from tests.scip_fixture import CRITICAL_ANCHORS, write_fixture

paths = write_fixture(out, source_sha=sha)
(out / "anchors.json").write_text(json.dumps(CRITICAL_ANCHORS, indent=2) + "\n")
PY
python3 "$root/scripts/scip_lookup.py" lookup --scip "$scip_dir/tiny.scip" \
  --symbol 'Widget#render()' > "$scip_dir/lookup.json"
python3 "$root/scripts/scip_lookup.py" verify --scip "$scip_dir/tiny.scip" \
  --dataset "$scip_dir/anchors.json" > "$scip_dir/qualification.json"
python3 "$root/scripts/openflowkit_pilot.py" "$scip_repo" --sha "$baseline_sha" \
  --out "$out/scip" --scip "$scip_dir/tiny.scip" --scip-max-references 50 \
  --scip-critical-anchors "$scip_dir/anchors.json"
python3 - "$out" "$baseline_sha" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

out, sha = Path(sys.argv[1]), sys.argv[2]
baseline = json.loads((out / "baseline" / "report.json").read_text())
report = json.loads((out / "scip" / "report.json").read_text())
assert report["result"] == "PASS", report
assert set(report) == set(baseline) | {"scip"}, report
assert report["model_sha256"] == baseline["model_sha256"]
assert (out / "scip" / "discovery.ofk").read_bytes() == (
    out / "baseline" / "discovery.ofk").read_bytes()
assert (out / "scip" / "canvas-site" / "index.html").is_file()
scip = report["scip"]
assert scip["decision"] == "NATIVE_SCIP_QUALIFIED", scip
assert scip["source_sha"] == sha and scip["provenance"] == "scip"
assert scip["metrics"]["recall"] >= 0.95 and scip["metrics"]["precision"] >= 0.90
assert scip["limitations"]["full_call_graph"] is False
references_file = out / "scip" / scip["references_file"]
assert scip["references_sha256"] == hashlib.sha256(
    references_file.read_bytes()).hexdigest()
assert scip["references"] and all(
    ref["provenance"] == "scip" and ref["source_sha"] == sha
    for ref in scip["references"])
lookup = json.loads((out / "scip-fixture" / "lookup.json").read_text())
assert lookup["found"] is True and lookup["source_sha"] == sha
qualification = json.loads((out / "scip-fixture" / "qualification.json").read_text())
assert qualification["decision"] == "NATIVE_SCIP_QUALIFIED"
PY
