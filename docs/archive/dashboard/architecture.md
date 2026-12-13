# App Review Analyst Agent — Dashboard Architecture

> **How the PM dashboard is built and how it runs.** This is the structural companion to
> [`dashboarddesign.md`](./dashboarddesign.md) (the *what and why*: metric catalog, page
> specs, UX rules), [`implementationplan.md`](./implementationplan.md) (the build
> order, D-pre/D0–D4), [`edgecases.md`](./edgecases.md), and [`evals.md`](./evals.md)
> (the evaluation framework §8 here summarizes), and to the pipeline's
> [`architecture.md`](../pipeline/architecture.md) (the system this one reads from).
> Where the design doc defines a formula, this doc defines the module that owns it, the
> connection it runs over, the flow that triggers it, and the mechanism that enforces
> its constraints.
>
> Status: **Architecture v1**, matching design v3 (as-built reconciliation). All schema
> and behavior statements are verified against `app_review_insights/storage/schema.sql`,
> the live `app_review_insights.db`, and the shipped stage code — see design §3.0.
>
> Cross-reference notation: **design §x** = `dashboarddesign.md`; **pipeline §x** =
> `../pipeline/architecture.md`; **C1–C10** = pipeline constraints; **D-C1–D-C8** =
> dashboard constraints (design §15).

---

## 0. Document Map

| § | Contents | Read if you are… |
|---|---|---|
| 1 | System context, one-way dependency, principles | anyone |
| 2 | Component breakdown (one subsection per module) | building any phase |
| 3 | Data architecture: ownership matrix, grain model, migrations | building D0 |
| 4 | Runtime flows (post-run, page render, export, re-link, run-now) | building D0–D3 |
| 5 | Concurrency, consistency, failure modes | building D0/D4 |
| 6 | Security & privacy architecture | building D2/D4, reviewing |
| 7 | Technology choices | reviewing |
| 8 | Testing architecture | every phase |
| 9 | Deployment & operations | building D4 |
| 10 | Decision records (ADRs) | reviewing |
| 11 | Constraint traceability (D-C1..D-C8 → components) | reviewing |

---

## 1. System Overview

### 1.1 Context

The weekly pipeline (pipeline §1–§4) ingests public review exports, scrubs PII, clusters
themes over a rolling 8–12-week window, and publishes a ≤250-word note to Google Docs
plus a Gmail draft — persisting everything in one SQLite file. The dashboard is a second
process over the **same file**: a Streamlit multipage app that turns the accumulated
history into ranked, guarded, drill-down analytics for four personas (design §2).

```mermaid
flowchart LR
    subgraph weekly["Weekly batch (existing)"]
        GH[Scheduler / CLI run] --> PIPE[app_review_insights pipeline<br/>ingest → normalize/scrub → window →<br/>cluster → summarize → publish]
    end

    PIPE -->|writes| DB[(app_review_insights.db<br/>SQLite, WAL)]
    PIPE -->|MCP tools| MCP[google-workspace-mcp]
    MCP --> DOC[Weekly Doc]
    MCP --> DRAFT[Gmail draft]

    subgraph dash["Dashboard (this document)"]
        POST[post-run step<br/>lineage → contracts → rules] -->|narrow writes| DB
        APP[Streamlit app<br/>7 pages] -->|read-only| DB
        APP -->|§4.3 quote packs| MCP
    end

    PM[PM / Support / Leadership] --> APP
    OP[Operator] --> APP
```

### 1.2 The one-way dependency rule

The pipeline must never need the dashboard to exist. Concretely:

- The pipeline **never imports** a `dashboard/` module. The small pipeline touches
  (design §3.0.4 — `iso_week`, `theme_assignments`, `runs.low_signal`,
  `filter_audit.run_id`, `scrub_report` artifact) are additive writes inside existing
  stages, owned by pipeline code.
- Everything dashboard-owned that must run after a pipeline run (lineage, contracts,
  rule engine) executes in a separate **post-run step** (§2.9, §4.1) invoked after the
  pipeline exits — as a follow-on scheduler step or on dashboard startup. A missed
  post-run step degrades the dashboard (stale recommendations), never the pipeline.
- If the dashboard is down, mid-migration, or deleted, the weekly note still ships.

### 1.3 Design principles

Inherited from the pipeline (pipeline §1):

- **Proportional tech.** Python + SQLite + Streamlit. A few thousand reviews and tens of
  runs justify nothing heavier (ADR-1, ADR-3).
- **Code-enforced guarantees.** Caps, guards, and judgments run in deterministic code,
  never in an LLM (extends C2/C6 philosophy; D-C6).
- **PII is handled once, upstream.** The dashboard reads only post-scrub text and adds
  no new PII surface (C7, D-C1).
- **MCP-first for Google surfaces.** Quote packs and stakeholder drafts reuse the
  pipeline's MCP client; the dashboard holds no Google OAuth code (C8).

Dashboard-specific:

- **One formula home.** Every number on screen resolves through `metrics.py` by metric
  ID (M-xx); pages contain zero SQL (design §4).
- **Read-mostly by construction.** Two connections: a `mode=ro` reader for everything,
  and a narrow guarded writer that can only touch the three write paths (§2.1, D-C5).
- **Honesty as architecture.** Statistical guards, low-signal handling, and coverage
  ribbons are a single policy module (`guards.py`) applied at the metric layer — a page
  cannot accidentally render an unguarded number (design §7).
- **Two grains, never mixed.** The run/window grain (8–12-week clustering scope) exists
  only below the metric layer; everything at or above it speaks the review-week grain
  (design §3.0.2, §4.5).

---

## 2. Component Breakdown

Module layout (design §11.2), with dependency direction strictly downward:

```
dashboard/
  app.py                # Streamlit entry: routing, global week selector, query params
  pages/                # one file per design-§9 page — display only, ZERO SQL
  metrics.py            # every M-xx as a typed function; the ONLY module issuing SELECTs
  guards.py             # §7 policy: min-N table, low-signal, clamps, guard states
  rules.py              # §8 engine: RULES list, evaluate/suppress/rank
  lineage.py            # §6 fuzzy matching + canonical-id minting
  contracts.py          # §3.4 DQ-1..8 assertions
  exports.py            # quote-pack composer + MCP client calls (reuses mcp_http_client)
  postrun.py            # §4.1 orchestration: migrate-check → lineage → contracts → rules
  db.py                 # connection factory: ReadOnlyDB + GuardedWriter
  views.sql             # v_canonical_run, v_weekly_volume, v_weekly_health, v_theme_week, …
  migrations/           # 0001_iso_week.sql … versioned, additive, with backfill scripts
  tests/                # design §12
```

```mermaid
flowchart TB
    PAGES[pages/*  — display only] --> APPAPI[metrics.py — M-xx by ID]
    PAGES --> RULESR[rules.py — read cards]
    APPAPI --> GUARDS[guards.py]
    APPAPI --> RO[db.py ReadOnlyDB  mode=ro]
    RULESR --> APPAPI
    POSTRUN[postrun.py] --> LIN[lineage.py]
    POSTRUN --> CON[contracts.py]
    POSTRUN --> RULESW[rules.py — evaluate & persist]
    LIN --> GW[db.py GuardedWriter]
    RULESW --> GW
    PAGES -->|3 write paths only| GW
    EXP[exports.py] --> MCPC[mcp_http_client — pipeline module]
    PAGES --> EXP
    RO --> DB[(SQLite)]
    GW --> DB
```

### 2.1 Data access layer — `db.py`

Two connection types, and only two:

- **`ReadOnlyDB`** — opens `file:app_review_insights.db?mode=ro`, WAL-aware. Used by
  `metrics.py`, `contracts.py`, and rule evaluation. Structurally cannot write.
- **`GuardedWriter`** — a normal connection wrapped in an allowlist: every statement is
  checked against the three write paths (design §11.3) before execution —
  `INSERT/UPDATE actions`, `INSERT/UPDATE recommendations`, `INSERT/UPDATE/DELETE
  theme_lineage` (plus, from `postrun.py` only, migration DDL on dashboard-owned
  objects). Any other statement raises `WritePathViolation`. This is what
  `test_write_paths` (design §12.2) exercises: the guard is a runtime mechanism, not a
  convention.

The writer is instantiated in exactly two places: `postrun.py` and the three UI
callbacks (action status, card status, manual re-link). Pages never see a raw
connection.

### 2.2 Views & migrations — `views.sql`, `migrations/`

- Views are the SQL half of layer 1 (design §4): `v_canonical_run` (design §3.0.1),
  `v_weekly_volume`, `v_weekly_health`, `v_theme_week` (with the canonical-run and
  same-week joins that prevent overlapping-window double counting — design §5.3).
  `CREATE VIEW IF NOT EXISTS`, re-applied idempotently by `postrun.py`.
- Migrations are hand-rolled versioned SQL (matching the pipeline's Phase-1 convention),
  applied in order, recorded in a `schema_migrations(version, applied_at)` table.
  Each migration is **additive-only** (design §3.2); backfills (`iso_week` from
  `review_date`, `theme_assignments` from historical `member_review_ids` JSON) ship as
  idempotent scripts alongside and are verified by DQ-5/DQ-1.
- The FTS5 virtual table for Voice-of-Customer search (design §9.5) is dashboard-owned,
  built by migration in D2, and **fully rebuilt** by each `postrun.py` run — an
  incremental refresh keyed on `created_at` would miss upserted edits (store-edited
  reviews keep their original `created_at`; edgecases §10.3), and a full rebuild is
  seconds of work at this scale.

### 2.3 Metric layer — `metrics.py` + `guards.py`

`metrics.py` is the only module that issues SELECTs. Every public function:

1. maps 1:1 to metric IDs (design §5) and returns a **typed dataclass**, never a raw
   row — e.g. `WeekHealth`, `ThemeScore`, `VersionVerdict`, `FunnelCounts`;
2. resolves week → canonical run through `v_canonical_run` — no other module ever
   touches `run_id`;
3. passes results through `guards.py` before returning.

`guards.py` implements design §7 as data, not scattered ifs: a single `MIN_N` config
table, a `low_signal(week)` resolver combining both signals (design §7.2), and a
`Guarded[T]` wrapper type — `value: T | None`, `state: OK | LOW_SIGNAL | TOO_SMALL |
TOO_EARLY | UNRATED | NOT_RECORDED`, `why: str` ("n=12 < 20"). Pages render the state;
they cannot "forget" a guard because the raw value isn't exposed when a guard trips.
`NOT_RECORDED` is the honest state for gated sources (M-21 before the `scrub_report`
artifact ships; M-19 durations before `run_stages`).

Comparisons (layer 2 — WoW, 4-week baselines, release splits) live here too, so
exclusion rules (skip low-signal weeks, median-vs-mean per design §7.3) are applied
once.

### 2.4 Lineage — `lineage.py`

Implements design §6: normalize (lowercase, strip punctuation, singularize, drop
config'd filler tokens) → exact match → fuzzy `token_set_similarity` (stdlib `difflib`
over sorted token sets; `rapidfuzz` only if fixtures demand it) over canonical themes
from the last 8 canonical runs → mint new. Thresholds (0.85 / 0.10 margin) come from
config.

**Placement note:** design §6 describes lineage as running "inside the clustering
stage"; architecturally it executes in the **post-run step** (§4.1), dashboard-side,
against the canonical run's themes. The observable contract is identical — every
canonical run's themes have lineage rows before any page reads them (DQ-4), and retried
runs get lineage only if they become canonical — but the placement preserves §1.2's
one-way dependency: the cluster stage needs no change for lineage. Ambiguous matches
(margin < 0.10) are linked to the best candidate and flagged into the ops-page queue;
the manual re-link control writes `match_method='manual'` through the GuardedWriter and
touches only `theme_lineage` — never `themes` (D-C7).

### 2.5 Contracts — `contracts.py`

DQ-1..DQ-8 (design §3.4) as independent assertions returning
`ContractResult(id, passed, detail)`. Run by `postrun.py` after lineage and on dashboard
startup. Results are cached in-process and surfaced as the red banner state (§5.3);
failures never block rendering — data is shown with the banner naming the failed DQ-x.

### 2.6 Rules engine — `rules.py`

Design §8 verbatim: a `RULES` list of eight rule objects, each with
`evaluate(ctx: MetricsContext) -> list[Card]`, plus `suppress` (2-week dismissal
cooldown per (rule, theme)), `rank` (class order crit > warn > info > good; M-11 within
class), and the alert budget (5 + collapse). `MetricsContext` is built entirely from
`metrics.py` calls with guards pre-applied, so a rule physically cannot fire off an
unguarded number — R-ACCEL cannot see a low-signal week's trend because the metric layer
already returned `LOW_SIGNAL`.

Persistence is idempotent by construction: `UNIQUE (iso_week, rule_id,
canonical_theme_id)` + `INSERT OR IGNORE` means re-running the post-run step (or a
pipeline retry becoming the new canonical run) cannot duplicate or re-fire cards
(design §8.3). No LLM anywhere in this path (D-C6).

### 2.7 Presentation — `app.py` + `pages/`

- Streamlit multipage app, one file per design-§9 page, in sidebar order. Pages call
  `metrics.py`/`rules.py` and render — zero SQL, zero formula math (enforced by review
  plus the import graph: `pages/` has no import path to `db.py`).
- **Global state = query params.** Week selector, theme, version, and filters serialize
  to `st.query_params`, so every view is a pasteable URL (design §10.1).
- **Caching:** `st.cache_data` on metric calls, keyed by `(function, args,
  cache_epoch)` where `cache_epoch = (PRAGMA data_version, latest v_canonical_run
  week)` — file mtime is unreliable under WAL (commits land in `-wal`; edgecases
  §11.3). `data_version` changes on any other-connection commit, so a completed run or
  post-run write invalidates everything; UI write callbacks additionally invalidate
  explicitly after their own commit. No manual cache management, no stale-week bugs.
- Common component states (loading / empty / low-signal / guard-failed / DQ-failed,
  design §9) are one shared render helper consuming `Guarded[T]`, so state rendering is
  uniform across pages by construction.

### 2.8 Exports — `exports.py`

Composes quote packs (design §9.5): re-validates every quote through the pipeline's
substring validator against the source review (C4 parity), formats the pack, and calls
`google_docs_append` / `gmail_draft_email` via the pipeline's existing `mcp_http_client`
(same auth, same endpoint config — no second MCP integration). The module exposes an
explicit tool allowlist `ALLOWED_MCP_TOOLS = {"google_docs_append",
"gmail_draft_email"}`; `gmail_send_email` is absent by name and `test_quote_export`
greps the entire `dashboard/` tree to prove no reference exists (D-C3, extends C10).

### 2.9 Post-run step — `postrun.py`

The only dashboard-owned batch entry point: `python -m dashboard.postrun [--week W]`.
Idempotent; safe to run repeatedly. Invoked (a) as a follow-on step after the weekly
pipeline run, and (b) opportunistically on dashboard startup when it detects a canonical
run newer than the latest recommendations week — so a missed hook self-heals on next
page load. Sequencing in §4.1.

---

## 3. Data Architecture

### 3.1 Ownership matrix — who writes what

| Table / object | Created by | Written by | Read by dashboard | Notes |
|---|---|---|---|---|
| `reviews` | pipeline | pipeline (normalize; + `iso_week` touch) | ✓ (everything) | Scrubbed before persist (C7); backfill fills `iso_week` once |
| `themes` | pipeline | pipeline (cluster) | ✓ (labels, via canonical run) | Window-grain `member_count`; never a weekly denominator |
| `theme_assignments` | migration | pipeline (cluster touch) | ✓ (weekly slices) | Historical backfill from `member_review_ids` JSON |
| `runs` | pipeline | pipeline (+ `low_signal` touch) | ✓ (freshness, canonical resolution) | One row per run, stage overwritten in place |
| `run_stages` *(optional)* | migration | pipeline (`RunManager.advance_stage`) | ✓ (M-19 durations) | Append-only log; absent ⇒ durations render `NOT_RECORDED` |
| `filter_audit` | pipeline | pipeline (+ `run_id` touch) | ✓ (M-20 funnel) | No text ever (C7); duplicates unaudited — funnel labeled "≈" |
| `llm_usage` | pipeline | pipeline | ✓ (M-22 gauges) | Attributed to runs by timestamp overlap |
| `artifacts` | pipeline | pipeline (+ `scrub_report` touch) | ✓ (footer links, M-21, M-23, M-24) | Typed content payloads |
| `theme_lineage` | migration | **dashboard** (postrun lineage; manual re-link) | ✓ | Write path 3 |
| `actions` | migration | **dashboard** (UI insert; status updates) | ✓ | Write path 1 |
| `recommendations` | migration | **dashboard** (postrun rules; status updates) | ✓ | Write path 2 |
| SQL views | migration | dashboard (idempotent DDL) | ✓ | Definitions in `views.sql` |
| FTS5 index | migration (D2) | dashboard (postrun incremental refresh) | ✓ (VoC search) | Derived data only |
| `schema_migrations` | migration | dashboard (postrun) | ✓ (ops page) | Version ledger |

Boundary in one sentence: **the pipeline writes facts; the dashboard writes only
interpretations of facts** (lineage links, judgments, and their statuses) — which is why
D-C7 ("pipeline immutability") is enforceable by a statement allowlist rather than
discipline.

### 3.2 Grain model

The single most error-prone aspect of this system (design §3.0.1–2), so it is fixed
architecturally:

```mermaid
flowchart TB
    subgraph runweek["ISO week w — many runs, one canonical"]
        R1["run … failed (ignored)"]
        R2["run … in_progress (ignored)"]
        R3["run … done/completed ✓<br/>= canonical(w)"] --> TA[theme_assignments<br/>8–12-week window of reviews]
    end
    TA -->|filter rv.iso_week = w| SLICE["weekly slice slice_t_w<br/>(the ONLY theme size weekly formulas use)"]
    RV[(reviews.iso_week<br/>review-week grain)] --> SLICE
    SLICE --> M[metrics.py M-08..M-13]
    TA -->|member_count, whole window| WG[window grain<br/>ops/DQ checks only]
```

Rules, restated as architecture:

1. `run_id` never crosses the metric-layer boundary upward; week → run resolution
   happens once, in `metrics.py`, via `v_canonical_run` (DQ-8 asserts uniqueness).
2. Week *w*'s theme numbers come from canonical(w)'s assignments **restricted to
   reviews dated in w** — frozen at that week's run, never rewritten by later
   overlapping windows, and never double-counted (the `v_theme_week` join encodes this;
   `test_canonical_run` proves it).
3. `member_count` (window grain) appears only in DQ-1 and the ops page — never in a
   formula with a weekly denominator.

### 3.3 Migration & backfill strategy

- Numbered SQL files, applied transactionally in order by `postrun.py`; each records
  itself in `schema_migrations`. Additive-only — no column drops, no rewrites of
  pipeline rows (the pipeline touches change pipeline *code*, not existing data).
- Backfills are separate idempotent scripts (safe to re-run; keyed on NULL targets):
  `iso_week` from `review_date` via `date.isocalendar()`, `theme_assignments` from
  stored JSON. Contract checks (DQ-5, DQ-1) gate D0 sign-off on the live DB.
- Rollback stance: additive migrations don't need down-scripts; a bad dashboard table
  is dropped and re-migrated without touching pipeline data (§1.2).

---

## 4. Runtime Flows

### 4.1 Post-run flow (weekly, idempotent)

```mermaid
sequenceDiagram
    participant SCHED as Scheduler / operator
    participant PIPE as Pipeline (existing)
    participant POST as dashboard.postrun
    participant DB as SQLite
    SCHED->>PIPE: weekly run
    PIPE->>DB: reviews / themes / runs / artifacts (+ §3.0.4 touches)
    SCHED->>POST: post-run step (or next dashboard startup)
    POST->>DB: apply pending migrations, re-apply views (idempotent)
    POST->>DB: resolve canonical run for week w (v_canonical_run)
    POST->>DB: lineage.py — link/mint canonical theme ids (DQ-4)
    POST->>DB: contracts.py — DQ-1..8, persist results for banner
    POST->>DB: rules.py — evaluate → suppress → rank → INSERT OR IGNORE cards
    POST->>DB: FTS5 incremental refresh
    Note over POST,DB: every step re-runnable; week-keyed uniqueness<br/>makes retries and re-runs no-ops
```

If a later retry of week *w* becomes the new canonical run, `postrun.py --week w`
re-links lineage for the new theme set; existing cards stand (week-keyed uniqueness) and
stale ambiguous flags are cleared. Nothing here can block or corrupt the pipeline.

### 4.2 Page render flow

```
URL (query params) → app.py resolves week/filters
  → page calls metrics.py by metric ID
      → cache hit? (epoch = db mtime + latest canonical week) → return
      → miss: SELECT via ReadOnlyDB → guards.py → Guarded[T] dataclass → cache
  → shared render helper maps Guarded state → OK value / badge / "n too small" / banner
```

Worst case on cache miss is a handful of indexed SELECTs over a few thousand rows —
well under the 2 s p95 target (design §13); timing logs around the metric layer are the
materialization trigger.

### 4.3 Quote-pack export flow

Design §9.5's sequence, with the enforcement points made explicit: `exports.py`
substring-validates **every** quote against the stored review before composing
(rejected quotes are shown to the PM, not silently dropped); only
`google_docs_append` and `gmail_draft_email` exist in the tool allowlist; the draft
step requires a fresh user confirmation in the UI. Draft only — never send (D-C3).

### 4.4 Manual lineage re-link (ops page)

Operator picks a theme from the ambiguous queue → selects the correct canonical theme
(or "genuinely new") → GuardedWriter updates that one `theme_lineage` row to
`match_method='manual'`, preserving the prior link in the row's audit trail
(`match_score` kept, decision logged). Caches invalidate via the write's mtime bump;
trends rebuild on next read. `themes` is never touched.

### 4.5 "Run now" (optional, D4)

A button that shells the existing pipeline CLI exactly as the scheduler would
(equivalent to `workflow_dispatch`), streams stage checkpoints from `runs`, then
triggers §4.1. The dashboard adds no second orchestration path — it presses the same
button the operator already has (pipeline §4 remains the source of truth).

---

## 5. Concurrency, Consistency, Failure Modes

### 5.1 Concurrency model

- SQLite **WAL mode**: the dashboard's `mode=ro` readers never block the pipeline
  writer; a mid-view pipeline re-run at worst advances the freshness banner.
- Writers are serialized by design: the pipeline writes during its run; `postrun.py`
  writes after it; UI writes are single-row status updates. Collisions are handled by
  SQLite's busy timeout + the idempotent, week-keyed writes — there is no state where a
  retry corrupts data, only where it no-ops.

### 5.2 Consistency stance

Eventual, with an honest banner: pages may render mid-post-run (e.g., new canonical run,
recommendations not yet evaluated). Because `cache_epoch` includes the latest canonical
week and `postrun` runs on startup, the stale window is one page load. The freshness
banner ("Data as of 2026-W28 ✓") always states what the reader is looking at (M-19).

### 5.3 Failure modes

| Failure | Detection | Behavior |
|---|---|---|
| DQ contract fails | `contracts.py` (postrun + startup) | Red banner naming DQ-x on ops page + affected pages; data still rendered (design §9) |
| DB mid-migration | `schema_migrations` incomplete | Pages render banner "migrating"; postrun completes or is re-run; pipeline unaffected |
| Post-run step missed | startup detects canonical run > latest rec week | Self-heals: postrun runs before first render |
| Pipeline run failed mid-week | `runs.status` | Freshness banner pins to last canonical run; failed run listed on ops page with resume hint (runbook) |
| MCP unreachable during export | `exports.py` call fails | Quote basket preserved in session; error card with retry; nothing partially published |
| Gated source absent (`run_stages`, `scrub_report`) | `guards.py` | `NOT_RECORDED` state — never zeros, never invented numbers (D-C4) |
| Write-path violation (bug) | `GuardedWriter` allowlist | `WritePathViolation` raised; nothing executed; caught by `test_write_paths` in CI |

---

## 6. Security & Privacy Architecture

- **PII boundary is upstream and stays there.** Text is scrubbed before persist
  (pipeline §2.3); the dashboard renders only stored fields and `filter_audit` carries
  no text, so the dashboard introduces **no new PII surface** (D-C1). Defense in depth:
  DQ-7 re-scans a sample of stored text with the pipeline's own regex set every run.
- **Least privilege at the connection.** `mode=ro` for all analytics; the GuardedWriter
  allowlist for the three write paths (D-C5, D-C7). Not a code-review convention — a
  runtime check with a CI gate.
- **Email can only ever be a draft.** `gmail_send_email` is absent from the tool
  allowlist and unreferenced anywhere in `dashboard/` (grep-enforced by
  `test_quote_export`; D-C3, extending C10). *Operational note: the live DB contains a
  `gmail_sent_id` artifact — the **pipeline** side has sent mail at least once; that
  stance belongs to the pipeline docs, but the dashboard's guarantee is independent of
  it.*
- **AuthN/AuthZ:** single-team tool behind Railway/Cloudflare Access (or a Streamlit
  password gate for local use). No roles — every authenticated user sees everything
  (design §16 non-goal).
- **Secrets:** the dashboard reuses the pipeline's config/secret mechanism for the MCP
  endpoint + auth token; no new secret stores, nothing secret in `views.sql` or query
  params (URLs are shareable by design and must stay safe to share).

---

## 7. Technology Choices

| Concern | Choice | Rationale (and exit ramp) |
|---|---|---|
| App framework | Streamlit multipage | Same language as pipeline; 7 display-only pages in days; no JS toolchain. Exit: `metrics.py`/`rules.py`/`guards.py` are framework-free and port unchanged (ADR-1) |
| Charts | Plotly via Streamlit | Hover/zoom is the PM drill-down; semantic palette + conventions in design §10.3 |
| Store | The pipeline's SQLite file, WAL | One source of truth; no sync job, no second DB to drift (ADR-3) |
| Search | SQLite FTS5 | Full-text over scrubbed text with zero new infrastructure |
| Theme identity | Fuzzy label matching (`difflib`, `rapidfuzz` if needed) | Per-batch TF-IDF makes cross-run embeddings meaningless (ADR-2) |
| Judgments | Deterministic rule engine | Reproducible, testable, zero Groq spend (D-C6) |
| Scheduling | Pipeline's existing scheduler + follow-on step; startup self-heal | No second orchestrator (§4.1) |
| Deploy | Docker on the Railway account already running the MCP server; or local | One platform the operator already runs |

### 7.1 Dependency policy

New Python dependencies for the whole dashboard: `streamlit`, `plotly`, and (only if
fixtures demand it) `rapidfuzz`. Everything else — MCP client, scrub rules, substring
validator, config — is **reused from `app_review_insights`** (import direction:
dashboard → pipeline, never the reverse; §1.2).

---

## 8. Testing Architecture

Test strategy follows the layering — each layer is testable without the ones above it
(design §12 for the full suite table):

| Layer | Suite(s) | Gate style |
|---|---|---|
| Fixtures | `tests/fixtures/make_db.py` — 16-week synthetic history mirroring the **as-built** schema: UUID run ids, a failed-run + retry week with duplicate theme sets, rolling windows, `app_store_in`/`play_store_in`, low-signal week, engineered −0.5★ regression, decaying actioned theme | seeded, deterministic |
| Data | `test_canonical_run`, `test_contracts` (DQ-1..8 fail on corrupted fixtures) | fail-closed |
| Metrics | `test_metrics_golden` (every M-xx vs `golden.json`, incl. G-1 = 0.255), `test_guards` (boundary pairs around every min-N) | deterministic gate |
| Lineage | `test_lineage` (incl. the real "Trading Issues"/"User Experience Issues" pair; filler-token over-merge check; 8-week lookback expiry) | deterministic gate |
| Judgments | `test_rules_fire` / `test_rules_silent` (paired trigger/non-trigger per rule), `test_rule_lifecycle` (cooldown, uniqueness, budget collapse) | paired cases |
| Safety | `test_quote_export` (substring validation, tamper rejection, `gmail_send_email` grep), `test_write_paths` (allowlist raises) | privacy/least-privilege gate |
| Release | all gates green + manual visual pass per page against the fixture DB | per design §12.3 |

The fixture DB doubles as the local dev database (`DASHBOARD_DB=tests/fixtures/out.db
streamlit run app.py`), so every design-§9 state — low-signal, guard-failed, ambiguous
lineage, DQ banner — is reproducible on demand rather than waiting for real data to
misbehave.

---

## 9. Deployment & Operations

- **Topologies:** (a) local — Streamlit against the local DB file; (b) deployed —
  Dockerized Streamlit on Railway with the DB on a mounted volume, behind
  Railway/Cloudflare access. The post-run step runs wherever the pipeline runs.
- **Runbook additions** (extends `../pipeline/runbook.md`): `python -m dashboard.postrun`
  (idempotent; run after any manual pipeline re-run), migration apply/verify, and the
  ambiguous-lineage review queue as a weekly 1-minute operator task.
- **Observability:** timing logs around `metrics.py` (drives the design-§13
  materialization trigger: only if p95 render > 2 s, materialize `metrics_weekly` in
  postrun — not before); DQ results and freshness on the ops page; no external
  monitoring stack for a single-team tool.
- **Backup:** unchanged — the SQLite file is already the pipeline's state and its
  backup covers the three dashboard tables (design §13). Dashboard-derived objects
  (views, FTS5) are rebuildable from scratch via `postrun.py`.

---

## 10. Decision Records

| ADR | Decision | Alternatives considered | Why |
|---|---|---|---|
| ADR-1 | Streamlit for presentation | Evidence.dev (SQL-first static), Next.js + Recharts | Solo dev, 7 display-only pages, zero JS toolchain; consciously accepted ceiling — all logic lives in framework-free modules that port unchanged (design §17 risk) |
| ADR-2 | Fuzzy label matching for lineage | Cross-run embeddings; persistent fitted vectorizer; sentence-transformers | As-built embedder is per-batch TF-IDF (no shared space) and `themes` has no description; labels are 2–4-word titles where string similarity is honest and testable; embeddings remain a fallback if fixture accuracy demands (design §3.0.3, §6) |
| ADR-3 | SQL views now, materialize later | Precomputed `metrics_weekly` table | Thousands of rows; views keep one formula home with zero refresh machinery; a measured 2 s p95 trigger guards the exit (design §13) |
| ADR-4 | Canonical-run resolution + week-keyed identity | Treating `run_id` as weekly identity (v2's assumption) | Live DB has nine W28 runs; week-keyed `UNIQUE` constraints make retries no-ops instead of duplicates (design §3.0.1) |
| ADR-5 | Two-connection model with statement allowlist | Single connection + code review discipline | "Read-mostly" becomes machine-checkable (`test_write_paths`); D-C5/D-C7 hold by construction |
| ADR-6 | Deterministic rules, LLM optional for prose only | LLM-generated insights | Reproducible, auditable, zero Groq budget; matches pipeline's code-enforced-caps philosophy (design §8, D-C6) |
| ADR-7 | Post-run step owned by dashboard, invoked after pipeline | Lineage/rules inside pipeline stages | Preserves one-way dependency (§1.2); self-heals on startup; pipeline remains shippable without the dashboard (§2.9, §4.1) |

---

## 11. Constraint Traceability

| # | Constraint (design §15) | Enforcing component (this doc) | Mechanism |
|---|---|---|---|
| D-C1 | No PII rendered anywhere | §2.3 metric layer + §6 | Reads only post-scrub fields; DQ-7 sampled re-scan; `filter_audit` has no text |
| D-C2 | Quotes verbatim only | §2.8 `exports.py` | Pipeline substring validator re-run on every exported quote; rejects shown, not dropped |
| D-C3 | Never auto-send email | §2.8 tool allowlist | `gmail_send_email` absent by name; grep-test over `dashboard/` in CI |
| D-C4 | No fabricated analytics | §2.3 `Guarded[T]` states | Raw values unreachable when a guard trips; `NOT_RECORDED` for gated sources; cards carry trigger numbers |
| D-C5 | Read-mostly | §2.1 two-connection model | `mode=ro` reader + GuardedWriter allowlist; `WritePathViolation` at runtime |
| D-C6 | Groq budget untouched | §2.6 rules engine | No LLM in the decision path; optional polish call is opt-in and budget-checked via M-22 |
| D-C7 | Pipeline immutability | §2.1 + §3.1 ownership matrix | Allowlist covers only `actions`/`recommendations`/`theme_lineage`; pipeline tables unwritable by construction |
| D-C8 | Weekly grain honesty | §3.2 grain model | `run_id` confined below the metric layer; weekly slices the only theme size; no sub-weekly axis exists in the component inventory |

Open questions and accepted risks live in design §17 and are not duplicated here.
