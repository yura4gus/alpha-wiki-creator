# CI Governance Fixtures (AD-03-CI V4)

**TEST FIXTURE DATA ONLY.** Nothing here represents a real project, real review,
real deployment authorization or production qualification.

- `repo/`: small synthetic Git repository content used by unit tests to run the
  existing validators (`architecture_governance`, `module_architecture`,
  `canon_registry`, `database_governance`, `coverage_governance`,
  `release_bom`, `governance_data`) against a deterministic local commit.
- `evidence/*.json`: documented `alphadev.ci-evidence/1` fixture shapes for
  gates that have no dedicated existing validator (targeted tests, critical
  invariants, contract tests, independent evidence, runtime identity and
  release route). Tests substitute the real fixture candidate SHA, baseline SHA
  and observed timestamp before evaluation.
- `config-example.json`: example `alphadev.ci-governance-config/1` gate config.
  Not used as production configuration.

Existing validator receipts in tests are produced at test time by running the
real local validator CLIs against the synthetic fixture repository; no real
project PASS receipt is fabricated or stored here.
