# Critical path and tracked work

[Engineering foundation and verified synthetic vertical slice](https://github.com/Palapluem/RetentionOps/issues/1)
tracks the Day 1 implementation. The 24 Execution Kit tickets were reviewed as planning
input; they have not been mass-created or marked done. This list groups their deliverables
into reviewable follow-up slices. Each slice needs an issue, acceptance criteria, tests,
evidence, branch and PR before implementation.

## Local implementation and integration

- [Establish engineering foundation and verified synthetic vertical slice](https://github.com/Palapluem/RetentionOps/issues/1) — [foundation PR](https://github.com/Palapluem/RetentionOps/pull/4).
- [Derive synthetic features from subscription events with point-in-time tests](https://github.com/Palapluem/RetentionOps/issues/3) — [event-features PR](https://github.com/Palapluem/RetentionOps/pull/8), including label corrections and maturity tests.
- [Build an API-backed Next.js retention analyst workspace](https://github.com/Palapluem/RetentionOps/issues/7) — [workspace PR](https://github.com/Palapluem/RetentionOps/pull/9), with local browser/container evidence.
- [Add replayable local event-source ingestion](https://github.com/Palapluem/RetentionOps/issues/10) — [intake PR](https://github.com/Palapluem/RetentionOps/pull/11), separating generation, quality-gated intake and replay.
- [Add LightGBM candidate comparison and experiment manifest](https://github.com/Palapluem/RetentionOps/issues/14) — [model PR](https://github.com/Palapluem/RetentionOps/pull/15), with validation-only selection and immutable selected-model scores.
- [Integrate the selected-model API and local system dashboard](https://github.com/Palapluem/RetentionOps/issues/16) — current integration of workspace, source intake and model-publication behavior; combined verification is required.
- [Audit publication paths and interruptions](https://github.com/Palapluem/RetentionOps/issues/20) — [ROP-015 evidence](evidence/INTERRUPTION_AUDIT_2026-11-08.md). Caught interruptions are recorded. Abrupt termination still needs operator investigation, not an inferred timeout.
- [Add local privacy-bounded AI insights and data-quality monitoring](https://github.com/Palapluem/RetentionOps/issues/22) — ROP-016; aggregate-only System monitoring and optional local Ollama, with mocked-provider CI and no paid/cloud dependency.
- [Verify served cohorts and keep local insights aligned with the displayed release](https://github.com/Palapluem/RetentionOps/issues/24) — ROP-017; shared publication checks, visible holdout denominators and release-aware local insight results.
- [Detect silent publication drift and restore a verified local release](https://github.com/Palapluem/RetentionOps/issues/26) — ROP-018; [clean-checkout and recovery evidence](evidence/ROP-018_2026-12-25.md). The API image excludes the training stack. The full Python audit at that revision was blocked by [LightGBM #27](https://github.com/Palapluem/RetentionOps/issues/27).
- [Recheck local AI reviews and link to release evidence](https://github.com/Palapluem/RetentionOps/issues/29) — ROP-019; [native Qwen3 test, release switch and mobile checks](evidence/ROP-019_2026-12-25.md).
- [Redesign the workspace around review capacity](https://github.com/Palapluem/RetentionOps/issues/31) — ROP-020; [ranked cohort, keyboard review and restore drill](evidence/ROP-020_2026-12-25.md). Owner UX acceptance and human review remain open.
- [Keep unfinished attempts visible beyond the latest ten](https://github.com/Palapluem/RetentionOps/issues/33) — ROP-021; [abrupt stop followed by ten successful source stages](evidence/ROP-021_2026-12-25.md). No automatic stale-run resolution.
- [Integrate optional GCS/BigQuery adapters with current release and recovery behavior](https://github.com/Palapluem/RetentionOps/issues/35) — ROP-022; synthetic-only, fake-client verification, cloud SDKs remain optional, and no real cloud readiness is claimed.
- [Reject missing run transitions and verify source retry](https://github.com/Palapluem/RetentionOps/issues/37) — ROP-023; [CLI and HTTP retry drill](evidence/ROP-023_2026-12-26.md). Both lock audits remain blocking.
- [Reconcile holdout metrics and served scores](https://github.com/Palapluem/RetentionOps/issues/39) — ROP-024; [ML reproduction and stack inventory](evidence/ROP-024_2026-12-26.md).
- [Align intake and HTTP contracts](https://github.com/Palapluem/RetentionOps/issues/41) — ROP-025; [contract and integrated HTTP checks](evidence/ROP-025_2026-12-26.md).
- [Check activation postconditions and workspace isolation](https://github.com/Palapluem/RetentionOps/issues/43) — ROP-026; [rollback and overlap tests](evidence/ROP-026_2026-12-26.md).
- [Measure synthetic scale and reduce peak memory](https://github.com/Palapluem/RetentionOps/issues/45) — ROP-027; [paired measurements and verified read checks](evidence/ROP-027_2026-12-26.md).
- [Measure concurrent reads and isolate the Python API installation](https://github.com/Palapluem/RetentionOps/issues/47) — ROP-028; [latency and dependency audits](evidence/ROP-028_2026-12-26.md). Training at that revision was blocked by [#27](https://github.com/Palapluem/RetentionOps/issues/27).
- [Bound verification waits and audit installed packages](https://github.com/Palapluem/RetentionOps/issues/49) — ROP-029; [security findings and integration checks](evidence/ROP-029_2026-12-26.md).
- [Evaluate histogram boosting and review local AI boundaries](https://github.com/Palapluem/RetentionOps/issues/52) — ROP-030; [paired results](evidence/ROP-030_2026-12-26.md) and [AI findings](evidence/ROP-030_AGENT_SECURITY_2026-12-26.md). Owner decision pending.
- [Compare soft voting on new cohorts](https://github.com/Palapluem/RetentionOps/issues/54) — ROP-031; [124 matched trials](evidence/ROP-031_2026-12-26.md). Keep the ensemble out of serving and the historical LightGBM package out of the candidate stack.
- [Compare activity windows](https://github.com/Palapluem/RetentionOps/issues/57) — ROP-032; [120 paired synthetic event trials](evidence/ROP-032_2026-12-26.md). LR90 met the criteria for a separate integration review. No trainer or serving change.
- [Stress-test LR90 before integration](https://github.com/Palapluem/RetentionOps/issues/59) — ROP-033; [paired missing-activity scenarios](evidence/ROP-033_2026-12-26.md). Abrupt disengagement failed both comparisons. Keep LR90 offline and investigate an independent signal of telemetry completeness.
- [Consolidate review and test the decision workspace](https://github.com/Palapluem/RetentionOps/issues/61) — ROP-034; [review route](wayfinder/map.md) and [receipt, windows, SHAP and simulator evidence](evidence/ROP-034_2026-12-27.md). Multi-window LR remains offline. A pre-transfer receipt checks dates, not upstream instrumentation or causal impact.
- [Locate activity delivery differences by cutoff](https://github.com/Palapluem/RetentionOps/issues/63) — ROP-035; [failed replay, matched release and restore evidence](evidence/ROP-035_2026-12-27.md). The original receipt remains the default. Cutoff diagnostics require an opt-in producer receipt.
- [Verify every feed before replay](https://github.com/Palapluem/RetentionOps/issues/65) — ROP-036; [equal-volume substitutions and recovery](evidence/ROP-036_2026-12-27.md). The full receipt covers normalized revisions, not sender authentication or upstream capture.
- [Check monthly label deadlines and monitor event inputs](https://github.com/Palapluem/RetentionOps/issues/67) — ROP-037; [matched upstream shifts and late correction](evidence/ROP-037_2026-12-28.md). Input shifts prompt review; late labels block replay.
- [Preserve correction timing and compare later counts](https://github.com/Palapluem/RetentionOps/issues/69) — ROP-038; [40 changed rows with unchanged totals](evidence/ROP-038_2026-12-28.md). Keep cutoff inputs fixed even when later records change the retrospective counts.
- [Verify delivery freshness independently and map the private pilot gates](https://github.com/Palapluem/RetentionOps/issues/71) — ROP-039A; [synthetic delivery rehearsal](evidence/ROP-039A_2026-12-29.md). This check has no authority over the active release.
- [Decide quality actions, quarantine and release-pinned operator review](https://github.com/Palapluem/RetentionOps/issues/73) — ROP-039B; [local Data Quality Center rehearsal](evidence/ROP-039B_2026-12-29.md). Freshness and policy still need human review. No automated enforcement or external alerting.
- [Trace the published queue and rehearse an operator-to-analyst handoff](https://github.com/Palapluem/RetentionOps/issues/77) — ROP-041; [local verification](evidence/ROP-041_2026-12-30.md) and [two-person UAT](HANDOFF_UAT.md). Human acceptance remains open.
- [Ingest availability batches and reconcile Bronze, Silver and Gold](https://github.com/Palapluem/RetentionOps/issues/79) — ROP-042; [operator procedure](INCREMENTAL_INGESTION.md) and [full replay comparison](evidence/ROP-042_2026-12-31.md). No automatic training or historical rewrites.

Proposed next: reconstruct a disputed interval in an isolated root, compare affected
cutoffs, features, labels and ranked membership against a pinned baseline, and rehearse
recovery. Never patch a closed interval in the active chain. Keep temporal dataset design,
orchestration and monitoring as separately reviewed changes.

The dependency chain starts with foundation → event features → local intake → model selection.
The workspace branches from event features. Review the combined API, pipeline and storage
changes when integrating these branches; a green check against one PR's current base does
not prove the combined stack. Keep review diffs focused and retest after each base change.

## External readiness and schedule

Use the [private pilot work order](PRIVATE_PILOT.md) for the next decisions.
[Establish permitted source use, eligibility and renewal ground truth](https://github.com/Palapluem/RetentionOps/issues/72)
(ROP-040) has a [source review procedure](SOURCE_READINESS.md), [blind worksheet](RENEWAL_REVIEW.md)
and [synthetic calendar check](evidence/ROP-040_2026-12-29.md). Keep it open for the data
and business owners. No records are requested. The November dates below are historical
planning targets, not evidence of delivery.

The owner has not created a GCP account. The resource plan and Thai onboarding guide are
available, while account/project/region/budget and cost/IAM approvals remain open. Source
rights, approved eligibility and the business label definition are unresolved.

Cloud readiness remains tracked in
[Verify cloud readiness and review a bounded GCP resource plan](https://github.com/Palapluem/RetentionOps/issues/2).

| Planned period | Next deliverable | Dependency / acceptance |
|---|---|---|
| Nov 4 foundation | Review Day 1 PR, establish governance and source rights gate | Local evidence + CI; confirm branch rules/board support; record approved data rights |
| Nov 5 data platform | Local event intake and optional GCS/BigQuery adapter code; fake-client tests only | Real GCP project, source rights, budget/IAM approval; real object/job evidence, reconciliation and cost checks remain |
| Nov 6 features | Subscription events, normalization, PIT feature snapshots | Actual source contract; independent event/correction cutoff fixtures |
| Nov 9 ML | [ROP-011](https://github.com/Palapluem/RetentionOps/issues/14): bounded LightGBM comparison, immutable local experiment manifest and selected-model batch scoring | Validation-only selection, artifact provenance, SQLite model/cutoff/customer unique keys; Cloud Run and BigQuery batch scoring remain gated by ROP-002 |
| Nov 10 backend | Integrate the selected-model workspace API; prepare governed cloud reads | Consistent model/source identity and bounded queries; cloud identity, auth denial and query-cost bounds remain gated |
| Nov 11 frontend | Integrate Next.js risk/cohort/freshness/model views | Typed API, desktop/mobile/error/loading/empty E2E and provenance |
| Nov 12 reliability | OIDC deployment, schedule/monitoring, recovery/cost drills | Actual run/revision IDs and failure/recovery evidence |
| Nov 13 release | Clean checkout, human audit, model card, demo | All P0 gates pass before v0.1.0 |

Independent work while cloud is unavailable: event-based synthetic generator, replayable
local intake, feature-window and late-arrival tests, local Parquet/source contracts and cloud
adapter tests using an explicit fake boundary. Fakes must never be labeled as Google Cloud
integration evidence.
Do not let the calendar bypass correctness, rights, privacy or release gates.

## One-week local completion window (Nov 20–26, 2026)

The original Nov 4–13 dates have passed. This catch-up window targets a reviewable local
synthetic preview; it does not promise a GCP or real-data release while account, source-rights,
business-label, authentication and ordered human PR-merge gates remain open.

| Day | Focus | Exit evidence |
|---|---|---|
| Nov 20 | DA + optional local AI (ROP-016) | Release-backed data-quality/model-health summary; local insight uses only allowlisted aggregates; absent Ollama is non-blocking |
| Nov 21 | DevOps audit | CI and local/container paths compared; dependency/repository scans and protected-path exclusions recorded |
| Nov 22 | Pipeline reliability | Clean synthetic source → ingest/replay → selected-model publish → API reads; failure preserves last good release |
| Nov 23 | Analyst UX | System, cohort and AI opt-in journeys verified at desktop/mobile, including missing-model and empty states |
| Nov 24 | Security/privacy audit | Prompt/payload boundary, loopback/private service, model output schema and artifact exclusion reviewed |
| Nov 25 | Clean-checkout verification | Locked install, full smoke, browser tests, audits and repository checks from a clean tree |
| Nov 26 | Delivery handoff | Evidence/learning log, model/data boundaries, open gates and PR review instructions current; no automatic merge/release |

Cloud resources, source licensing/labels and production auth remain tracked gates; local fake
or synthetic evidence must not be relabeled as their completion.

November 7–8 are optional buffer days. [The Day 1–4 re-audit](evidence/DAYS1_4_REAUDIT_2026-11-07.md)
records the local evidence and the remaining cloud/real-source gates.
