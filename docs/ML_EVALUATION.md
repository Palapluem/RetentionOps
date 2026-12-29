# Synthetic model selection and evaluation protocol

Observation: one generated customer at one monthly cutoff. Feature allowlist contains only
the five numeric behavioral/plan fields in `data.FEATURES`. IDs, cutoff, label and label
availability never enter the feature matrix. `all` uses simulated snapshots; `events`
derives values from simulated raw events under docs/EVENT_CONTRACT.md. Neither is real
customer evidence. Late renewal corrections advance label availability and are subject
to the same cross-cohort label embargo; a label is available no earlier than cutoff +30d.

| Partition | Cutoff | Earliest mature date | Inclusive deadline | Role |
|---|---|---|---|---|
| Train | 2026-06-30 | 2026-07-30 | 2026-07-31 | Fit candidates and constant prior with July |
| Train | 2026-07-31 | 2026-08-30 | 2026-08-31 | Fit candidates and constant prior with June |
| Validation | 2026-08-31 | 2026-09-30 | 2026-09-30 | Select by average precision |
| Test | 2026-09-30 | 2026-10-30 | Evaluation freeze | Evaluate the frozen selection and references once |

The [proposed business exercise](RENEWAL_REVIEW.md) moves prediction seven days before
expiry. With grace unchanged, maturity would then be **37 days from prediction**. Even
without late corrections the first three cohorts would miss the next prediction deadlines
by [6, 6 and 7 days](evidence/ROP-040_2026-12-29.md#calendar-check). Do not reuse this
split for that proposal. The simulation and training protocol here are unchanged.

Labels must be available by the **next monthly cutoff**, including within train. The freeze
(default 2026-11-03) is also an upper bound for every row. A June correction learned on
1 August is too late even if the latest label in the combined training partition is unchanged.
[Input shifts](EVENT_CONTRACT.md#input-monitoring-event-input-drift-v1) compare months using
cutoff-known features. [Changes after cutoff](EVENT_CONTRACT.md#changes-after-cutoff-event-input-revisions-v1)
compare two knowledge dates for the same windows. Never replace historical features with
freeze counts or use either report for tuning, selection or automatic refitting. Before
fitting, reject duplicate customer/cutoff keys and require both classes at every monthly cutoff,
including June and July separately. Older releases retain their original training protocol. Repeated customer overlap is recorded;
this is an out-of-time test, not a cold-start/unseen-customer evaluation.

Logistic Regression uses train-only StandardScaler, fixed C=1, max_iter=500 and the run seed.
Protocol `temporal-v3-histogram-selection` compares three scikit-learn
[`HistGradientBoostingClassifier`](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.HistGradientBoostingClassifier.html)
configurations, with log loss and a fixed seed. In order, `(max_leaf_nodes, max_depth,
learning_rate, max_iter, min_samples_leaf)` are `(3, 2, .05, 80, 20)`, `(7, 3, .05, 100, 20)`
and `(7, 3, .03, 160, 40)`. Disable early stopping so increasing the cohort size cannot
introduce a random validation split. Limit OpenMP to one thread during fitting and scoring.
Preprocessing and all candidate fits use train only. Validation average precision selects
the model family and, when applicable, the histogram row. Exact ties keep Logistic Regression,
then the earlier grid row. There is no test-based selection and no train+validation refit.
`DummyClassifier(strategy="prior")` predicts the train positive rate as a constant reference.
Do not interpret its top-k ties as evidence of useful ranking.

Validation records average precision for Logistic Regression, each histogram candidate and
the constant-prior reference; full validation diagnostics are also retained. After selection
is frozen, test reports the selected model plus reference models not already represented by
that selection: constant-prior always, and Logistic Regression when a tree ensemble wins.
Unselected tree candidates are not evaluated on test. Metrics are average precision, ROC-AUC, log
loss, Brier, precision/recall at top 10%, positive count/rate and five calibration bins.
Before evaluation, check that both binary classes are present and the probability vector
aligns with the labels and contains only finite values in [0, 1]. Training sorts observations
by customer ID and cutoff before splitting. Top-k uses `ceil(0.1 × n)` and stable ties, so
an input permutation cannot change which equal scores enter the queue.
The UI shows captured churners over all test churners for recall and over all top-k rows
for precision. The review set spans all risk bands. Brier is mean squared probability
error. Empty calibration bins are omitted;
counts must reconcile to cohort size. The publication check recomputes holdout Brier from
the scored rows and labels during the ranking scan (relative tolerance `1e-10`, absolute
`1e-12`). This also checks legacy scores, but equal aggregate errors cannot prove row-level
integrity. Only newer releases have a publication digest.
Average precision is the non-interpolated precision–recall summary defined by
[scikit-learn](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.average_precision_score.html),
not trapezoidal PR area. Temporal ordering follows the principle described in the
[time-series validation reference](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html);
we split explicit calendar cohorts instead of applying row-wise TimeSeriesSplit.

The capacity chart is a descriptive view of the same frozen ranking, not a threshold
optimizer. At each 5% step it counts mature churners in the rounded-up prefix. The expected
recall under uniform random selection is `reviewed / test rows`, using the actual integer
size. It does not require rerunning the model or sampling a new baseline. The 10% point must
agree with the stored top-k evaluation; the 100% point must include all test positives.
Do not use these points to tune a model, promise campaign impact or select a live policy.

Model identity hashes dataset, implementation source, feature schema, all candidate and
selected configurations, Python and relevant package versions (including threadpoolctl), seed and
freeze date. The immutable manifest records each validation candidate/AP, the selected family
and parameters, selected-model test metrics, model checksum, training timestamp, cohort counts,
overlap, source rights and limitations. The existing transactional SQLite publisher stores
only the selected model's test-cohort scores. Training timestamp is retained on replay; a
changed identity creates another immutable version. The manifest is the local experiment
record for this bounded workflow; MLflow is not part of this slice.

These metrics are synthetic smoke measurements. They do not establish prospective quality,
production calibration, KKBox performance or campaign uplift. Cloud batch scoring, BigQuery
MERGE, Cloud Run jobs, remote artifact registry, calibration tuning and real-data promotion
remain gated by [source rights and business review](SOURCE_READINESS.md) and separate
[cloud approval](https://github.com/Palapluem/RetentionOps/issues/2). See [model card](MODEL_CARD.md)
and the [paired candidate evaluation](evidence/ROP-030_2026-12-26.md). Historical v2
[LightGBM results](evidence/ML_LIGHTGBM_2026-11-04.md) describe the prior trainer. V1 and
v2 retain their original verification rules. Restoring a verified release reads its
materialized scores; training again on v3 always creates a different identity from v2.

## Offline ensemble comparison

The [ROP-031 study](evidence/ROP-031_2026-12-26.md) does not add a candidate to v3.
It compares four predeclared policies: current v3, standalone Logistic Regression, a fixed
weighted vote and a gate that selects the vote only if its validation AP strictly exceeds
Logistic Regression's. The fixed vote averages class probabilities, not ranks, logits or
predicted labels: `0.75 × LR + 0.25 × hgb_001`. These weights were fixed before measuring.
The LR and fixed-vote policies each have their own frozen test evaluation. The gate uses
the corresponding result after deciding on validation; the v3 arm still evaluates only its
normal winner and references. No extra tree receives an individual test score.

The comparison uses temporary synthetic roots only. It cannot publish a winner. Do not use
the observed September scores to change weights, retry particular seeds, pick a capacity or
promote the strongest-looking reference. A future proposal requires fresh evaluation data.

## Offline event history comparison

[ROP-032](evidence/ROP-032_2026-12-26.md) asks whether a longer activity history helps
without adding a model. For each eligible customer and cutoff, resolve revisions available
by that cutoff. Count distinct non-deleted activity dates in `[max(plan start, cutoff − 90 days),
cutoff)` and divide by the number of calendar days in that interval, including inactive days.
Replace the 30-day count in a separate numeric matrix only. This ratio is not a value for
`Snapshot.active_days_30d`. The other four fields and labels come from the existing event path.

LR90 is the sole challenger. Compare it with unchanged v3 and the same LR on the 30-day
count. The 3:1 probability votes on each matrix are diagnostics, not candidates for selection.
Only v3 uses August to select a model. Report September performance on fresh paired seeds
at fixed capacities. See [issue #57](https://github.com/Palapluem/RetentionOps/issues/57)
for the thresholds. Passing warrants an integration review, not a change to the trainer,
feature contract, score publication or review queue. Snapshot inputs lack daily history.

[ROP-033](evidence/ROP-033_2026-12-26.md) blocks that integration. The offline
`active_day_share_90d_v1` calculation records exposed days, active days, latest input
availability and how many logical inputs were revised. A known revision moving a previously
eligible date out of the window still counts as evidence. This is a study identifier, not a
new persisted feature or model version.

The stress test fits each policy once per seed and changes only September evidence and
outcomes. Both masked scenarios must produce identical score vectors. The signed calibration
gap is mean predicted probability minus observed prevalence; it does not assess individual
calibration bins. Compare models **within** a scenario. The disengagement scenario changes
prevalence, so its absolute AP cannot establish improvement over the control.

[ROP-034](evidence/ROP-034_2026-12-27.md) uses the same gates on a separate panel of 20
seeds. Its fixed LR replaces the count with 7/30/90-day shares, the change vs the preceding
23 days, and capped inactivity. Payment failures, tenure, fee and auto-renew remain. No
outcome, key, receipt, revision count or availability enters the nine columns. The study
requires exposure before the final week; it does not impute a missing previous rate. It
failed the control comparison with LR30 and both disengagement comparisons. Do not promote
this challenger, LR90 or an alternative selected from these September results.

## Explaining a published score

`interventional-probability-shap-v1` applies to the **selected five-input model**, including
the fitted scaler for LR. Sort training observations by customer and cutoff. Sample up to
eight without replacement via `default_rng(31034)` before explaining the scored cohort.
No test row or validation row is a reference. For a subset S, `v(S)` is the mean predicted
probability after substituting the subscriber's values for S into each reference row.
Keep all omitted fields from the same row. For each feature j, sum
`[v(S ∪ {j}) − v(S)] / [5 × choose(4, |S|)]` over subsets without j.

This enumerates 32 coalitions in batches of at most 128 observations. It is exact for this
small empirical background, not a population estimate. Reference choice matters and hybrid
rows can be implausible when inputs are correlated. `v(∅)` is the baseline, not the cohort
churn rate. Its sum with the signed effects must reproduce the score within `1e-10` absolute
error. Mean absolute values describe magnitude, not direction or causal leverage.

`identity.config.explanation` binds method, reference size, baseline and an ordered digest
of customer/cutoff/contribution rows in `FEATURES` order. Stored values are probabilities;
the UI multiplies differences by 100 for percentage points. No model is loaded on read.
