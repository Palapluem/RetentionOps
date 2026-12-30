# Analyst workspace: from capacity to a review queue

Start with a constraint: **how many subscribers can the team review?** The chart shows how
many historical churners fall within that many high scores. The action beside it opens the
same group. Neither the ranking nor the simulated outcomes measure the effect of contacting
anyone. [Rendered views and release-switch drill](evidence/ROP-020_2026-12-25.md).

## Five views, one investigation

| View | What to do | What to check |
|---|---|---|
| System `/` or `/system` | Set review capacity, then open the queue | Cutoff, historical recall and precision, expected random capture, eligible and churned counts. Follow the release link to checksums and pipeline history. |
| Overview `/overview` | Compare the top 10% with the whole scored cohort | A risk band is a probability range. It need not contain the same people as a ranked percentage. The five highest scores open individual reviews. |
| Risk explorer `/risk` | Search, filter, page and step between subscribers | The group size stays fixed. The match count changes. Compare observed activity, payments, plan and availability dates, not invented explanations. |
| Cohorts `/cohorts` | Select a cutoff to compare it with the previous mature cohort | The selected bar and table row move together. The change is in percentage points, computed from unrounded rates. Each cutoff has its own denominator. |
| Data & model `/status` | Trace the source and selected model | Inspect the feature origin, watermark, validation evidence, source identifiers and recorded attempts. |

## Why the screen changed

The earlier [System entry](evidence/rop-019-review.png) prioritized release metadata. A reader
could see recall, but could not open the group behind it. The [new entry](evidence/rop-020-review.png)
keeps the cutoff and verification result above the chart. Problems appear before the chart.
The normal case leaves more space for the ranking, the cohort table and one primary action.

- [Linear's interface redesign](https://linear.app/now/how-we-redesigned-the-linear-ui) informed
  the compact navigation and quieter header. The five destinations remain visible on a phone.
- [Tableau's dashboard guidance](https://help.tableau.com/current/pro/desktop/en-us/dashboards_best_practices.htm)
  informed the placement of the main comparison and its action together, ahead of diagnostics.
- [Datawrapper on color](https://www.datawrapper.de/blog/10-ways-to-use-fewer-colors-in-your-data-visualizations)
  informed the solid blue ranking and dashed gray reference. Text and line style distinguish
  them without relying on color. Neither curve is a projected retention gain.
- [Carbon's data tables](https://carbondesignsystem.com/components/data-table/usage/) and
  [GOV.UK's table patterns](https://design-system.service.gov.uk/components/table/) informed
  the filter placement, row headers and numeric alignment. Public Sans uses tabular figures.
  On phones, observed inputs sit under each subscriber ID. Wide cohort tables keep the date
  visible as the user scrolls to the right. Focus the table and use the arrow keys.

The app bundles Public Sans and Lucide locally. The standalone build includes their notices
under `/licenses/public-sans.txt` and `/licenses/lucide.txt`. No external font, chart,
analytics or hosted inference service is required.

## Interaction contract

- Use the slider or arrow keys to set 5–100% in five-point steps. Home and End select the
  limits. The URL stores the choice as `depth`; changing it does not fetch more data or run
  inference. Reloading the chart uses the then-active release. Its **review link**, in contrast,
  records both `top_pct` and the full `model_version`.
- The plotted x-coordinate and random reference use actual reviewed rows / test rows after
  rounding up. Recall divides captured churners by all churners. Precision divides the same
  count by reviewed rows. The fixed 10% evaluation below the chart does not change.
- Applying filters starts on page one. Clear removes filters without leaving the queue.
  Show all subscribers drops the size limit but retains the release check. The main Risk
  navigation link opens the current unrestricted ranking. High means ≥40%, watch 20% to
  below 40%, lower below 20%. These are triage bands, not campaign thresholds.
- Page changes move focus to the first new subscriber. Enter opens the review. Previous and
  Next stay on the displayed page; Escape returns focus to the last selected subscriber.
  The browser cancels superseded requests and checks the returned ID, release, source,
  cutoff and probability. Individual outcomes are absent from the list and detail contracts.
- A stale queue must show a recovery link and no scores. A detail already opened from a
  verified ranking can continue to read **that version** after a switch. See the
  [operator procedure](OPERATIONS.md#inspect-a-review-link-after-a-release-change).

## Campaign simulator

In **Overview**, choose a ranked contact group from 5% through 100%. Arrow keys change
one step. Expand the table to compare all groups without reading a chart. The link uses the
same ranked prefix and version as System. It does not place an order or send messages.

For one month in simulated units, let `p` be a churn probability and `f` a monthly fee.
The assumptions are constant across subscribers: prevention share `r` among those who
would otherwise churn, gross margin `m`, contact cost `c` and fixed cost `F`.

- Exposure = `Σ(p × f)`, not `mean(p) × Σf`. Expected retained count = `r × Σp`.
- Spend = `F + c × contacts`. Every contact incurs cost. Retained margin = `r × m × exposure`.
- Net = retained margin − spend. ROI = net / spend, undefined at zero spend.
- Break-even prevention share = spend / (margin × exposure). Zero spend needs no prevention.
  Positive spend with zero available margin or a required share above 100% is unreachable.

Inputs allow up to two decimals: 0–100% for rates, 0–10,000 per contact and 0–1,000,000
fixed. Invalid inputs hide results. Calculations use unrounded values. Changes stay in the
browser, not in the URL, model, published rows or AI payload. These are assumptions, not
estimated treatment effects. Holdout churn counts are never substituted for uplift.

**Data & model** shows average absolute SHAP in percentage points. **Risk explorer**
shows signed changes from the training reference for one subscriber. Compare the values
with the observed inputs below them. Neither view establishes what would happen if a
customer changed that feature. Missing historical explanations are not reconstructed.

## Input shifts

A [System warning](evidence/rop-037-system.png) can refer to the published inputs while a
separate notice reports a failed attempt. **Compare input distributions** opens the published
version at **Data & model → Input shifts**. If the version has changed, the API returns 409
and the page asks you to check System again. The ordinary `/status` link opens the current version.

Read [the comparison](evidence/rop-037-shifts.png) across each row. Eligible rows compare
with the average training month. Input distances compare with all eligible training rows.
A marker and **Review** text identify the threshold without relying on color. **Compare
ranges** starts on the first flagged input when one exists. Switch inputs to see counts and
shares for each bin. Focus the table with Tab and scroll with arrow keys on a [phone](evidence/rop-037-mobile.png).
Missing evidence, too few rows and failed reconciliation are separate states. The UI checks
cutoffs, support, totals, fixed edges, distances and decisions against the generated policy.
No request for inference follows a change of input. [What to investigate](OPERATIONS.md#investigate-input-shifts).

## Changes after cutoff

[System](evidence/rop-038-system.png) lists the cutoffs where later records changed a
subscriber's activity or payment count. **Review changes after cutoff** opens that exact
release and focuses the panel. A stale link returns 409 rather than showing a newer report.

The [comparison](evidence/rop-038-counts.png) opens on the latest affected month. Choose
another date with Tab and Enter. **At cutoff** sums the counts used by the model. **At
freeze** counts the same historical windows with later records. Read the units and affected
rows under **Increases** and **Decreases** even when the totals match. The [phone view](evidence/rop-038-mobile.png)
keeps both columns together. Changing dates uses the existing response.

When all four months show zero changes, expand **Compare totals**. Older event releases
state that no comparison exists. Snapshot runs omit the panel. Inconsistent evidence shows
an alert instead of the table. [How to investigate](OPERATIONS.md#investigate-changes-after-cutoff).

## Data Quality Center

When the newest check needs attention, **System** shows **Review this delivery**.
The link checks `quality_run` against the latest observation on read. If another check arrived or the log cannot be verified, reopen System instead
of applying the old warning to the next delivery. **Published model evidence** checks the
active `model_version` separately. A failed intake has a pipeline run ID of its own.

Select a [recorded observation](evidence/rop-039b-hold.png) to compare expected coverage,
deadline, receipt and observation dates. Entries are in recording order, not a schedule
or a list of all unresolved cases. No observation means unknown. An explicit absence is
not a count of zero events. A [timely transfer can fail](evidence/rop-039b-reject.png).
Use **Observation references** for the exact source release, policy and run. On a
[small screen](evidence/rop-039b-mobile.png), Tab moves from the selector to the feed
table and disclosure. Changes use the existing response. No check runs from the browser.

## Trace the published queue

In System, choose a capacity, then read [Published queue](evidence/rop-041-trace.png).
Each month starts with the same export population. An exclusion means no qualifying
subscription was known at that cutoff, not churn. The last label can arrive on the
inclusive deadline. Only the shaded **test** row supplies scores. On [narrow screens](evidence/rop-041-mobile.png)
each month lists its own numbers and dates. Expand **Feature release and local file check**
for exact references and the operator command. The browser never reads these files.

- **Pin this queue** shares the active model and capacity. **Open top …** opens Risk for
  that model. The capacity is `depth` on System, `top_pct` in Risk. Without a depth the
  default is 10%. A pinned depth must be one canonical multiple of five from 5 to 100.
- **Trace this queue** moves focus from the selected observation to those months. A
  [different raw release](evidence/rop-041-other.png) may share a normalized full receipt.
  Compare the release, freeze and receipt separately. A [hold](evidence/rop-041-held.png)
  still needs a feed owner even when all three match.
- **Pin queue and observation** is available only for the latest verified observation and
  a verified event trace. Share the resulting URL. Changing the history selector is local;
  it cannot turn an earlier observation into the latest. Risk keeps the model pin, not a
  live watch on delivery status. Reopen the combined link before making a decision.
- **Check the queue handoff** means stop. Reopen System, compare both references and
  choose a new link deliberately. No automatic replacement. A missing trace on an older
  release is different from zero exclusions. A contradictory trace cannot be shared; the
  chart remains available only if its own ranked counts reconcile.

[Practice the handoff](HANDOFF_UAT.md) without contacting a subscriber.

## Evidence and exceptions

System uses its own read so it can show a failed first attempt without any active model.
An invalid publication hides the metrics. A later failed attempt does not suppress a valid
prior release. A missing model file is a separate warning: stored scores can remain readable
when the model is not eligible for restore. `running` is a recorded state, not a heartbeat.
Source attempts count event revisions; model attempts count scored subscribers. Cloud and
authentication remain unconfigured. Snapshot runs have no event watermark.

A [failed replay](evidence/rop-035-attempt.png) and a [matched active release](evidence/rop-035-matched.png)
can appear together. Follow **View attempts** and match the short run ID. The latest failed
comparison opens automatically; earlier comparisons stay collapsed. On a [phone](evidence/rop-035-mobile.png),
each row keeps the date, counts and suggested check together. In **Data & model**, expand
**Matched activity by cutoff** for the active release's distinct subscriber-days. These
90-day totals overlap. They are not the 30-day means on the Cohorts page. Neither a mismatch
nor a fall in activity establishes a cause. [Recovery steps](OPERATIONS.md#investigate-a-cutoff-difference).

Under **Published data**, expand [All five feeds match the producer export](evidence/rop-036-matched.png)
to compare logical events and revisions. A correction adds a revision, not another logical
event. With no full check recorded, a matched activity panel does not verify payments or
renewals. A [failed source check during replay](evidence/rop-036-attempt.png) names the
affected feeds and any changed activity windows. Two deliveries can share a receipt, so
use the received source ID and run ID to [investigate](OPERATIONS.md#investigate-a-source-mismatch).

**Generate insight** is optional. Ollama receives allowlisted synthetic aggregates, not the
curve, the chosen capacity, or subscriber records. The API constructs the observations from
approved IDs. The browser checks release identity and moves focus to existing evidence for
cohorts, source coverage or average precision. Missing validation evidence is `N/A`.
The dashboard remains usable during inference and on failure. [Native AI drill](evidence/ROP-019_2026-12-25.md).
