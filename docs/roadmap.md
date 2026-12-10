---
title: MarkOS v0.3 Roadmap
type: roadmap
status: proposed
version: 2.11
owner: Mark Schulz
created: 2026-11-12
updated: 2026-11-26
reviewed: 2026-11-26
m3_routing_revision: 1.1
tags:
  - architecture
---

# MarkOS v0.3 Roadmap

## Baseline

The event-driven product replaces the original MarkOS design. [decisions](decisions.md) records the owner's decision; the older PARA/Markdown/DuckDB/desktop roadmap is superseded, not an unresolved competing baseline.

Accepted direction: cloud-first DigitalOcean / Compose, Supabase durable operational state and structured knowledge, RabbitMQ internal bus, source originals in object storage, generated Markdown as a view/export, shared gateway and owner/domain isolation. Broker versions, queue/resource/retention profile and detailed operational targets remain proposals subject to verification.

## Repository and prior work

Use `markos-design` for code, tests, infrastructure and docs together. Leave `markos` untouched. M0.0 import history is archived; preserving it was not approval to build on it. PR #6's contract/config artifacts and PR #7's naming cleanup are prior review material, not automatic prerequisites. Main preserves the legacy application as an archive and includes the independent M0 foundations plus the local M1 control preview through PR #28. The sample-data foundations are implemented; production/operational closeout and the useful Knowledge Base workflow remain distinct gates. K1-A is the next separately reviewable slice, not a deployed service.

The runtime (`src/markos_runtime/`) is a separate project with its own lock and tests. The first gate forbids imports/dependencies on the old package, DuckDB or note-tree configuration. No bulk deletion or code relocation occurs in this documentation PR.

## Current status — 2026-12-10

- **Live in production:** K1 bill knowledge (text and PDF bills, page citations, corrections, history, deletion), M2 Gmail bill import from one label, and the M7 production profile (DigitalOcean Droplet, Google sign-in, Supabase PostgreSQL, Spaces, Caddy HTTPS).
- **Operations hardening,** owner decision 2026-12-01:
  1. Done 2026-12-02: bill originals are copied to a second Spaces bucket in `sgp1` ([m7-runbook.md](m7-runbook.md), step 12). Supabase keeps 7 daily database backups.
  2. Done 2026-12-02: alerts through Healthchecks.io check-ins, plus DigitalOcean uptime and resource alerts ([m7-runbook.md](m7-runbook.md), step 13).
- **M4 electricity history and reports,** done and deployed 2026-12-10 ([k1-bill-knowledge.md](k1-bill-knowledge.md)):
  - M4-A: unusual bills in the history, each explained and cited.
  - M4-B: per-bill comparison with the bill before and the same months last year.
  - M4-C: solar exported kWh as a later extraction (migration 0029), and plan review at rates the owner enters. Plan review has its own gate, `plan_review`, which is on in production.
- **Next:** M3 classification. M3 adds little while MarkOS reads only the electricity label, so the owner decides first whether M3 or a new source comes next.

## Lean Knowledge Base priority — 2026-11-26 (historical)

M0 and the local M1 sample-data control preview are implemented; full production/operational closeout remains open. PRs #26–#28 are merged. The owner has prioritized a useful electricity-bill Knowledge Base MVP over further manual approval-screen testing and over building every ingestion/classification layer first.

**Next: K1 Bill Knowledge MVP**, bringing a small part of M4/M5 forward. K1-A is the separately reviewable working text slice in [MarkOS v0.3 Lean Bill Knowledge MVP](k1-bill-knowledge.md): paste/sample bill text → immutable source object → persisted figures → cited answers in the web interface. K1-B adds bounded text-PDF input and page citations; K1-C adds correction/history and measured extraction coverage. Gmail ingestion follows this useful workflow; M2–M8 identifiers and broader outcomes remain intact. Current M1 approval regression checks stay automated. Neither cloud deployment nor personal-data enablement is implied.

## Delivery sequence

| Milestone | Outcome | Acceptance |
|---|---|---|
| M0 Foundation | Independent contracts/config, PostgreSQL events/outbox/inbox/tasks, RabbitMQ transport, leases/schedules, replay and lifecycle | Synthetic durable workflow survives duplicate delivery, lost confirms, restarts, broker loss and missed schedules; isolated roles deny cross-owner/domain access |
| M1 Control plane | Authenticated shared gateway, minimal web chat, registry/config/activity, common CLI API | Converse with synthetic agent; inspect health; enforce scopes and approval lifecycle |
| K1 Lean bill knowledge — live | Bill text/sample → original source → extracted figures → cited answers; then PDF input and correction/history | K1-A: save/reopen/deduplicate; source-line answers; honest missing/conflicting fields; scoped access; narrow-screen journey. PDF/OCR, real bills and hosted recovery remain later gates. |
| M2 Gmail — live for one bill label; [plan](m2-gmail.md) | Cloud Pub/Sub ingress, watch renewal, history cursor, source storage, reconciliation | Duplicate/out-of-order mailbox notifications create one durable source/event; recover cursor gaps |
| M3 Classification | Rules-first email routing; interchangeable Jev/LLM classifiers; authorised dispatch and durable review | Held-out comparison of rules-only, rules + Jev and rules + LLM meets agreed category targets; ambiguity, provider failures, isolation, cost/latency and decision traces verified |
| M4 Electricity | Bill extraction, arithmetic validation, usage/export/charge history and reports | Trace every result to sample evidence; surface uncertainty without invented savings |
| M5 Knowledge | Structured facts/entities/relationships, keyword/semantic retrieval, consolidation and optional Markdown views | Provenance, temporal updates, contradictions and domain access verified; no PARA or Markdown authority |
| M6 Notifications | Selected push adapter and authenticated deep links | Persist attempts, deduplicate, apply privacy/quiet hours and show uncertain delivery |
| M7 Operations | CLI/replay/metrics, backup/restore and replacement drills | Measured approved recovery targets; independent alerts and operation with MacBook off |
| M8 Expansion | Additional agents/integrations | Add subscriber without producer rewrite or permission bypass |

[decisions](decisions.md) breaks M0 into reviewable slices and acceptance cases. Old M0–M16 completion records do not transfer to this sequence. Baseline backup/monitoring design belongs in M0 before real data; M7 proves and hardens it.

## Historical milestone implementation records

The following records describe the scope at each earlier slice. They do not replace the current K1 priority and current-state summary above; phrases such as “later gate” refer to that slice’s original review boundary.

## M0-A merged status

M0-A contracts/configuration are merged through PR #10,
with 104 tests, its own lock/CLI, schemas/examples and a clean-wheel isolation
check. See [decisions](decisions.md). This does not deliver
M0-B–M0-F or any runtime service. PR #7 is closed unmerged; its branch is retained.

## M0-B merged status

M0-B is merged through PR #11 and adds explicit PostgreSQL events/outbox/consumer intent, atomic inbox/task
handoff, bounded conflict quarantine, scoped roles/RLS and fenced outbox claims.
Its 34 real PostgreSQL cases bring the independent suite to 145 tests. See
[decisions](decisions.md). This is not a live RabbitMQ worker or M0
completion. PR #10’s CI context error is fixed and its corrected hosted run passes;
PR #9 remains the separate, consistent ADR-002 correction.

## M0-C merged status

M0-C is merged through PR #12 and adds pinned RabbitMQ/aio-pika library transport, exact live topology audit,
confirms/mandatory returns, durable backoff/review outboxes and generation-fenced
consumer recovery with independent watchdogs. The required suite has 194 cases,
including 11 real broker/database cases. See [decisions](decisions.md).
That transport slice delivers no agent worker, full broker-loss replay or production deployment.

## M0-D review status

[decisions](decisions.md) adds a fixed no-op worker, DB-clock leases/fencing and a global two-lease budget, durable attempts/retry/review and atomic interval/daily scheduling. Missed policies, timezone/DST, versions and controls are explicit/audited. The required 256-case suite includes 12 broker/database cases. Real agents/tools/approval expiry, retained-event replay and the deployed lifecycle remain later gates.

## Governed MCP access proposal

[decisions](decisions.md) adds a tool/data integration boundary, not a replacement event bus. RabbitMQ, PostgreSQL authority, source objects, derived Markdown and the independent runtime remain unchanged. This documentation adds no M0 dependency, implements no MCP client and enables no personal account, credential or server. Merged M0-A–M0-C contracts/storage/transport and their acceptance evidence remain intact; later M0 slices remain separate review units. No MCP implementation is added to those slices.

| Stage | MCP increment | Gate before advancing |
|---|---|---|
| M1 Control plane | Versioned server/grant registry, trusted owner/domain identity, tool gateway contracts, disclosure/effect policy, immutable approval intents and durable audit; synthetic read-only server only | MCP-01–MCP-10 before any real MCP enablement, including connector-specific evidence: deny by default, scope isolation, safe discovery, disclosure checks, expiry/revocation/one-use approval, egress and credential protections, bounded execution and audit/crash recovery |
| M2–M4 Integrations and agents | Add a connector only where MCP meets the source permission and recovery contract; classifiers/electricity agents reuse the gateway | Separate reviewed PR per connector; MCP-01–MCP-10 with synthetic fixtures and connector-specific interoperability/recovery evidence before real MCP data enablement; Gmail watch/Pub/Sub remains native ingestion |
| M5 Knowledge | Optional scoped resource retrieval through the same policy gate; resource feature remains disabled until reviewed | Verify provenance, source access, domain separation and disclosure; resource URLs/handles grant no implicit fetch rights |
| M7 Operations | Scoped credential rotation/revocation, audit backup/deletion/holds and unknown-effect reconciliation drills | Repeat and harden MCP-07–MCP-10 already required before real MCP enablement, with restore/replay/idempotency evidence and MacBook-off cloud operation; approve audit retention independently of event replay windows |
| M8 Expansion | Additional approved servers/tools/features | Explicit grant/schema/version review and connector-specific acceptance; no wildcard access or automatic discovery enablement |

MCP-01–MCP-10 are future acceptance cases in ADR-005, not passing tests in this documentation PR. Start with bounded synthetic reads. Consequential effects and new private-data disclosures require exact human approval; incomplete policy or unavailable approval/audit storage blocks calls. Do not introduce a second approval inbox, agent-owned credential store or per-agent bypass client.

Proposed profile from ADR-005: official `mcp==2.3.0` without CLI extras; authenticated HTTPS Streamable HTTP with protocol 2026-07-28 only; 512 MiB/0.5 CPU aggregate gateway ceiling; two global concurrent attempts/one per agent run; 64 KiB arguments/1 MiB total decoded response; 5-second connect/10-second idle/30-second attempt/60-second total execution and retry budget; ten attempts/minute per owner/domain (burst two), ten attempts/run and 100 global ready calls. One proven-safe read retry, no paid synthetic tools. The implementation must test exact/one-over limits and SDK retry/OAuth behavior before enabling access.

Proposed audit profile: 365-day minimal audit/approval metadata after the latest terminal transition or attempt; seven-day optional sensitive copies after completion/approval expiry; 14-day redacted logs; protected minimal unresolved/held evidence with a 24-hour unresolved alert; daily cleanup and deletion reapplication on restore. Keep the existing 7-daily/4-weekly backup proposal. These are unmeasured proposals requiring review, not configured limits or legal retention requirements. Native non-MCP adapters gain no MCP milestone dependency; M7 drills do not postpone the first-connector safety gate.

## M0-E review status

[decisions](decisions.md) adds bounded retained-event recovery, suppressed replay with one-use older-event permits, synthetic source gates/deletion and staged 30/90-day operational cleanup. The 294-case acceptance set includes an actual disposable broker-volume-loss drill while PostgreSQL survives. Real object-provider/backup erasure, action approvals and deployed lifecycle/pressure/monitoring remain gates. The MCP audit-retention proposal remains separate.

## Immediate plan

1. Retain the accepted architecture correction; PR #7 is closed unmerged and its reference branch/history is preserved.
2. Preserve merged M0-A–M0-C and their independent contracts, isolation and database/broker evidence; no automatic promotion of old PR #6/#7.
3. PRs #15–#17 are merged in order by owner instruction. Main has green 323-case synthetic runtime CI; the historical slice sections below retain their original review evidence. Production readiness remains false.
4. Review [decisions](decisions.md) and its M1-A contracts/identity decisions before authorizing implementation. Retain all M0 production gaps in [decisions](decisions.md) and `config/runtime/m0-closeout.json`.
5. Before provisioning, review provider plans, region, cost, network/security, retention, monitoring and recovery targets. Deployment requires separate authorization.

## Open implementation decisions

- Preserve the independently tested M0-A–M0-C interpreter/lock baseline; select remaining agent/provider/MCP dependencies through reviewed PRs, without inheriting the archived project.
- Revalidate RabbitMQ/aio-pika pins and image digest; measure ADR-003's proposed classic queue and resource/flow profile. Review 30/90-day replay/dedup and final source/privacy retention separately.
- Approve/revalidate ADR-005’s proposed MCP SDK/protocol, resource and audit-retention profiles; select the first server and gateway identity/credential placement, grants, approval expiry, control-request/non-ready storage limits, connector reconciliation, erasure/holds and operational ownership.
- Object-storage provider, schema/export/recovery/deletion contracts and backup-erasure handling.
- Retrieval algorithms/indexes and shared knowledge-service API. Structured knowledge is selected; a specific embedding/vector technology is not implied.
- Push adapter, model/privacy/budget policy, optional messaging priority, first-workflow details and operational ownership/cost.

PARA storage, Markdown-as-canonical knowledge and legacy-code reuse are no longer open choices.

## M3 rules-first classification plan

M3 consumes the Gmail ingestion/source contracts from M2 and the registry, identity and configuration controls from M1. It builds on the independent M0 runtime; it does not change PostgreSQL authority, RabbitMQ delivery semantics or approvals. This is planned work, with no classifier integration or accuracy result claimed. `m3_routing_revision` versions this amendment separately so the shared document version and M0 review-status sections can advance independently. [MarkOS v0.3 Specification](specification.md) defines the routing contract.

| Slice | Required work | Review/acceptance evidence |
|---|---|---|
| M3-A Policy and evaluation fixtures | Define agent/category responsibilities, owner/domain candidate filtering, approved overrides/thread rules, sender-plus-content rules, conflicts, no-match/multiple-match and review outcomes. Version a labelled synthetic/sanitised corpus; split tuning and acceptance sets without duplicate/thread leakage. Agree category-specific targets and budgets; tune numerical thresholds on tuning data, then freeze the configuration before the held-out run. | Bills versus retailer offers/outage notices, ordinary/unsupported mail, changed threads, multiple topics, missing evidence, misleading senders and instruction-like input have reviewed expected outcomes. Rules alone provide a measured baseline. |
| M3-B Replaceable classifier adapters | Implement one strict classification interface with Jev and LLM adapters, candidate applicability checks, score semantics, evidence references and versioned question/prompt inputs. Check provider privacy/retention before sending context; enforce minimal inputs, deadlines and cost limits. | Both adapters pass the same contract suite; malformed/unavailable responses and privacy-denied fallbacks cannot invent assignments. Jev typed answers do not require generated prose, and model confidence does not substitute for measured accuracy. No live-mail/provider integration is authorised by this plan. |
| M3-C Comparative evaluation | Run rules-only, rules + Jev and rules + LLM against the same held-out examples using fixed rule/model/question versions and thresholds. Evaluate an optional, bounded stronger-model escalation separately rather than requiring both models for every message. | Publish per-category precision/recall, missed bills, wrong-agent rate, review/coverage rate, calibration where available, latency and total cost including retries/escalation. Select a backend only if its frozen thresholds/review policy meet the pre-agreed targets; retain the alternative adapter without requiring both providers in production. If targets fail, keep affected categories in review. Retuning after inspecting acceptance failures requires a fresh held-out set. |
| M3-D Durable routing and review | Extend the synthetic M0 event schemas, exact subscriptions/bindings and database consumer-intent validation through reviewed versioned contracts/migrations. Execute classifier calls from leased durable tasks outside broker handoff, scheduler scans and database transactions. Atomically store decisions/assignments and outbox events only with a current fence; enforce enabled agent capabilities, owner/domain and source access. Add explicit correction/reclassification history and deduplication. Preview decisions in shadow mode before an independently reviewed automatic-routing change. | Rule conflicts, low certainty, no applicable agent, multiple allowed agents, duplicate delivery, provider outage and budget exhaustion preserve traceable recoverable state. Rule/model changes are reviewed. An expired lease/late result cannot dispatch work; no network call extends broker handoff or holds a transaction open. Preserve M0 synthetic contracts, ACLs and regressions. No arbitrary queues, unintended consumers, cross-domain routing, silent mail loss or approval bypass. |

Rules are the first decision stage. An AI adapter runs only for unresolved cases or explicitly configured evaluation/shadow checks. Record rule IDs, source references, backend/version, question/prompt version, score meaning and the acceptance/review reason; do not put raw mail or secrets in broker messages/logs. A user's correction must not automatically enable a new rule or permission.

Open M3 decisions: agent/category taxonomy and multi-assignment policy; verified rule evidence and override precedence; dataset and per-category error targets; Jev versus LLM provider/version and data handling; acceptance thresholds; optional escalation trigger; time/cost limits and review ownership. Define these in the reviewed M3 evaluation record before automatic routing. Provider claims and example confidence values are not acceptance results.

## M0-F review and closeout status

[decisions](decisions.md) adds explicit test-only role processes, private health/heartbeats, bounded shutdown/reconnect, a restricted independent image/Compose harness, restored-generation fencing and required lifecycle CI. A17–A19 have bounded synthetic evidence, not full production acceptance: daemon restart is not a VM reboot; fixture restore is not real cloud backup/erasure; test caps/alarms are not production sizing; loopback fallback tests are not independently hosted alerts. A13 real action approval and all provider/MCP enablement gates remain open. See [decisions](decisions.md). Nothing is merged or deployed by this slice.

## M1 control-plane implementation proposal

[decisions](decisions.md) reviews merged main at `ec52a27` and proposes M1-A contracts/trust, M1-B scoped persistence, M1-C authenticated API, M1-D durable deterministic chat, M1-E web/CLI, M1-F synthetic governance/tools and M1-G CI/closeout. M1-01–M1-22 define concrete identity, isolation, concurrency, replay/restore, UI and bounded tool tests. The plan preserves governed MCP and rules-first M3 decisions. Its fixture-only MCP path does not complete real-provider MCP-01–MCP-10 or cloud-operation evidence, and native Gmail/Pub/Sub remains independent. Stack/auth/session/retention choices are proposed, not provisioned or enabled. This update contains documentation only; no M1 implementation, merge or deployment.

## M1-A contracts and identity review

[decisions](decisions.md) implements the first slice with validation-only descriptors and preflight, frozen synthetic settings, separate chat contract namespace and optional API stack compatibility evidence. [decisions](decisions.md) records the proposed human/session/gateway/database boundary. No database migration, signature-verifying login service, browser/CLI gateway, chat executor or MCP access is added. M1-B scoped persistence is the next reviewable slice after these contracts/decisions; real production profiles remain gated.

## M1-B persistence review

M1-A planning/contracts are merged through PRs #18/#19. [decisions](decisions.md) adds explicit scoped session/registry/configuration/conversation storage and an additive migration for review. Database functions validate current scope/version, with bounded held work and idempotent atomic staging. This completes neither publishable chat nor human authentication; M1-C supplies the verified API boundary and M1-D the reviewed transport/executor promotion. No merge or deployment is performed by this slice.


## Merged M1-B and M1-C review status

PR #20 is merged. [decisions](decisions.md) records the `6a87fb0` main review, green 533-case post-merge CI and a separately reviewable authenticated shared API. It adds an explicit fixture-only ASGI factory, browser/CLI PKCE session protocols, current signature/upstream/local authority checks, scoped registry/configuration/status/activity operations, private health and additive migration 0007. A separate loopback HTTPS profile keeps real accounts, chat and tools disabled. API metadata is not runtime knowledge authority; PostgreSQL/RabbitMQ and MCP/M3 decisions are preserved. Interactive web/CLI clients remain M1-E; chat promotion remains M1-D. Provider integration, key custody, scheduled secret cleanup, API packaging/process/restore and production gates remain open. No merge or deployment.


## Merged M1-C and M1-D review status

PR #21 is merged. [decisions](decisions.md) records the `8311f01` main review, six green post-merge checks and a separately reviewable durable synthetic conversation. The explicit conversation API profile adds atomic message/event/outbox admission, fixed checksum acknowledgement, durable reply/completion/activity, scoped polling/cursors, cancellation and current-authority/epoch/fence checks. It shares PostgreSQL/RabbitMQ and the two global execution slots with the unchanged no-op path; migration 0008 is additive. M1-C/preflight configurations remain execution-disabled. Real identity adapters, interactive clients/SSE, governance/tools, scheduled cleanup and packaged process/restore/production gates remain separate work. No merge or deployment.


## Merged M1-D and M1-E review status

PR #22 is merged. [decisions](decisions.md) records the `4cb4d7b` main review, six green post-merge checks covering 706 tests, and the separately reviewable client slice. It fixes activity cursor-purpose binding and adds an explicit fixture-only web profile with five pages, a shared-HTTPS CLI, exact typed write previews, private explicit CLI session storage and durable scoped SSE with shared 1/4/20 lease limits, current-authority checks and restore-aware cursors. Additive migration 0009 preserves 0001–0008; existing dependency pins and archived work remain intact. Browser acceptance is required in CI. Approvals/tools remain disabled for M1-F; packaged process/restore/operational closeout remains M1-G. Real accounts and deployment remain disabled. Earlier slice sections below/above are chronological evidence; this section describes the latest review state. No merge or deployment.


## Merged M1-E and M1-F review status

PR #23 is merged. [decisions](decisions.md) records the `231a018` main review, exact preserved M1-E tree and six green post-merge checks with 770 cases. The separately reviewable M1-F slice adds an explicit synthetic governance profile, fixed reviewed fixture grants, immutable exact approvals, slot-free durable waiting/fresh execution leases, atomic one-time dispatch/audit/reservations, bounded pinned MCP 2.3.0 / 2026-07-28 HTTPS reads and unknown-outcome reconciliation. Additive migration 0010 preserves 0001–0009; shared limits, scoped typed web/CLI controls and explicit privileged retention/tombstones are covered. Ordinary no-tool chat and archived code remain intact. Real accounts/OAuth/effects and deployment stay disabled. M1-G owns packaged processes, full restore/maintenance/operational closeout; earlier slice sections are chronological evidence. No merge or deployment.


## Lean M1-G preview after PR 24

PR #24 is merged. [local preview guide](local-preview.md) records review of main `c590cb2` and green post-merge CI, plus the separately reviewable synthetic preview slice. The owner's lean-startup direction prioritizes runnable web/CLI feedback and essential CI. Independent optional image/processes, persisted synthetic issuer/MCP fixtures, shared HTTP admission and absolute socket/send deadlines extend the existing PostgreSQL/RabbitMQ path through additive migration 0011; migrations 0001–0010 and archived work stay intact. The machine-readable M1/MCP ledger explicitly leaves full operational closeout false: broader fault/resource/proxy evidence, automated cleanup/log/alert operations and independently current real deletion/revocation recovery are deferred. Real accounts/providers/models/effects, cloud/MacBook-off acceptance, merging and deployment remain separate gates. Earlier slice sections are chronological evidence.
