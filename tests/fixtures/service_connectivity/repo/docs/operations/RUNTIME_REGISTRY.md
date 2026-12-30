# Runtime Registry

Fixture registry for service connectivity unit tests. Synthetic values only; no private IDs or credentials.

## Services and endpoints

| Component | Location / endpoint | Version / current contract | Read-only verification | Current state (fixture) |
|---|---|---|---|---|
| Alpha-Wiki Creator | fixture://alpha-wiki-creator | fixture 0.8.2 | local test only | fixture local snapshot |
| Temporal Cloud | fixture://temporal | fixture queue list | recorded read-only probe | fixture queues 0 pollers |
| Railway control plane | fixture://railway | fixture services | recorded redeploy state | fixture runtime CRASHED |
| Agent Factory | factory/ | fixture workflow | local layout test | fixture runtime blocked |
| Harness² | fixture://harness2 | fixture profile | recorded offline check/auth | fixture offline pass, live auth blocked |
| ITSPlan / X-Plan | fixture://x-plan | fixture API | recorded read-only auth | fixture read-only verified, writes blocked |
| GitLab | fixture://gitlab | fixture project | recorded read-only probe | fixture read-only verified |
| GitHub | fixture://github | fixture release | not probed live | fixture release documented, live unknown |
| Engineering Governance Core (local tools) | tools/ | fixture schemas | local tests | fixture local tools present |
| OpenCode | fixture://opencode | fixture CLI | recorded version probe | fixture local CLI present |
| Local tools | fixture platform | fixture git/node | read-only probe | fixture local tools present |

## Secret and safety rules

- Fixture only; never place credentials in outputs.
