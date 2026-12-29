# Would you count this as churn?

**Business-owner worksheet · ROP-040 · synthetic examples only.** This is one proposal
to challenge, not a definition for any external provider. Work independently before
opening the answer key. Record decisions in the approved private review system, never
in this document, the CLI or GitHub. No subscriber records are needed.

## The question to decide

At the close of **23 September 2026**, which paid subscribers due to expire on
**30 September** will have no qualifying renewal by the close of **30 October**? Would that
leave time for the intended business decision? This question does not authorize outreach.

| Clock | Day relative to expiry E | Exercise value |
|---|---|---|
| Prediction cutoff C | −7 | 23 September, close of business day |
| Scheduled expiry E | 0 | 30 September |
| Last qualifying day G | +30 | 30 October, inclusive |
| Evaluation freeze F | +34 unless stated | 3 November, inclusive |

Use one calendar and end-of-day knowledge throughout. In this exercise, the intervals
`[E, G]` and `[C, C+30]` are **different**: the first ends 37 days after the decision,
not 30. A real agreement must fix the timezone, decision instant, posting order, coverage
and correction guarantees. If same-day order matters and cannot be proved, stop.

## Rules to challenge

1. **At C**, take the latest revision of each entitlement visible by C, then test the
   effective date. The candidate grain is one subscriber × prediction cutoff, tied to
   one scheduled expiry. Require a unique paid plan effective **before** C for this
   expiry, not void and not already secured for the next term. No known plan, trial or
   secured term: exclude. Competing live plans: eligibility unresolved. Never infer the
   answer from later activity or payment. Preserve the exact eligibility set for follow-up.
2. **At F**, separately resolve the latest visible revision of each outcome. Ignore
   later information, not earlier revisions needed to explain a change. Count at least
   one settled payment or paid reinstatement linked to this opportunity and effective
   on days **0 through +30 inclusive**. A voided payment no longer counts; a distinct
   valid payment can still count. A payment for another term, a failure or a request to
   stop auto-renewal does not cancel a settlement. A return after +30 is a new question.
3. **Require evidence for both classes.** Wait for grace to close, independent evidence
   of initial outcome coverage through G and a revision log complete through F. Record
   when coverage was first confirmed, not merely the day it covers. Later corrections
   can amend previously covered days. The label day for this version is the latest of
   G, that confirmation and the last visible revision of each potentially qualifying
   or ambiguous payment, including one moved out of grace or ruled unrelated. A later
   correction may require a new version and eligibility for training must be rechecked.
4. **Do not guess.** Unknown or contradictory first-usable times block the affected
   determination. Missing or short controls, an immature window or an incomplete log
   mean pending. If eligibility is known and controls are sufficient, unresolved links,
   disputes, unpaired reversals and early settlements not covered by the plan rule are
   ambiguous. Escalate to the business owner. No binary answer or label day for any of
   these cases. Do not assume a missing row proves non-renewal.

For each case record **eligibility** (`yes`, `no`, `unresolved`), **result**, **label day**
if one exists, and **why**. Then record whether you would keep or replace the proposed
rule. A **positive** means churn (`1`, no qualifying renewal). A **negative** means
renewed (`0`). The other results are `excluded`, `ambiguous`, `blocked` and `pending`.
An eligible subscriber can have no defensible label. Example private worksheet fields:

```text
Case | eligible at C? | result at F | label day or none | evidence used | rule change?
```

## Cases

Each row stands alone. Unless overridden, one paid plan for E took effect and was known
on day −20. No other events occurred. Outcomes refer to that opportunity, first visible on
their effective day unless stated. Coverage through +30 was first confirmed on +30, and
the revision log is complete through +34. A correction replaces an earlier version of the
same fact, not a new transaction. All dates below are relative to E.

### P. Who was at risk?

| Case | Change to the default facts |
|---|---|
| P1 | The plan was first available on −7. |
| P2 | The plan was first available on −6. |
| P3 | The plan took effect and was available on −7. |
| P4 | The only plan was a trial. |
| P5 | The entitlement already secured the next term on −20. |
| P6 | Two distinct live plans cover the same opportunity. |
| P7 | As P6, but a correction voiding the second plan was known on −7. |
| P8 | As P6, but the same correction was known on −6. |
| P9 | The plan's effective date is known. Its first usable date is not. |

### R. What counts as renewal?

| Case | Outcome history |
|---|---|
| R1 | No payment, cancellation or reinstatement. |
| R2 | Settled on day 0. |
| R3 | Settled on +30. |
| R4 | Settled on +31 only. |
| R5 | Requested that automatic renewal stop on −2. No payment followed. |
| R6 | Same request as R5, then a paid reinstatement for the same opportunity on +7. |
| R7 | One charge failed on +3. |
| R8 | Payment on +3 explicitly belongs to a different expiry. |
| R9 | An early settlement on −1 references this term. No agreed early-settlement rule. |

### V. Which version is defensible?

| Case | Outcome history |
|---|---|
| V1 | Settled on +5. Full reversal of that payment first visible on +32. |
| V2 | As V1, plus a distinct, still valid settlement on +12. |
| V3 | As V1, but the reversal first became visible on +35. |
| V4 | A late posting for +30 first became visible on +33. |
| V5 | A +5 settlement was corrected to +31. The correction was known on +34. |
| V6 | A +31 settlement was corrected to +30. The correction was known on +34. |
| V7 | Payment on +3 cannot be linked reliably to an opportunity. |
| V8 | The +5 settlement was disputed on +32. Resolution is unknown. |
| V9 | The payment was effective on +5. Its first usable date is unknown. |

### T. Was there enough time and evidence?

| Case | Change to the default clocks or controls |
|---|---|
| T1 | Freeze on +29. |
| T2 | No independent outcome coverage report. |
| T3 | Coverage through +29 only, confirmed on +29. |
| T4 | Coverage through +30 was first confirmed on +32. |
| T5 | Coverage through +30 was first confirmed on +35. |
| T6 | The revision log stops on +33. |
| T7 | Settlement on +5. No independent outcome coverage report. |
| T8 | Settlement effective on +30 and confirmation of coverage through +30 both first visible on +34. |
| T9 | Settlement, end of grace, coverage confirmation, end of revision log and freeze all fall on +30. |

## Reconcile before signing

- Count candidate opportunities = excluded + eligibility unresolved + eligible. Within
  eligible, count churn + renewed + pending + ambiguous + blocked. Do not count either
  kind of unknown twice. Preserve the at-risk count even if outcomes are unavailable.
- For an authorized study only, report `churn / (churn + renewed)` **among resolved
  mature cases** and report resolved coverage over all eligible cases beside it. An
  empty denominator is unavailable, not zero. Show reasons for exclusions and missing
  outcomes by cohort; predefine minimum support and coverage. Systematic gaps can bias
  this conditional rate. Stop performance claims if evidence is unreliable. These
  deliberately selected exercises are not a sample for estimating a rate.
- Decide explicitly how to handle early settlement, trials, prepaid terms, cancellation
  effective immediately versus end-of-term, partial refunds, chargebacks after freeze,
  overlapping products, migration and unpaid reinstatement. Record counterexamples and
  changes to denominators. If the source cannot distinguish a required state, do not
  force it into a binary label.
- Independently calculate whether the prior month's outcome could be known by the next
  prediction if each prediction moves **seven days earlier** but grace still ends 30
  days after expiry. Use month-end expiries June through September 2026 and a
  final freeze of 3 November. Do not borrow labels from the future.

Only after both reviews, compare with the [exercise results](evidence/ROP-040_2026-12-29.md)
and the fixed calculation `python -I -S scripts/rehearse_renewals.py`. Differences call
for adjudication, not automatic acceptance of the script. Follow the [source decision
procedure](SOURCE_READINESS.md#sign-off-and-public-response) for the human decision.
