# Deliver an event-backed analyst workspace with reproducible delivery

Canonical map: https://github.com/Palapluem/RetentionOps/issues/5

## Consolidated review route (ROP-034, 27 December 2026 Bangkok)

Before the [decision workspace](https://github.com/Palapluem/RetentionOps/issues/61),
`python scripts/review_stack.py` at `79fbc18` found all 29 open PR head commits in
its full history, 64 commits ahead of `origin/main` (`d49a163`). No PR was merged,
closed or retargeted. Ancestry alone cannot rule out later reversions or prove approval.

| Review checkpoint | Scope | Avoid double counting |
|---|---|---|
| #4, #8, #11, #15, #17, #19, #21, #23, #25 | Foundation through verified serving | #9 joins via `b8da121`. Review the combined UI and API, not a second UI merge. |
| #28, #30, #32, #34, #36, #38, #40, #42, #44, #46, #48, #50 | Recovery, quality and scaling | #13 joins via `1de0f15`. #51 and #50 share `8b1d6a6`; their bases differ. |
| #53, #55 | LightGBM-free training candidate and offline blend | #56 and #55 share `ba8038d`; #56 is the older combined diff to main. |
| #58, #60 | Offline activity studies | #60 includes #58 and blocks promotion of LR90. Neither changes the v3 selector. |

GitHub reported `UNSTABLE` on the 13 PRs from #28 through #51 in this list and `CLEAN`
on the other 16. Do not roll out intermediate trainers or waive [#27](https://github.com/Palapluem/RetentionOps/issues/27).
`CLEAN` is a merge-state observation, not a review or an audit. Rerun the read-only report
with authenticated `gh` and full local Git history before deciding. Investigate any
`not_proven` ID or shallow history; refresh refs separately if needed.

**Owner decision:** review one combined diff against the current main plus the incremental
`79fbc18...HEAD` diff. Check for unrelated changes and lost behavior at both joins. Recheck
head SHAs, base drift, tests and dependency gates. If approved, prefer a history-preserving
merge of the reviewed combined tip rather than merging overlapping stacks. Only then
reconcile remaining PRs and issue references by verified ancestry. Keep branches and human
review threads until the owner signs off. A model restore changes data, not Git history.

### Cutoff diagnostics follow-up (ROP-035)

Review [#62](https://github.com/Palapluem/RetentionOps/pull/62) as `79fbc18...51c15cb`
(including the read-only check), then [#63](https://github.com/Palapluem/RetentionOps/issues/63)
as `51c15cb...9a0d1be` on the diagnostics branch. The read-only inventory at `aac3999` found
all 30 then-open PR heads in history, with the same two shared pairs and no `not_proven`
entries. Compare the combined tip against current main separately. Check [the failed replay
and v1/v2 restore](../evidence/ROP-035_2026-12-27.md) before any integration decision.

### Source reconciliation follow-up (ROP-036)

Review [#64](https://github.com/Palapluem/RetentionOps/pull/64) before the
[full export check](https://github.com/Palapluem/RetentionOps/issues/65), `9a0d1be...7a6daa3`.
At `8eedd8f`, the inventory found all 31 then-open heads in history with the same shared
pairs. Inspect the [equal-volume transfer and recovery](../evidence/ROP-036_2026-12-27.md)
and recheck current main and all review gates. No stack changes are implied.

### Monthly labels and input monitoring (ROP-037)

Review [#66](https://github.com/Palapluem/RetentionOps/pull/66) first. For
[#67](https://github.com/Palapluem/RetentionOps/issues/67), inspect `7a6daa3...58a7fcc`:
monthly eligibility for fitting and serving (`49c9126`), input inspection, verification and
CI (`507962d`), then the version-checked comparison (`f5d22b7`). The [synthetic drill](../evidence/ROP-037_2026-12-28.md)
uses two matched receipts one day apart in label availability. Only the second blocks replay.
At `f5d22b7`, all 32 then-open heads were ancestors, including the two shared pairs. Recheck
against current main and rerun the inventory before an owner decision.

### Input revisions (ROP-038)

Review [#68](https://github.com/Palapluem/RetentionOps/pull/68) before the
[#69](https://github.com/Palapluem/RetentionOps/issues/69) diff from `58a7fcc`. Check the
cutoff availability correction (`5720538`), frozen-window counts (`afecce1`), analyst view
(`4cd1ebf`) and stored-row bounds (`40f4146`). The [matched-export drill](../evidence/ROP-038_2026-12-28.md)
keeps the historical ranking and both marginal distributions unchanged. At `4cd1ebf`, all
33 then-open heads were ancestors; the two shared pairs were unchanged. Refresh the
inventory, base and CI before any integration decision.

### Scheduled delivery (ROP-039A)

Start from [Preserve correction timing and compare late input counts without rescoring](https://github.com/Palapluem/RetentionOps/pull/70)
at `440f312`. Inspect the independent observation and verification in `71aba13`, then the
[disposable pipeline rehearsal](../../scripts/rehearse_freshness.py) in `35cbf3b`. The
full-history inventory at the base included all 34 then-open heads and the same shared
pairs. Compare against current main independently. The [private pilot plan](../PRIVATE_PILOT.md)
identifies the next owner decisions without granting deployment or source access.

### Operator review (ROP-039B)

Review the [scheduled delivery draft](https://github.com/Palapluem/RetentionOps/pull/74)
at `3987005` before the [operator decision policy](https://github.com/Palapluem/RetentionOps/issues/73).
Check the log and read boundary (`8e94fb9`), failure/recovery exercise (`6bd7496`) and
[Data Quality Center](../evidence/ROP-039B_2026-12-29.md) (`2f61ec1`). Check the first-alert
history fix (`669f873`) and the corrected producer export and AI boundary (`b54d6a5`).
The base inventory included 35 open heads, with both prior shared pairs. Keep the dependency and the separate
[permitted source and ground truth decision](https://github.com/Palapluem/RetentionOps/issues/72)
open for human review. This incremental draft does not clear the combined candidate.

### Source and business review (ROP-040)

Review after the [operator draft](https://github.com/Palapluem/RetentionOps/pull/75)
at `994a116` for an isolated diff. Its full history contained all 36 then-open PR heads,
not 36 approvals. The [source decision](https://github.com/Palapluem/RetentionOps/issues/72)
can proceed independently of integration and cloud planning. Start with the
[private decision procedure](../SOURCE_READINESS.md) and [worksheet](../RENEWAL_REVIEW.md).
Compare the [synthetic answers and timing](../evidence/ROP-040_2026-12-29.md) only after
independent assessment. Leave the decision open until the responsible humans respond.

### Trace the published queue (ROP-041)

Review [the source-readiness draft](https://github.com/Palapluem/RetentionOps/pull/76)
at `748afd5` before the [queue handoff](https://github.com/Palapluem/RetentionOps/issues/77).
At `1c85251`, all 37 then-open PR heads were ancestors, not approvals. Compare the
[synthetic verification](../evidence/ROP-041_2026-12-30.md) with the [two-person exercise](../HANDOFF_UAT.md).
Keep the handoff open for operator and analyst decisions. Data rights, feed controls and
private-target approval remain separate.

### Incremental ingestion (ROP-042)

Start from the [queue handoff draft](https://github.com/Palapluem/RetentionOps/pull/78)
at `74e1de4`. For [#79](https://github.com/Palapluem/RetentionOps/issues/79), review the
batch and seal boundaries (`9b4e1f5`), sequence-gap checks (`a43f49f`), explicit paths
and report contract (`4189a65`), then the [replay and cost probes](../evidence/ROP-042_2026-12-31.md)
(`6341ea5`). All 38 then-open heads were ancestors at that checkpoint. Review the combined
diff and human decisions separately. The next proposed drill concerns an isolated rebuild,
not modifying a closed interval or advancing the live queue.

## Destination

Receive a versioned synthetic event source, validate and replay it through point-in-time
features, evaluated models and versioned scores into an analyst workspace, with tested
local/container/CI delivery.

## Notes

The owner authorized execution after decisions on 2026-11-03. Continue local implementation
while source rights and paid cloud approval remain external gates. Preserve the original
local Execution Kit outside Git and Docker contexts. The existing stack begins with
[Establish engineering foundation and verified synthetic vertical slice](https://github.com/Palapluem/RetentionOps/pull/4)
and [Derive synthetic features from subscription events with point-in-time tests](https://github.com/Palapluem/RetentionOps/pull/8).
[Build an API-backed Next.js retention analyst workspace](https://github.com/Palapluem/RetentionOps/pull/9)
and [Add replayable local event-source ingestion](https://github.com/Palapluem/RetentionOps/pull/11)
build on the event layer. Review their combined API, pipeline and storage behavior before
retargeting or merging; existing branch checks apply to their current bases. Current
implementation status is recorded in `docs/BACKLOG.md`.

The local intake is synthetic-only; a real-data adapter and live GCS/BigQuery execution
require separate rights and cloud readiness decisions.

## Decisions so far

[Define temporal event, renewal-label, and analyst-serving contracts](https://github.com/Palapluem/RetentionOps/issues/6)
resolved the day-grain event/revision rules, label maturity and analyst views; the source
contract and implementation limits are recorded in `docs/EVENT_CONTRACT.md`.

## Not yet specified

The owner confirms no GCP account exists. KKBox access/terms and a supported prospective
label; account/project/region/budget; deployment identity, final authentication and production
release approval remain open gates. [Verify cloud readiness and review a bounded GCP
resource plan](https://github.com/Palapluem/RetentionOps/issues/2) has a resource plan and Thai
onboarding guide, with live readiness pending account setup.

## Out of scope

Unapproved cloud creation/IAM/public exposure; restricted raw redistribution; campaign
uplift/ROI claims; Kafka/Kubernetes/Feast; production-ready or release claims without gates.
