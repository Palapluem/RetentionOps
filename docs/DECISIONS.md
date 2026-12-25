# Engineering decisions

| Date (Bangkok) | Decision | Reason and trade-off |
|---|---|---|
| 2026-11-03 | Preserve existing GitHub main/history; import by feature branch | Only README tracked upstream; init/fetch safely alongside local kit; no file overwritten |
| 2026-11-03 | Exclude original Execution Kit from Git and Docker | Explicit owner constraint; reviewed content may be rewritten into actual project paths |
| 2026-11-03 | Python 3.11 baseline on macOS arm64 | Installed and compatible; pin dependencies rather than assume other Python versions work |
| 2026-11-03 | Local synthetic snapshots before external data | Works without credentials; cannot prove real subscription label or event-level feature correctness |
| 2026-11-03 | Split June/July, August, September with label embargo | Replaces starter train/test-only protocol; no preprocessing leakage or validation-as-test claim |
| 2026-11-03 | Start with fixed Logistic Regression and constant-prior baseline | Interpretable first baseline; extended by the ROP-011 candidate comparison on 2026-11-04 |
| 2026-11-03 | Content-addressed sources and immutable model directories | Replay and audit; code/config/dependency changes create versions; single writer per local root |
| 2026-11-03 | SQLite atomic active-release publication | Small credential-free demo, last good result on failure; unsuitable as the final analytical warehouse |
| 2026-11-03 | Read-only local FastAPI with typed Pydantic contracts | Bounded serving and explicit errors; production auth remains a separate release gate |
| 2026-11-03 | API-backed smoke HTML before Next.js product UI | Verifies the vertical slice early; not a substitute for the planned product frontend |
| 2026-11-03 | Target GCS/BigQuery/Cloud Run/Scheduler with OIDC | Managed batch architecture; no resource creation before account/region/budget/IAM approval |
| 2026-11-03 | Keep shared Python under src until service boundaries exist | Avoid empty monorepo scaffolding; move entrypoints into apps/services when independently operated |
| 2026-11-03 | Latest known contiguous event revisions before right-exclusive windows | Prevent obsolete revisions reappearing after corrections; day-grain synthetic semantics are explicit |
| 2026-11-03 | Atomic features, scores, active pointer and successful job state | Reconcile keys as well as counts; failed attempts are recorded without replacing the prior result |
| 2026-11-03 | One workspace read transaction; model-pinned customer details | Avoid cross-request mixed releases while keeping bounded paginated views |
| 2026-11-03 | Next.js 16 / React 19 / Node 24+ and a server-only fixed proxy | Real analyst workflows without browser backend credentials; cloud service authentication remains a gate |
| 2026-11-03 | Biome plus a small fail-closed OpenAPI schema type exporter | Remove dev-tool dependency chain affected by [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249); 0 known npm advisories after replacement, no unsafe major overrides; supported schema subset is tested |
| 2026-11-04 | Add GCS/BigQuery as an explicit optional writer over validated synthetic releases | Require pre-existing private/versioned resources, co-location, partition-pruned bounded reconciliation and fake-client tests; no GCP result is claimed |
| 2026-11-04 | Select the model and bounded LightGBM parameters by validation AP; keep the experiment in the immutable local manifest | Avoid test leakage and an extra tracking service; publish only the selected model's test scores through the existing SQLite transaction; cloud scoring remains gated by ROP-002 |
| 2026-11-07 | Integrate workspace reads with the selected model and immutable feature/score replay | Keep metrics, details and lineage aligned for Logistic Regression and LightGBM; record source/model attempts and preserve the prior release on failure; tracked in [the system integration issue](https://github.com/Palapluem/RetentionOps/issues/16) |
| 2026-11-07 | Make System the web entry view and inspect local state independently of a successful publication | Expose empty/unavailable states and actual attempts; verify model bytes by checksum without deserialization; identify simulated labels, unconnected cloud and unconfigured authentication |
| 2026-11-07 | Encode risk search, filters and pagination in the URL | Preserve review state across refresh, shared links and browser history while retaining bounded API filters |
| 2026-11-07 | Record source generation/intake completion after output or validation | Keep filesystem and run-history commit boundaries explicit; source rows count event revisions, model rows count scored customers, and model success remains atomic with publication |
| 2026-11-07 | Use liveness checks to start the local API and web without a publication | Compose checks `/health` and same-origin System status so empty/first-failed state remains visible; `/ready` independently gates score readiness |
| 2026-11-04 | Add GCS/BigQuery as an explicit optional writer over validated synthetic releases | Require pre-existing private/versioned resources, co-location, partition-pruned bounded reconciliation and fake-client tests; no GCP result is claimed |
| 2026-11-08 | Fail closed on source-freeze, output collision and score-cutoff inconsistencies | Require completeness through evaluation freeze; protect immutable outputs and verify every score belongs to its manifest cutoff before serving |
| 2026-12-13 | Verify persisted release facts before activation and on each read | Keep readiness, serving and System aligned. Bind new model identities to per-cutoff counts and saved evaluation, and retain compatibility with older releases that have the required features and lineage. |
| 2026-12-25 | Bind ordered feature and score rows plus the model checksum to new identities; require this evidence for CLI restore | Aggregate reconciliation missed in-range edits. Keep legacy reads explicit, recheck the target under the writer lock and commit restore success with the pointer. The extra scan is measured at local demo scale in [ROP-018](evidence/ROP-018_2026-12-25.md). |
| 2026-12-25 | Recheck the active publication after local inference and map next-step IDs to fixed in-page links | A stale browser and an old inference response can match each other after a restore. A second short read detects a changed or invalid publication without blocking the writer during inference. [ROP-019 drill](evidence/ROP-019_2026-12-25.md). |
| 2026-12-25 | Separate serving and training images using one hash-checked wheel set | The API only reads published scores. Excluding training libraries from the serving image reduces exposure; the full lock audit remains blocking under [#27](https://github.com/Palapluem/RetentionOps/issues/27). |
| 2026-12-25 | Use a fixed ranked prefix for historical review, then filter and paginate | A band or filtered top-k changes the population behind recall. Use one deterministic order, verify the 10% and 100% points and require the chart's model version for queue reads. A stale ranking fails with 409; an open detail stays pinned. The extra ranked scan is measured only at local scale in [ROP-020](evidence/ROP-020_2026-12-25.md). |
| 2026-12-25 | Count unfinished attempts over all history separately from the latest ten | An abrupt stop can disappear behind ten successes. Report a count and one deterministic oldest reference in the same read transaction. Never infer liveness. Reads that only need verified scores avoid the history scan. [ROP-021 drill](evidence/ROP-021_2026-12-25.md). |

Revisit a decision when measured evidence changes its assumptions. Record that evidence and
the relevant issue/PR; do not silently expand infrastructure or label semantics.
