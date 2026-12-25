# Active risk register

| Risk | Current evidence/status | Mitigation / next action |
|---|---|---|
| KKBox access/cloud-use rights unknown | Blocked; official rule text not readable in unauthenticated inspection | Manual authenticated terms review; synthetic-only in the meantime |
| Cloud account/project/budget/IAM unknown | gcloud/bq absent at initial inspection | Install tooling when needed, inspect privately, prepare concrete plan before approval |
| Feature/label leakage | Strict snapshot metadata and temporal negative tests implemented | Add event-derived features with independent cutoff/correction fixtures |
| Snapshot realism | Synthetic feature values and labels only | Do not report real-world/KKBox accuracy or prospective production quality |
| Mixed or silently changed results | New publications verify the exact score and feature rows. Legacy reads retain aggregate checks. | Only restore a verified version; preserve a damaged store and rebuild legacy data from a trusted source. Cloud needs equivalent transaction semantics. |
| Training dependency advisory | [CVE-2026-92786](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5) affects LightGBM 4.7.0; no patched release listed on Dec 25 | Never accept model files or request feature contributions. The API image excludes training libraries. Keep the full audit blocking and retest a patched lock under [#27](https://github.com/Palapluem/RetentionOps/issues/27). |
| Duplicate replay/source correction | Content-addressed raw and versioned model identity implemented | Preserve previous versions; validate correction lineage before cloud ingestion |
| Public exposure/PII | Local loopback demo and fixed synthetic schema | Access-controlled production API; no external raw data/public IDs |
| Wrong review group after filtering or restore | A filtered ranking can silently draw new subscribers from below the cutoff. A saved queue can outlive its model. | Fix membership before filters, check the expected active model and stop on 409. Explicitly pinned details are historical. [Drill](evidence/ROP-020_2026-12-25.md) |
| Inferring outcomes from small groups | Differences between cumulative counts can reveal outcomes for small groups. Omitting the row label is not anonymization. | Synthetic-only. Require a separate privacy and disclosure review before any real-data use. Do not send the curve to Ollama. |
| Cost growth | No cloud resources created | Budget alerts, query bounds, instance/job limits and reviewed cleanup plan |
| Repo governance | Admin permission verified; main initially unprotected | PR/CI workflow first; human review and branch-rule/board follow-up |
| Local scale | In-memory CSV and single writer | Introduce Polars/PyArrow/warehouse jobs at measured need; no throughput claims |
| Interrupted local job | Uncatchable termination can leave the last recorded state as running | Inspect the process before replay; design and test a lease/heartbeat before automated reconciliation |
| Local AI privacy and stale evidence | A restore during inference can leave both the browser and the reply on the old version | Restrict input to aggregates and transport to loopback without redirects. Validate IDs, recheck the publication after inference and compare the reply with the displayed release. Refresh after later changes. [Drill](evidence/ROP-019_2026-12-25.md) |
| Release overclaim | Cloud/UI/real-data gates incomplete | No v0.1.0 tag until release checklist has direct evidence |
