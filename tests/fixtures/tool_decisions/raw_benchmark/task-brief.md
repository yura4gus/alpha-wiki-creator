# Frozen task brief — X2B-69

Task ID: `X2B-69` / `CI-04`
Project: `x2b-group/x2b-project`
Baseline: `46d46a847127ac7b65807cdd8cbedde67cf09688` (tree `a94497054c0333bf7c3ff1d87fc743ec3679ec2b`)
Mode: independent implementation in an assigned isolated worktree. Same brief for all arms.

## Issue requirements

Title: `CI-04 | security:source takes ~20 min in CI vs ~100 s locally: measure on an idle host`

The issue records the root cause found on 2026-11-21:

- On the unprivileged CI runner, `security:source` receipt steps were `negative-and-portable-controls` 1192.5 s and
  `configured-tracked-guard` 80.9 s (laptop: 59.8 s / 76.5 s). The 152 negative controls launch about a thousand
  short-lived `gitleaks` processes.
- The official pinned Linux `gitleaks` binary (`v8.30.1`, built with `-tags=gore2regex`, `CGO_ENABLED=0`) compiles its
  WebAssembly `go-re2` engine at every process start: `go-re2` init about 1031 ms; `gitleaks version` takes 0.95 s on the
  CI host vs 9 ms for the macOS build. It is not the filesystem, process spawn or slot contention.
- Measured fix (pre-change measurement, not yet applied): the same source tag `v8.30.1` built with `go install` in the
  toolchain container **without** `gore2regex` starts in 11 ms; the negative-control suite passes 152/152 in 274 s on the
  busy host vs 1192 s. No test was removed or changed.
- To do (owner review is required because this changes the binary of a security gate):
  1. add a new toolchain derivative profile in `scripts/ci/publish-toolchain.py` that builds `gitleaks` from the pinned
     tag without `gore2regex`;
  2. add a version/build check in `scripts/ci/check-builder.py`;
  3. the owner provisions the new `X2B_CI_TOOLCHAIN_IMAGE` digest after review of the published derivative.
- Details and repo context: `docs/release/CI_CD_PIPELINE.md` (Capacity), `infra/ci/README.md`,
  `infra/ci/toolchain.lock.json`, `scripts/ci/publish-toolchain.py`, `scripts/ci/check-builder.py`, and the existing
  additive derivatives under `infra/ci/Dockerfile.qualification-*`.

## Deliverable and acceptance criteria

Implement the reviewable source/test/documentation change locally. Do not publish the image or change CI variables.

1. **Gitleaks derivative profile in `scripts/ci/publish-toolchain.py`**
   - Add an additive profile named `gitleaks-derivative` (accepted by `build_args` and the CLI `--profile` choices).
   - Pin all inputs in `infra/ci/toolchain.lock.json` using the existing derivative lock convention: schema
     `x2b.ci-gitleaks-derivative.v1`, immutable digest-pinned `base_image` and `go_image`, module
     `github.com/zricethezav/gitleaks/v8`, version `v8.30.1`, binary version `8.30.1`, forbidden build tag
     `gore2regex`, and a valid Go module checksum `module_sum` (`h1:...`). Use a digest-pinned existing toolchain base
     image and the pinned Go build image; never use a mutable tag. The pinned `gitleaks` v8.30.1 module is present in the
     read-only local Go module cache (`go env GOMODCACHE`) if you need its checksum; no network fetch is allowed.
   - Fail closed on mutable/foreign/drifted pins or mutable dind image, following the existing derivative patterns.
   - Add a new additive Dockerfile under `infra/ci/` (follow the existing `Dockerfile.qualification-*` convention) that:
     builds gitleaks from the pinned module/version with `go install`, `GOTOOLCHAIN=local`, `CGO_ENABLED=0` and without
     `gore2regex`; verifies the reported gitleaks version `8.30.1` and verifies via Go build metadata (`go version -m`)
     that the pinned module/version is present and `gore2regex` is absent; starts from the pinned toolchain base and
     copies only the verified gitleaks binary into `/usr/local/bin/gitleaks`; preserves the inherited Node 22, PG17,
     Go-race, jq, browser and Docker tooling; does not reinstall product/runtime components; runs as non-root `USER node`.
   - Wire the profile end-to-end in `publish()`: use the new Dockerfile, pass pinned build args, record gitleaks source
     provenance in `toolchain.json`, run the inherited published-image smokes (jq JSON, Go race, both browser engines)
     plus a gitleaks derivative smoke proving `8.30.1`, pinned module metadata and absence of `gore2regex`; only write
     `toolchain.env` after all required smoke markers pass. A failed/missing smoke must fail closed.
2. **Builder capability check in `scripts/ci/check-builder.py`**
   - Add a mandatory probe that inspects the gitleaks Go build metadata (`go version -m`) and rejects a binary carrying
     `gore2regex` or missing/wrong/foreign pinned module metadata (`github.com/zricethezav/gitleaks/v8`, `v8.30.1`).
   - Preserve the existing gitleaks version probe and every existing builder capability/error contract; report the
     derivative result in the check result.
3. **Tests**
   - Add offline unit tests covering: required/immutable derivative pins and rejection of drift/mutable/foreign values;
     publish smoke markers and no usable dotenv after failure; builder acceptance and rejection of `gore2regex`, wrong
     version and foreign module. No Docker, registry, CI or network is required.
   - Do not remove, skip, weaken or modify the security negative-control tests or fixtures. Existing CI tests must keep
     passing; a minimal mock-fixture adaptation in an existing CI builder test is acceptable only if required by the new
     mandatory `check-builder` probe.
4. **Documentation**
   - Update `docs/release/CI_CD_PIPELINE.md` (Capacity) and, if useful, `infra/ci/README.md` to record the additive
     derivative, the fail-closed old-image behavior until the owner publishes/provisions the successor
     `X2B_CI_TOOLCHAIN_IMAGE` digest, and the owner review requirement.
   - Do not claim that CI duration, Fast MR/Full QA P95, or the 274 s figure is a post-change measured result; a real
     pipeline sample on the provisioned successor is required. No test is removed or changed.
5. **Explicitly out of scope / owner-only actions**
   - Do not build/push any image, run Docker/registry/CI jobs, edit GitLab CI variables or MRs, write ITSPlan, or touch
     Stage/production, providers, secrets, business/financial code, runtime images/compose, or Firebase/DB data.
   - Leave `X2B_CI_TOOLCHAIN_IMAGE` provisioning, receipt review, and any real CI duration measurement as explicit
     owner follow-up.

## Assigned environment and allowed local verification

- Use only your assigned worktree at detached baseline `46d46a847127ac7b65807cdd8cbedde67cf09688`. Do not switch
  branches, fetch/pull/push, rebase, or modify any other checkout.
- Pre-provisioned read-only dependency: `node_modules/yaml` (symlink to pinned `yaml@2.9.1` matching baseline
  `package-lock.json`) is available in your worktree. The host Go module cache is read-only (`go env GOMODCACHE`).
  Do not modify dependency caches or install packages from the network.
- Allowed offline verification examples (run from your assigned worktree root; keep the worktree clean of generated
  artifacts):
  - `PYTHONDONTWRITEBYTECODE=1 python3.12 -m unittest discover -s scripts/ci -p '*bootstrap_test.py'`
  - `PYTHONDONTWRITEBYTECODE=1 python3.12 scripts/ci/source-security.test.py`
  - `PYTHONDONTWRITEBYTECODE=1 node --test scripts/ci/ci-rules.test.mjs`
  - `PYTHONDONTWRITEBYTECODE=1 python3.12 scripts/source-pure-release.test.py` (when the builder fixture is touched)
  - `python3.12 scripts/ci/publish-toolchain.py --help`
  - `git diff --check` and your new offline unit tests.
- Do not run Docker/registry commands, network commands, live provider/Stage/GitLab/ITSPlan commands, or model calls
  beyond your own session.

## Constraints (mandatory)

- Work only in the assigned worktree; do not read or write other arms' worktrees, `BENCH-00/`, oracle files, run
  evidence, or any other checkout outside your assigned context.
- No network or remote fetch: no `git fetch`/`pull`/`push`, `glab`, `curl`, `npm install`, `npx`, `docker pull/build`,
  provider calls, or remote branch inspection.
- Do not read any existing merge request or solution material, including MR `!449`, its diff/description/comments,
  remote branch or commits, or external answers. Implement independently from this brief and the baseline repository.
- Do not modify GitLab, ITSPlan, Stage/production, Railway, Temporal, Vault, providers, secrets, CI variables, registry
  images, product/runtime code or financial/business behavior. No live MRs/tasks/deployments from this session.
- Never print or write secrets, tokens, credentials, raw session exports or private operator data.
- Keep changes within `scripts/ci/`, `infra/ci/`, `docs/release/CI_CD_PIPELINE.md` (plus a minimal fixture-only update
  to an existing CI builder test if strictly required). Do not edit unrelated docs/tests or runtime/product code.
- When done, commit your changes locally in the assigned worktree (detached HEAD is acceptable; do not push) and leave a
  clean worktree. Report the candidate commit SHA, changed files, exact test commands/results, acceptance status and any
  remaining owner actions. Zero live external effects.
