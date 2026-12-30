# From synthetic rehearsal to a private pilot

**Decision requested, 29 December 2026:** aim first for a private, read-only rehearsal with
one operator and one analyst. Let them answer “Did the expected data arrive, which release
can I trust, and what should I do if the next batch fails?” Keep customer contact, automatic
promotion and real data out of that rehearsal. A later shadow study needs separate permission.

The product still runs on generated events, fixed historical cutoffs and local SQLite. A
hosted CI container is short-lived test infrastructure, not a deployed pilot. The cloud writer
has fake-client evidence only. All targets below are **proposals for review**, not observed
service levels, approvals or changes to the [release checklist](RELEASE_AUDIT.md).

## Work order

| Decision and owner | Work and evidence needed to move on | If the gate stays open |
|---|---|---|
| 1. Candidate: repository owner + independent reviewer | Review the [combined tree and both historical joins](wayfinder/map.md), then the incremental diff. Pin base and tip. Require clean checkout, actual-target CI, all lock and installed-package audits, no unresolved critical findings and recorded review. Resolve [older training environments](https://github.com/Palapluem/RetentionOps/issues/27) without waivers. | Keep drafts. Do not deploy an intermediate branch, change bases or promote a model on ancestry alone. |
| 2. Intake: data engineer + feed owner | Review [delivery freshness](https://github.com/Palapluem/RetentionOps/issues/71), then [quality actions and operator review](https://github.com/Palapluem/RetentionOps/issues/73). Rehearse every case below with generated data. | Observe only. No automatic clearance, retry or quarantine. |
| 3. Rights: data owner + business owner | In parallel, [decide permitted use and renewal ground truth](https://github.com/Palapluem/RetentionOps/issues/72). Approve purposes separately. | Stay synthetic. A synthetic-only infrastructure review can proceed independently. |
| 4. Environment: owner + security and cost reviewers | Choose an isolated host or review [the bounded GCP plan](https://github.com/Palapluem/RetentionOps/issues/2). Approve identity, denial cases, cost envelope, teardown and a fixed end date before access or changes. | Continue with disposable CI. No account, credentials, billing, infrastructure or IAM changes implied. |
| 5. Private rehearsal: operator + analyst | On the approved target, run the access, retry, performance, rollback and cleanup drills below. Record redacted evidence against the exact image and policy. | No pilot users. Stop writers and preserve the last verified version. |
| 6. Shadow study: data, ML and business owners | Only after gates 1–5 and purpose-specific approval: prospective scoring in isolation, delayed evaluation and a signed review against the preregistered baseline. | No real scores, targeting, campaign ROI or production claim. |

The local exercises for gate 2 are ready for review. Neither the owner decisions nor
the private-target tests are complete. Gates 1, 3 and environment planning can proceed in
parallel. Each subsequent implementation needs its own scoped issue, tests, evidence and PR.

## ROP-039: data quality and operator decisions

**A. What arrived?** [check-freshness](OPERATIONS.md#check-a-scheduled-delivery) accepts a
schedule independent of the delivery. It can report absence even with no intake job. A
[matched export can be two days behind](evidence/ROP-039A_2026-12-29.md). Conversely, feed
watermarks can meet the target while a transfer loses a renewal. Keep both checks. Before
using them for admission, the feed owner must provide an independent control for each feed,
a recipient arrival log, a common business timezone and evidence of who issued each record.
Include quiet days. A missed monitor run must be detectable outside the monitor itself.

**B. What should an operator do?** The [local rehearsal](evidence/ROP-039B_2026-12-29.md)
implements these responses as `quality-review-v1` in an explicit writer, `record-quality`.
The [operator runbook](OPERATIONS.md#record-a-quality-review) defines actions and exit
codes. The data engineer and feed owner must approve any pilot admission rule. There is
no automatic enforcement, alert transport, operator identity or override.

| Finding | Proposed response for the candidate | Required test |
|---|---|---|
| Confirmed absence before deadline | Wait until deadline. If nobody checked, report unknown instead and investigate the missing check. | Never carry yesterday's result forward as fresh. |
| Missing, behind or unreported at deadline; late but covered | Hold for feed-owner review. Distinguish late recovery from on-time receipt. | One notification per source, target, policy and finding; retry must not duplicate it. |
| Invalid revision, wrong receipt, label deadline or integrity failure | Reject the offending input or publication under its existing contract. Preserve the valid prior version. | Same-size substitution, one-day-late correction, failed diagnostic write and restore. Corrupt active scores must remain unavailable. |
| Similar business records or unusual but legal values | Investigate without dropping, capping or relabeling rows | Duplicate revision key fails. Distinct payments on one day still count; repeated activity on one day counts once. Test an extreme valid fee separately from an invalid fee. |
| Drift or changed counts after cutoff | Review with the published denominators and original windows | Equal totals with opposing changes; no automatic rescoring, retraining or selection. |

**Proposed pilot admission rule:** require the exact scheduled release and freeze, independent
arrival and coverage evidence, full producer proof, temporal eligibility and human sign-off.
Stop on missing or unverifiable evidence. A rejection needs a corrected intake and a new
review. Waits and holds require follow-up, not a trainer retry. An advisory requires a
recorded owner disposition. Even `checks_met` is only evidence for that sign-off. A replay
must independently repeat its checks. The local CLI does not grant or enforce admission.

For suspected duplicates, compare distinct logical events after revision resolution using a
feed-owner-approved business key. Without one, report ambiguity. For outliers, agree on units,
minimum support and thresholds using training data only. Test exact boundaries, sparse groups
and expected seasonal changes. Never select thresholds from holdout outcomes.

Quarantine should retain an immutable reference, scope, policy, observation, reason and
resolution history in restricted storage. No raw rows in alerts. If intake never produced a
release, retain a safe attempt reference, not a fabricated release. A corrected export gets
its own identity and original pre-transfer receipt. Require the whole check sequence again.

The [local Data Quality Center](ANALYST_UX.md#data-quality-center) separates **expected
delivery**, **attempts** and **active release**. Recheck these boundaries on the target:
source, target, observation and policy; attempt run ID; published model version. Test empty,
unknown, zero, conflicting and stale (409) states, keyboard access, 320 px and desktop,
axe, and zero new AI or external calls.
A failed candidate must not replace the active queue. An invalid active release must not
serve old scores under a new label.

Before requesting private access, run the [local queue handoff](HANDOFF_UAT.md) and
save a private copy of the [two decisions](HANDOFF_ACCEPTANCE.md). Ask both participants
why the same inputs can be held and why a matching receipt can identify a different raw
release. Repeat with the approved environment and identity controls at gate 5. Local
acceptance cannot substitute for that exercise.

## Authority and ground truth

Use the [source decision procedure](SOURCE_READINESS.md) for gate 3. Local analysis,
training, cloud transfer, derived artifacts, aggregate presentation and shadow scoring
require separate decisions. Set retention dates and test key separation and deletion.
Keep sensitive evidence in the approved system. No synthetic renaming of external records.
A flat snapshot without reliable arrival history supports at most an explicitly approved
offline study, not point-in-time verification.

Before access, have the business owner hand-check the [renewal worksheet](RENEWAL_REVIEW.md),
including non-renewal and ambiguous cases. Specify eligibility, prediction time, grace,
reversals, cancellation, reinstatement, overlapping plans and late corrections. Exclude
unresolved outcomes from performance claims and report their denominator. Do not assume
the simulator's 30-day rule.

## First environment decision and cost stop

An existing private host still needs explicit approval, named user authentication, access
logs, retention and a tested restore. Keep one writer and a read-only serving store on that
host. Do not expose today's unauthenticated loopback services or copy a writable SQLite file
between replicas. A private host rehearsal cannot satisfy a cloud gate.

For GCP, start smaller than the [full plan](../infra/gcp/resource-plan.json). Request a
**single manual synthetic ingestion rehearsal** into the [pre-existing private bucket and
bronze table](CLOUD_INGESTION.md#resource-contract) in the same approved location. No
scheduler, web service or real data. Provisioning, if needed, requires its own prior decision.

- Before approval, price the input plus bronze bytes, version retention, writes, query bytes,
  retries, logs and transfer using current regional rates. Record currency, monthly budget,
  per-run allowance, remaining allowance, alert recipient and cleanup owner privately. An
  unset allowance means stop. A budget alert is not a hard cap.
- Predeclare upload and billed-query byte limits, maximum attempts including retries and
  retention expiry. Include the maximum number of queries in the estimate. Stop if any limit
  or cost is unknown, scope changes, or reconciliation is uncertain. Inspect prior generation
  and job state before a retry. Verify exact row/key/content parity and zero duplicate appends.
- Review separate least-privilege identities, short-lived credentials and denied access. Keep
  CI without deployment rights. Require a second approval before serving or scheduling. Cloud
  serving needs a durable versioned store, atomic activation, bounded reads and authenticated
  web-to-API requests. The local volume and proxy do not provide these.
- End the approved window by stopping triggers and writers, revoking temporary access,
  removing only approved temporary resources, checking retained versions, tables, images
  and logs against policy, and reconciling residual billing. Preserve required evidence.

## Acceptance exercise on the chosen private target

Fix the workload and limits before running. Suggested first target: 650 synthetic subscribers,
four readers, 25 rounds, an agreed review capacity of 10%, and no automatic actions.

1. Deny anonymous, revoked, wrong-role and wrong-service requests at both web and API.
   Check that an analyst cannot publish or restore and cannot read raw storage. Require
   zero unauthorized successes and zero subscriber payloads in logs or external requests.
2. Rehearse seven scheduled observations including absence, an idle covered feed, stale
   activity, unreported coverage, a late delivery, a bad transfer and an on-time batch.
   Require seven correct dispositions, no duplicate alerts and no manual data edits.
3. Compare 100 responses to the pinned ranking. Require 100/100 consistent pages and a
   proposed p95 below 2 s. Pause on any mixed version, incorrect denominator or bypass.
4. Interrupt a write and retry the same release. Require one activation, no duplicate score
   keys, stale links rejected and no partial publication. Restore the previous queue within
   a proposed 15 minutes, with identical IDs, order and scores. Verify cleanup and cost.

Before any real shadow scoring, separate **unlabelled scoring** from historical evaluation.
Freeze eligible rows and as-known inputs before outcomes arrive. Register baseline, challenger,
seeds, capacity, cohort support, uncertainty method, calibration and loss limits in advance.
Collect at least two new mature cohorts and meet the agreed support requirement. Compare
average precision, Brier score, calibration and capture at capacity with stable denominators.
Report inconclusive results. Keep the existing trainer and offline challengers unchanged.
A shadow result does not estimate treatment effect. Contact or uplift measurement requires a
separate authorized intervention study and a new go/no-go decision.
