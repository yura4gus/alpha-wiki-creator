# project_standard fixtures

- `existing_project/`: small pre-existing project tree used by adoption tests. Includes a
  user-authored `AGENTS.md`, `README.md`, `pyproject.toml`, `.gitlab-ci.yml`, `src/app.py`
  and a user-owned `contracts/README.md`; tests copy it into temporary Git repositories,
  add dirty/untracked files and verify incremental adoption never overwrites or deletes them.
- `expected_managed_files.json`: the managed artifact paths created by a fresh `init`
  (the manifest itself is `.alphadev/manifest.json`).

All fixtures are read-only inputs copied into temporary directories by the tests.
