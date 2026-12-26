# Active risk register

| Risk | Current evidence/status | Mitigation / next action |
|---|---|---|
| KKBox access/cloud-use rights unknown | Blocked; official rule text not readable in unauthenticated inspection | Manual authenticated terms review; synthetic-only in the meantime |
| Cloud account/project/budget/IAM unknown | No GCP account; gcloud/bq absent. Optional adapter has fake-client tests only | Complete issue #2, review resource/budget/cleanup plan and approve before any real GCP execution |
| Feature/label leakage | Strict snapshot metadata and temporal negative tests implemented | Add event-derived features with independent cutoff/correction fixtures |
| Snapshot realism | Synthetic feature values and labels only | Do not report real-world/KKBox accuracy or prospective production quality |
| Mixed or silently changed results | New local publications verify exact score and feature rows. Cloud writes use create-only GCS objects and reconcile BigQuery fields, hashes, keys and lineage. Fake-client only. | Restore only a verified local release. Preserve a damaged store; no real GCP transaction/recovery claim. |
| Training dependency advisory | [CVE-2026-92786](https://github.com/advisories/GHSA-fhjh-xqqj-cjf5) affects LightGBM 4.7.0; no patched release listed on Dec 26 | Do not accept model files or request contributions. Build the API from its independent hash lock and audit the installed environment. Keep the training audit blocking under [#27](https://github.com/Palapluem/RetentionOps/issues/27). |
| Python environment drift | A clean dependency audit can still include packages absent from the lock. | Compare installed names and versions, verify wheel hashes during install and retain strict audits. [Inventory drill](evidence/ROP-029_2026-12-26.md). |
| Duplicate replay/source correction | Local content-addressed releases; adapter checks generation preconditions and deterministic load IDs | Preserve previous versions; compare exact source rows, hashes and correction lineage. Fakes do not verify real IAM or cloud outcomes. |
| Public exposure/PII | Local loopback; fixed synthetic contract. Adapter accepts synthetic source only. | Keep buckets private, enforce Public Access Prevention and require a separate rights/privacy review before real data. |
| Wrong review group after filtering or restore | Fixed ranked prefix, active version check and 409; details remain pinned. | Keep queue membership before filters. [ROP-020](evidence/ROP-020_2026-12-25.md). |
| Unfinished local attempt | SIGKILL can leave running state beyond the ten newest. Summary is not proof of liveness. | Check the process before retrying; no lease/heartbeat or automatic cleanup. [ROP-021](evidence/ROP-021_2026-12-25.md). |
| Inferring outcomes from small groups | Cumulative synthetic counts can disclose group outcomes. | No real data and no curve in AI input; privacy review is mandatory before changing the boundary. |
| Cost growth | No cloud resources used; adapter requires byte caps and existing co-located targets. | Complete #2 plan/approval before a real call. Adapter fakes are not cost or deployment evidence. |
| Repo governance | Admin permission verified; main initially unprotected | PR/CI workflow first; human review and branch-rule/board follow-up |
| Local scale | Logical IDs, largest customer history and training rows consume memory. Interleaved inputs need temporary disk. Each app admits 16 verification requests including the active scan. | Keep one writer, [check staging space](evidence/ROP-027_2026-12-26.md) and [handle overload](OPERATIONS.md#concurrent-workspace-reads). The wait limit does not stop a running scan. |
| Interrupted local job | Uncatchable termination can leave the last recorded state as running | Inspect the process before replay; design and test a lease/heartbeat before automated reconciliation |
| Local AI privacy and stale evidence | A restore during inference can leave both the browser and the reply on the old version | Restrict input to aggregates and transport to loopback without redirects. Validate IDs, recheck the publication after inference and compare the reply with the displayed release. Refresh after later changes. [Drill](evidence/ROP-019_2026-12-25.md) |
| Release overclaim | Cloud/UI/real-data gates incomplete | No v0.1.0 tag until release checklist has direct evidence |
