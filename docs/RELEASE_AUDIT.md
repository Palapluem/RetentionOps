# v0.1.0 release gates

Target: 2026-11-13, Asia/Bangkok. Current status: **not a release**. Mark a gate only with
direct evidence; local synthetic evidence does not satisfy a cloud/real-data gate.

December 31, ROP-042: [incremental intake and full replay](evidence/ROP-042_2026-12-31.md)
match on a generated history. No approval for external source rights, producer authenticity,
backfill into a closed interval, automatic publication, deployment or human acceptance.

December 30, ROP-041: [automated queue recovery](evidence/ROP-041_2026-12-30.md) covers
local synthetic publications, proof scope and stale handoffs. The [human record](HANDOFF_ACCEPTANCE.md)
is blank. Neither role has signed off through this exercise. No gate changes.

December 29, ROP-040: the [synthetic renewal exercise](evidence/ROP-040_2026-12-29.md)
exposes a timing conflict, not a new target. [Owner decisions](SOURCE_READINESS.md) on
source, uses, retention, eligibility and hand-checked outcomes remain outstanding. No
external data or shadow study is approved. No release gate changes.

December 29, ROP-039B: [operator review and recovery](evidence/ROP-039B_2026-12-29.md)
exercises seven local dispositions. The alert keys are local records, not delivered alerts.
No private-target sign-off, admission automation or source authorization follows.

December 29, ROP-039A: the [scheduled delivery rehearsal](evidence/ROP-039A_2026-12-29.md)
uses supplied synthetic controls and has no deployment credentials. It cannot demonstrate a
live upstream heartbeat, alert, authenticated user, approved source or recovery on a private
target. The [pilot plan](PRIVATE_PILOT.md) proposes separate tests and owners. No gate changes.

December 26, ROP-031: the [offline ensemble comparison](evidence/ROP-031_2026-12-26.md)
did not justify adopting the challenger. The combined review tree retains the ROP-030
training proposal. Verify actual-target CI and human approval independently of the ML result.

December 26, ROP-030 review candidate: [paired ML and dependency checks](evidence/ROP-030_2026-12-26.md)
and [local AI boundary review](evidence/ROP-030_AGENT_SECURITY_2026-12-26.md).
The new lock omits LightGBM. Older PRs still contain it. Require explicit owner acceptance of
ranking changes, independent review, a fresh install and actual-target CI before adoption.
No branch protection, authentication, release or model promotion is implied.

December 26: [Security, admission and 22-PR ancestry check](evidence/ROP-029_2026-12-26.md).
The API and cloud lock checks are separate from the full training dependency gate. A local
capacity limit does not authenticate requests. No release boxes change on this evidence.

Earlier: [ML/data checks and the 17-PR integration inventory](evidence/ROP-024_2026-12-26.md).
Hold for the default-lock advisory, review of both integration merges and fresh CI against
main. A clean merge simulation is not a release decision.

December 25 checkpoint: [local recovery and clean-checkout tests](evidence/ROP-018_2026-12-25.md)
passed on synthetic data. The full training lock audit reports [one unpatched LightGBM
advisory](https://github.com/Palapluem/RetentionOps/issues/27). Keep the dependency and release
gates open. Neither image isolation nor a successful local rollback closes those gates.
The [native Ollama browser and release-switch drill](evidence/ROP-019_2026-12-25.md)
verified the optional review on synthetic data only. The [capacity and queue drill](evidence/ROP-020_2026-12-25.md)
checks historical ranking consistency and recovery. Browser checks do not substitute for
owner UX acceptance, human review or the full dependency gate.

- [ ] Approved source rights, data classification, eligible population and label definition.
- [ ] Private cloud resources, regional alignment, budget alerts and least-privilege IAM verified.
- [ ] GCS/BigQuery ingestion, lineage, schema checks and retry reconciliation verified.
- [ ] Raw-event point-in-time features, late corrections and mature cohort labels verified.
- [ ] Fixed time-aware training/validation/test, baseline comparison and model card complete.
- [ ] Versioned artifacts and reproducible model/data/environment hashes verified.
- [ ] Idempotent cloud scoring and source/target count reconciliation verified.
- [ ] Authenticated API, bounded queries, public-data boundary and denial tests pass.
- [ ] Next.js dashboard shows real API values, cohort denominators, source and freshness.
- [ ] PR CI and human code review pass; main governance limitations documented.
- [ ] Dependency/secret/privacy review and actual cost exposure reviewed.
- [ ] Recovery/replay/rollback and monitoring/schedule behavior tested.
- [ ] Clean-checkout demo and cloud run IDs/revisions captured.
- [ ] Known limits and measured performance boundaries documented.

Day 1 evidence: [local engineering report](evidence/DAY1_2026-11-03.md). Synthetic-only
results are suitable for development demonstrations, not proof of real churn performance,
production readiness or campaign value. If cloud/source dependencies remain incomplete,
describe the result as a local preview and list those gates; do not create a release tag.
