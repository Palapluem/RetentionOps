# ROP-030 — Local AI security review, 26 December 2026

**Scope:** the RetentionOps application at `8b1d6a6` and the proposed changes in
[#52](https://github.com/Palapluem/RetentionOps/issues/52). Local synthetic demo only.
No incident or real data disclosure was observed. No hosted inference, external model,
credential inspection, active security testing against other systems or cloud access.

The requested `agent-security` skill was not installed. Of two exact-name marketplace
matches, the defensive [UnitOneAI v1.0.2 checklist](https://github.com/unitoneai/securityskills/blob/70bc259bb01abb3015ad2ad859ad5253cbf0bcab/skills/ai-security/agent-security/SKILL.md)
was read at a pinned revision, not installed. The [marketplace warning](https://skills.sh/unitoneai/securityskills/agent-security/security/agent-trust-hub)
flags external downloads and untrusted content. No linked tooling, external validation code
or commands from that document were run. This is a manual application of its seven review
areas to the application boundary, not an independent scan or certification. The code and
regression checks below are separate from that read-only review. [Package and ML evidence](ROP-030_2026-12-26.md)
covers the training stack; a skill for agent architecture cannot clear a dependency CVE.

## Inventory and trust boundaries

There are **zero autonomous agents**. The optional Ollama model is a stateless selector,
not a tool caller. The tabular trainer is a separate operator-run program. Neither an LLM
agent framework nor inter-agent delegation is present. The external coding assistant,
workstation, Ollama installation, network controls and cloud IAM were not assessed.

```text
analyst click → Next.js (local Host + Origin; discards input)
              → API (fixed action header; independent read-only release check)
              → local daemon status (no body; must report cloud disabled)
              → local chat (23 aggregate fields, approved IDs, no tools)
              → strict selection → fresh release check → fixed text and in-page links
operator CLI  → separate writer → verified publication / conditional restore
```

The API can read local synthetic releases and check a model file's checksum. The model
receives neither a file handle nor a database connection, API credentials, row data or a
tool registry. The Next.js upstream is operator-configured, not chosen by the model.
The operator and local runtime remain trusted. This is **not** a public-service boundary.

## Findings and disposition

| ID / initial severity | Evidence and impact | Candidate response and residual risk |
|---|---|---|
| A1 Medium: local inference not established | `src/retentionops/local_ai.py` previously checked only the first hop and model name. A local daemon may resolve an alias to remote inference, contrary to the local-only promise. Only synthetic aggregates are in scope. | `_require_local_only` (185–202) checks `cloud.disabled is True` before each chat. The chat explicitly selects `:local` (227). A missing or ambiguous status sends no prompt. No cloud fallback. A hostile process on the loopback port can still lie. Trust the host or leave insights off. |
| A2 Low: ambiguous model reply | The outer decoder and inner JSON validator accepted duplicate keys, and a message with usable content could be accepted despite incomplete, tool or remote metadata. The previous ID allowlist still prevented arbitrary text or actions. | `local_ai.py:255–275` rejects duplicate keys at both levels, incomplete or non-assistant replies, remote metadata, errors, tool requests and unsupported IDs. Rejecting a remote response cannot undo a send; A1 is the preventive check. |
| A3 Low: no outcome distinction | Many optional failures return HTTP 200. An access log alone cannot distinguish success, a busy runtime and a rejected payload. | `src/retentionops/api.py:227–243` emits a bounded INFO outcome on handler exit, including HTTP failures. No prompt, reply, identifiers or raw exception in this event. INFO must be enabled to collect it. No authenticated attribution, tamper-resistant retention or cross-service correlation; require these before any shared deployment. |

The mapping below uses OWASP agent-risk **themes** and NIST AI RMF functions to organize
the review. It is not an assertion of compliance or of an agent vulnerability in a
non-agent application.

| Review area | Control and evidence | Disposition / theme / AI RMF |
|---|---|---|
| 1. Permissions | `_facts` and `_schema` in `local_ai.py:123–174`; no action channel. `storage.py:173` uses SQLite `mode=ro`. | Bounded for demo; excessive agency / MAP |
| 2. Least privilege | Fixed `127.0.0.1:11434`, proxies and redirects disabled; A1. Compose drops capabilities, forbids privilege escalation and mounts the API volume read-only (`compose.yaml:1–3,21`). | Verify installed runtime separately; data exposure / MANAGE |
| 3. Human approval | `apps/web/app/api/retention/[...path]/route.ts:73–104` checks local host and same origin; UI explicitly requests generation. `api.py:227` requires one action header. | Intent check only, not authentication. A local client can set the header. No destructive tools or promotion. Oversight / GOVERN |
| 4. Containment | `local_ai.py:236–254,329–330,372–402`: context 2,048; output 96 tokens; status 4 KiB, reply 16 KiB; one inference slot, 10 s between starts per process. No verification lock held during inference. | Socket timeouts (2/45 s) are not a total deadline, process memory cap or OS egress control. Stop the local runtime to disable inference. Resource use / MANAGE |
| 5. Audit trail | A3. CLI attempt history is separate from optional inference. | Local diagnostics only. Do not collect prompts or raw model content. Traceability / MEASURE |
| 6. Rollback | `local_ai.py:409–412` discards unavailable or switched summaries. `apps/web/app/insight-panel.tsx` compares the displayed release and maps IDs to fixed links. `recovery.py:65` is operator-only. | No model writes to undo. No automatic restore or customer action. Output integrity / MANAGE |
| 7. Multi-agent trust | No delegation, agent memory, inbound model commands or shared tool credentials. A2 treats the sole runtime response as untrusted. | Multi-agent controls not applicable. Reassess before adding tools, memory or other agents. Trust boundary / MAP |

## Verification and limits

- `tests/test_local_ai.py:391–518`: false, numeric, string, duplicate, missing, malformed,
  oversized and unsupported status; no cached permission on a later call; conflicting source
  suffixes; duplicate escaped fields, unexpected tool requests and redirects on both hops.
  Outcome logging captured only `invalid_response`, `http_403` and `rate_limited` for the
  redaction fixture. `tests/test_concurrency.py` checks the post-inference gate.
- Separate HTTP fixture in the 16-package serving environment: redirected only the test
  socket to a disposable loopback server. With the proxy environment deliberately unusable,
  four attempts (cloud enabled, local, remote metadata, cloud enabled again) sent four status
  GETs and exactly two chat POSTs. Only the local reply was displayed as ready. The two POSTs
  requested `qwen3:4b-instruct:local`, contained exactly the approved 23 fact keys and no tools.
  The first harness assertion incorrectly expected 22 fields; corrected it to compare all
  names against the existing allowlist, without expanding the application payload.
- Chromium checks cover the local-only recovery message, origin/host rejection, opt-in
  behavior and dashboard availability. Normal browser tests disable real inference.
- Protocol references: Ollama [local configuration](https://docs.ollama.com/faq),
  [v0.40.26 status and chat handlers](https://github.com/ollama/ollama/blob/v0.40.26/server/routes.go),
  [source parsing](https://github.com/ollama/ollama/blob/v0.40.26/internal/modelref/modelref.go).
  Status is experimental. No actual daemon or weights were used in this review. Verify the
  deployed native version with the [optional drill](../TESTING.md#optional-native-model-drill)
  before relying on it; otherwise leave the feature off. The earlier ROP-019 run predates A1.
