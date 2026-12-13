# App Review Analyst Agent — Dashboard Phase-Wise Implementation Plan

> Derived from [`dashboarddesign.md`](./dashboarddesign.md) (design v3, as-built
> reconciliation) and [`architecture.md`](./architecture.md) (dashboard architecture v1).
> Extends the pipeline's [`implementationplan.md`](../pipeline/implementationplan.md): its
> phases were 0–13; dashboard phases are **D0–D4** (design §14), with an optional
> preliminary **D-pre**. Pipeline conventions carry over — hand-rolled versioned SQL
> migrations (pipeline Phase 1), evals as deterministic gates (evals.md), solo-developer
> effort estimates.
>
> Status: **planning artifact — the build order.** No dashboard code exists yet.
> Every task cites the design/architecture section it implements; every phase ends in
> testable exit criteria. File paths into the existing pipeline
> (`app_review_insights/…`) were verified against the live source tree.

---

## 0. How to Read This Plan

Each phase lists: **Goal**, **Depends on**, **Workstreams/Tasks** (with target files),
**Exit criteria** (testable), **Evals** (design §12 suites that gate the phase), and
**Effort** (one developer, solo).

**Phase order and dependency shape:**

| # | Phase | Implements | Blocks |
|---|---|---|---|
| D-pre *(optional, recommended)* | Taxonomy label tightening | design §17 risk "generic labels" | nothing (but do it before D0 freezes labels into lineage) |
| **D0** | Foundations: migrations + pipeline touches + metric layer | design §3, §5–§7; arch §2.1–§2.5, §2.9, §3 | everything |
| **D1** | Pulse + rules engine core | design §8, §9.1; arch §2.6, §2.7 | — |
| **D2** | Themes explorer + Voice of Customer + exports | design §9.2, §9.5; arch §2.8 | — |
| **D3** | Releases + Actions tracker + remaining rules | design §9.4, §9.6 | — |
| **D4** | Ratings page + ops page + hardening + deploy | design §9.3, §9.7, §13; arch §5, §6, §9 | release |

Strict order: **D0 blocks everything; D1–D3 can interleave; D4 last** (design §14).
Within D0, the workstreams are themselves ordered (migrations → fixtures → metrics),
because the fixture DB is the test bed for every later workstream.

**Two invariants to hold in every phase** (from arch §1.2–§1.3 — re-read them when in
doubt):

1. **One-way dependency:** dashboard imports pipeline modules, never the reverse. The
   pipeline touches (D0.2) are additive writes inside existing stages, owned by pipeline
   code, and the pipeline must run correctly even if `dashboard/` is deleted.
2. **Grain discipline:** `run_id` never crosses the metric layer upward; weekly formulas
   use weekly slices only, never `member_count` (arch §3.2). Any new query gets checked
   against this before it merges.

---

## 1. Cross-Cutting Inventories (read once, reference throughout)

### 1.1 New/changed configuration (single tuning surface — `config.yaml`, per design §7.2)

| Key | Default | Used by | Introduced in |
|---|---|---|---|
| `dashboard.db_path` | `app_review_insights.db` (env-overridable `DASHBOARD_DB`) | `db.py`; fixture DB in dev/tests | D0 |
| `dashboard.low_signal_week_n` | 30 | `guards.py` weekly low-signal (design §7.2 — distinct from pipeline `low_signal_threshold: 50`) | D0 |
| `dashboard.min_n` (table) | per design §7.1 (trend obs 2 / theme size 5 / version 20 / ratio 5 / pct denom 10) | `guards.py` | D0 |
| `dashboard.trend_clamp` | `[0.25, 4.0]` | `metrics.py` M-10 | D0 |
| `dashboard.theme_coverage_warn` | 0.80 | `metrics.py` M-08a chip | D0 |
| `dashboard.lineage.sim_threshold` / `margin` | 0.85 / 0.10 | `lineage.py` (design §6) | D0 |
| `dashboard.lineage.filler_tokens` | `[issue, problem, experience]` | `lineage.py` normalize | D0 |
| `dashboard.lineage.lookback_weeks` | 8 | `lineage.py` | D0 |
| `dashboard.alert_budget` | 5 | `rules.py` (design §7.3) | D1 |
| `dashboard.dismiss_cooldown_weeks` | 2 | `rules.py` suppression (design §8.3) | D1 |
| `dashboard.rules.*` thresholds | per design §8.1 (R-REG −0.4, R-ACCEL 1.5/0.5/10, R-NEW 8 %, R-STALE 3 wk, R-VOL 2.5×/0.4×, R-COV 2 wk, R-RECOV 40 %/2 wk, R-QUIET +10) | `rules.py` | D1/D3 |
| `dashboard.export.doc_id` | operator-set | `exports.py` quote packs | D2 |

### 1.2 Pipeline files touched (exhaustive — the §3.0.4 list mapped to real code)

Verified against the live source; each touch is a few lines plus a test.

| File | Touch | Phase |
|---|---|---|
| `app_review_insights/storage/schema.sql` + `storage/db.py` / `storage/models.py` | new columns/tables ride the dashboard migrations (§1.3); `Storage` gains `iso_week` on review upsert, `run_id` on `save_filter_audits_batch`, `save_theme_assignments`, `set_run_low_signal`, `save_artifact('scrub_report', …)` | D0.2 |
| `app_review_insights/normalize/pipeline.py` | compute `iso_week` from `review_date` per admitted record; pass `run_id` into rejected audits; persist `total_audit_counts` as a `scrub_report` artifact instead of discarding | D0.2 |
| `app_review_insights/orchestrate/pipeline.py` (window stage) | persist the already-computed `is_low_signal` to `runs.low_signal` | D0.2 |
| `app_review_insights/orchestrate/pipeline.py` (cluster stage) | after `storage.save_theme_set(themes)`, explode each theme's `member_review_ids` into `theme_assignments` rows | D0.2 |
| `app_review_insights/orchestrate/…` (`RunManager.advance_stage`) | *(optional)* append to `run_stages` alongside the in-place update — unlocks M-19 durations | D0.2 (opt.) |
| Scheduler / workflow that runs the pipeline | add follow-on step `python -m dashboard.postrun` (arch §4.1) | D1 |

Nothing else in the pipeline changes. No stage is added, reordered, or removed.

### 1.3 Migration ledger (applied in order by `postrun.py`; arch §3.3)

| File | Contents | Backfill script |
|---|---|---|
| `migrations/0001_schema_migrations.sql` | the ledger table itself | — |
| `migrations/0002_reviews_iso_week.sql` | design §3.2a: column + `ix_reviews_week`, `ix_reviews_version` | `backfill_iso_week.py` (idempotent: fills NULLs only, `date.isocalendar()`) |
| `migrations/0003_theme_assignments.sql` | design §3.2b | `backfill_assignments.py` (explode historical `member_review_ids` JSON) |
| `migrations/0004_theme_lineage.sql` | design §3.2c | — (populated by postrun lineage) |
| `migrations/0005_actions.sql` | design §3.2d | — |
| `migrations/0006_recommendations.sql` | design §3.2e | — |
| `migrations/0007_pipeline_observability.sql` | design §3.2f: `runs.low_signal`, `filter_audit.run_id`, optional `run_stages` | — |
| `migrations/0008_fts5.sql` *(D2)* | FTS5 virtual table over `reviews(title, text)` | initial index build in postrun |

Views (`views.sql`) are not migrations — they are re-applied idempotently
(`CREATE VIEW IF NOT EXISTS`, drop-and-recreate on version bump) every postrun.

---

## Phase D-pre — Taxonomy Label Tightening *(optional but recommended, before D0)*

**Goal:** Stop freezing near-synonymous labels into canonical history. The live DB shows
"Trading Experience" / "Trading Issues" / "Trade Execution Issues" / "User Experience"
as separate themes, and retried runs relabel the same cluster differently (design §17,
§6 upstream caveat). Lineage can absorb some churn; it cannot rescue a taxonomy that
produces interchangeable catch-alls.

**Depends on:** nothing.

**Tasks:**
- Tighten the label prompt in `app_review_insights/cluster/reconcile.py`
  (`propose_label`): require labels to name a **user problem area**, not an experience
  adjective; provide the existing taxonomy as *negative* examples when proposing novel
  labels ("must be distinguishable from: …").
- Review `cluster/taxonomy.py` seed list for overlap; merge/rename near-synonyms once,
  now, while there is no lineage history to preserve.
- Dry-run the cluster stage on the current window; eyeball that the ≤5 labels are
  mutually distinguishable.

**Exit criteria:** two consecutive dry-runs over the same window produce label sets a
reviewer maps 1:1 without guessing.

**Effort:** 0.5 day. **Skippable** — but if skipped, expect more manual re-links in the
ops queue later; the system still works.

---

## Phase D0 — Foundations: Migrations, Pipeline Touches, Metric Layer

**Goal:** Everything below the pages: schema additions applied and backfilled on the
live DB, the five pipeline touches shipped, the two-connection data layer, the complete
metric catalog (every M-xx) behind guards, lineage, contracts, and the postrun
orchestrator — all proven against a fixture DB with golden values.

**Depends on:** D-pre (optional). **Blocks: everything.**

This is the phase where the as-built ground truths (design §3.0) either get encoded
correctly or poison every later number. Build order within the phase matters; each
workstream below is a prerequisite for the next.

### D0.1 — Package bootstrap + data access layer (day 1)

- Create `dashboard/` package: `db.py`, `migrations/`, `views.sql`, `tests/`;
  add `streamlit`/`plotly` to `pyproject.toml` (arch §7.1 — no other new deps).
- `db.py`: `ReadOnlyDB` (`file:…?mode=ro`, WAL-aware) and `GuardedWriter` with the
  statement allowlist — `INSERT/UPDATE actions`, `INSERT/UPDATE recommendations`,
  `INSERT/UPDATE/DELETE theme_lineage`, plus migration DDL when invoked from
  `postrun.py`; anything else raises `WritePathViolation` (arch §2.1, ADR-5).
- Migration runner (apply-in-order, transactional, ledger-recorded) + idempotent view
  application (arch §2.2, §3.3).
- Consolidation note: new tests live under `dashboard/tests/`, not a third root-level
  scatter (the repo already has stray root `test_*.py`).

### D0.2 — Pipeline touches (days 1–2)

Implement §1.2's table exactly. Specifics that will bite if missed:

- `iso_week` must come from `review_date` via `date.isocalendar()` — **not**
  `strftime('%W')` (design §3.2a) — and be written in `normalize/pipeline.py`'s persist
  path so future runs never produce NULLs.
- `theme_assignments` writes happen in the cluster stage right after
  `storage.save_theme_set(themes)` in `orchestrate/pipeline.py`, exploding
  `member_review_ids`; the write is `INSERT OR IGNORE` so a resumed stage is a no-op.
- `runs.low_signal` is persisted in the window stage from the `is_low_signal` the stage
  already computes and currently discards.
- `scrub_report`: `normalize/pipeline.py` already returns `total_audit_counts`; persist
  it as an `artifacts` row (`artifact_type='scrub_report'`, JSON content) keyed to the
  run. Gates M-21.
- Run the **backfills against a copy of the live DB first**, verify (DQ-5 sample;
  assignment counts vs `member_count` per run = DQ-1), then against the real DB.

### D0.3 — Fixture generator + golden values (days 2–3)

`dashboard/tests/fixtures/make_db.py` per design §12.1 — seeded, deterministic, and
**as-built-faithful**: UUID `run_<hex32>` ids; multiple runs per week including one
failed-run + completed-retry week with differently-labeled duplicate theme sets; rolling
8–12-week windows (assignments overlap weeks); `app_store_in`/`play_store_in` sources;
`member_count` column naming; 16 weeks; 2-week Play gap; label rename at W22; new theme
at W28; −0.5★ version regression at W26; low-signal W20 (n=14); action accepted W25 on
a decaying theme. Hand-compute `tests/golden.json` including worked example G-1
(priority = 0.255, design §5.3).

The fixture DB is also the dev database from here on
(`DASHBOARD_DB=dashboard/tests/fixtures/out.db`, arch §8) — every later phase's visual
pass runs against it.

### D0.4 — Guards + metrics (days 3–4)

- `guards.py`: `MIN_N` config table, the two-signal `low_signal(week)` resolver
  (pipeline window flag OR weekly N < 30 — design §7.2), clamps, and the `Guarded[T]`
  wrapper (`OK | LOW_SIGNAL | TOO_SMALL | TOO_EARLY | UNRATED | NOT_RECORDED`, with
  `why`) — raw values unreachable when a guard trips (arch §2.3, D-C4).
- `views.sql`: `v_canonical_run`, `v_weekly_volume` (source values
  `app_store_in`/`play_store_in`!), `v_weekly_health`, `v_theme_week` (canonical-run
  **and** same-week joins — the double-count guard, design §5.3).
- `metrics.py`: every M-01..M-24 as a typed function; week→run resolution only here;
  layer-2 comparisons (WoW, 4-week baselines with median-for-volume / mean-for-health,
  release splits) with low-signal exclusions applied once. M-19 durations and M-21
  return `NOT_RECORDED` until their gated sources exist.

### D0.5 — Lineage (day 4)

`lineage.py` per design §6 / arch §2.4: normalize (lowercase, strip punctuation,
singularize, drop filler tokens) → exact → fuzzy token-set similarity (stdlib `difflib`;
`rapidfuzz` only if fixture accuracy demands) over the last 8 canonical runs →
mint new. Ambiguous (≥ 0.85, margin < 0.10) links flagged for the ops queue. Executes in
postrun, not in the cluster stage (arch ADR-7).

### D0.6 — Contracts + postrun orchestrator (day 5)

- `contracts.py`: DQ-1..DQ-8 as independent `ContractResult`s (design §3.4).
- `postrun.py`: `python -m dashboard.postrun [--week W]` — migrations → views →
  canonical-run resolution → lineage → contracts → (rules from D1; no-op stub now) —
  idempotent end to end (arch §2.9, §4.1). Wire nothing into the scheduler yet; that
  lands with D1 when postrun produces something user-visible.

**Key modules/files:** `dashboard/db.py`, `dashboard/migrations/0001–0007`,
`dashboard/views.sql`, `dashboard/guards.py`, `dashboard/metrics.py`,
`dashboard/lineage.py`, `dashboard/contracts.py`, `dashboard/postrun.py`,
`dashboard/tests/fixtures/make_db.py`, `dashboard/tests/golden.json`; pipeline touches
per §1.2.

**Exit criteria:**
- All migrations + backfills applied to the live DB; DQ-1..8 green on it (or, where a
  contract legitimately cannot pass yet — e.g. DQ-4 before the first postrun lineage —
  documented as pending, not failing).
- Every M-xx reproduces `golden.json` on the fixture DB, including G-1 = 0.255.
- A full pipeline run on a scratch DB exercises all five touches (iso_week set,
  assignments written, low_signal persisted, filter_audit stamped, scrub_report saved).
- `postrun` runs twice in a row → second run is a byte-identical no-op.

**Evals (design §12.2):** `test_metrics_golden`, `test_guards` (boundary pairs),
`test_lineage`, `test_canonical_run`, `test_contracts`, `test_write_paths`.

**Effort:** 4–5 days.

---

## Phase D1 — Pulse + Rules Engine Core

**Goal:** The home page a leader can read in 2 minutes with zero clicks, fed by the
first four recommendation rules — the dashboard leads with judgments, not charts
(design §9.1).

**Depends on:** D0.

**Tasks:**
- `rules.py` framework (arch §2.6): `Rule.evaluate(ctx: MetricsContext) → list[Card]`,
  `suppress` (2-week dismissal cooldown per (rule, theme)), `rank` (crit > warn > info >
  good; M-11 within class), alert budget 5 + collapse. `MetricsContext` built only from
  guarded `metrics.py` calls; low-signal week ⇒ `[]` (design §8.2).
- Implement **R-NEW, R-ACCEL, R-VOL, R-COV** with config thresholds; persist via
  `INSERT OR IGNORE` under the week-keyed UNIQUE (design §8.3).
- Wire `rules` stage into `postrun.py`; add the scheduler follow-on step (§1.2 last row)
  and the startup self-heal (postrun runs when a canonical run is newer than the latest
  recommendations week — arch §2.9).
- `app.py` shell: sidebar (7 pages, stubs allowed), global week selector defaulting to
  latest canonical week, **query-param serialization** of all filter state
  (design §10.1), cache epoch = (db mtime, latest canonical week) (arch §2.7).
- Shared render helper mapping `Guarded[T]` states to the design-§9 component states
  (loading / empty-with-unlock-copy / low-signal hatch / "n too small" / DQ banner) —
  built once here, reused by every page.
- **Pulse page**, zones 1–7 (design §9.1): status ribbon (M-19/M-23), KPI strip with
  WoW + sparklines, recommendations feed (dismiss / create-action → D3 table exists
  after 0005 migration; wire status writes through GuardedWriter), theme priority board
  (M-08..M-12, components always visible per design §10.2), top-3 detail cards (theme
  bullet parsed from the week's `markdown_note` artifact — `themes` has no description
  column), health trend with release markers + coverage ribbon + hatched low-signal
  bands, artifact footer links.
- Chart conventions module (semantic palette, release markers, coverage ribbon, hatched
  bands — design §10.3) as shared Plotly helpers, not per-page styling.

**Key modules/files:** `dashboard/rules.py`, `dashboard/app.py`,
`dashboard/pages/1_pulse.py`, shared `dashboard/ui.py` (render helper + chart
conventions), scheduler workflow edit.

**Exit criteria:**
- Fire/silent fixture pairs green for the four rules; a low-signal week yields zero
  cards; re-running postrun re-fires nothing.
- Leadership zero-click test on the fixture DB: zones 1–3 alone answer "are we okay?"
  (design §2, §9.1) — verified in the phase's visual pass.
- Any Pulse state is reproducible from its URL alone.

**Evals:** `test_rules_fire`/`test_rules_silent` (R-NEW/R-ACCEL/R-VOL/R-COV),
`test_rule_lifecycle` (cooldown, uniqueness, budget collapse), visual pass per
design §12.3.

**Effort:** 2–3 days.

---

## Phase D2 — Themes Explorer + Voice of Customer + Exports

**Goal:** Q2 ("is it getting better or worse?") and Q4 ("what evidence do I take to
stakeholders?") answered end to end — trends over lineage, searchable verbatims, and a
validated one-click quote pack.

**Depends on:** D0 (lineage, metrics); D1's `ui.py` helpers (soft — can stub).

**Tasks:**
- `migrations/0008_fts5.sql` + initial build + incremental refresh in postrun
  (new `reviews` since last indexed `created_at`; arch §2.2).
- **Themes explorer** (design §9.2): left rail of all canonical themes (sort by
  priority/share/severity/age, small-multiple share trendlines with hollow-zero
  semantics and label-rename markers per design §5.3); right detail — share+severity
  dual-axis trend, M-13-vs-M-05 histogram, paginated member-review table, lineage
  history with match method/score and ambiguous flags, linked actions timeline.
- **Voice of Customer** (design §9.5): FTS5 search + filters (theme, rating, version,
  source, storefront, week range); result cards with chips, copy button, and
  substring-validation badge; **quote basket** in session state.
- `exports.py` (arch §2.8): compose pack → substring-validate every quote via the
  pipeline's validator (rejects surfaced to the PM, not dropped) →
  `google_docs_append` → optional, separately-confirmed `gmail_draft_email`.
  `ALLOWED_MCP_TOOLS = {"google_docs_append", "gmail_draft_email"}` — `gmail_send_email`
  absent by name (D-C3).
- MCP failure handling: basket preserved in session, retryable error card, nothing
  partially published (arch §5.3).

**Key modules/files:** `dashboard/pages/2_themes.py`, `dashboard/pages/5_voc.py`,
`dashboard/exports.py`, `dashboard/migrations/0008_fts5.sql`.

**Exit criteria:**
- Support-persona test on the fixture DB: 3 representative quotes for a named issue in
  under a minute (design §2).
- Export produces a real Doc via MCP against a test document; a tampered quote is
  rejected end to end.
- Theme trend lines survive the W22 label rename (continuity via canonical id, rename
  marker shown) and the W28 new theme shows "new", not a fake trend arrow.

**Evals:** `test_quote_export` (substring validation, tamper rejection,
`gmail_send_email` grep over `dashboard/`), FTS5 smoke in `test_metrics_golden`
extension, visual pass.

**Effort:** 2–3 days.

---

## Phase D3 — Releases + Actions Tracker + Remaining Rules

**Goal:** Q3 ("did our last release help or hurt?") and Q5 ("did the actions we
committed to work?") — the release verdict table and the payoff chart, plus the three
rules that close the action loop.

**Depends on:** D0; D1 (rules framework, Pulse "create action" entry point).

**Tasks:**
- **Releases page** (design §9.4): version table sorted by first-seen — N, per-source
  coverage % (design §5.4), M-14, M-15 verdict chips (improved / regressed / neutral /
  **too early** via guards); selected version → M-16 diverging bars, M-18 cohort trend,
  M-17 uptake stack.
- **Actions tracker** (design §9.6): full table (text, theme, week, status, age);
  status write path `proposed → accepted → in_progress → done/dropped` through
  GuardedWriter; manual "add action" form; **the payoff view** — linked theme's
  M-08/M-09 trend since the action week, annotated with the action date.
- Implement **R-REG, R-STALE, R-RECOV** (design §8.1) in `rules.py`; R-REG must respect
  the N ≥ 20-both-sides guard (no card on "too early"); R-RECOV requires the ≥ 2-week
  sustained drop.
- Wire Pulse's "create action" (D1) to the tracker: insert `status='accepted'`, mark
  card `actioned` (design §8.3).

**Key modules/files:** `dashboard/pages/4_releases.py`, `dashboard/pages/6_actions.py`,
`dashboard/rules.py` (extended).

**Exit criteria:**
- Fixture's engineered W26 regression (−0.5★) produces exactly one R-REG with correct
  trigger numbers; the adjacent under-N fixture stays silent ("too early" chip instead).
- Payoff chart renders the W25 action annotation and the subsequent share decay from
  the fixture; the decayed theme earns an R-RECOV after 2 sustained weeks.
- A `proposed` action aged ≥ 3 weeks on a still-top-3 theme fires R-STALE; bumping its
  status clears it next evaluation.

**Evals:** `test_rules_fire`/`test_rules_silent` (R-REG/R-STALE/R-RECOV pairs),
`test_rule_lifecycle` (actioned transition), `test_write_paths` (action inserts/updates
only through the allowlist), visual pass.

**Effort:** 2 days.

---

## Phase D4 — Ratings Page, Pipeline Health, Hardening, Deploy

**Goal:** The operator surface, the remaining analytics page, every component state
polished, and a deployed URL behind auth. R-QUIET ships here too (it needs the full
card landscape to define "no crit/warn this week").

**Depends on:** D0–D3.

**Tasks:**
- **Ratings & volume page** (design §9.3): M-01/M-06 combo chart with release markers +
  coverage ribbon; M-07 star-share heatmap; source/storefront/locale splits (locale
  split cross-links to M-20 as the admission-filter audit).
- **Pipeline Health page** (design §9.7): run history grouped by `iso_week` (all runs,
  canonical marked, resume hints per runbook); per-stage durations only if `run_stages`
  shipped, else status-only; M-20 funnel ("≈", excl. duplicates) reconciling to M-02;
  M-21 scrub trend (or "not recorded"); M-22 Groq gauges vs 1,000 TPM / 100,000 TPD /
  ≤3 calls; M-23 coverage calendar; M-24 MCP history; DQ-1..8 results; **ambiguous
  lineage queue with the manual re-link control** (arch §4.4).
- Implement **R-QUIET**; final `rank`/collapse behavior across all eight rules.
- States polish: replace D1-era spinners with skeletons; verify all five design-§9
  common states on every page against the fixture DB (including the cold-start
  "unlocks after N more weekly runs" empty copy — design §14).
- Timing logs around `metrics.py` (the design-§13 materialization trigger's
  measurement); log p95 per page.
- **Deploy:** Dockerfile (Streamlit, mounted DB volume), Railway service alongside the
  MCP server, Railway/Cloudflare Access (or password gate) in front (arch §9);
  `DASHBOARD_DB` env wiring; smoke test against production DB copy.
- **Runbook additions** (extends `../pipeline/runbook.md`): postrun invocation +
  self-heal behavior, migration apply/verify, weekly 1-minute ambiguous-queue review,
  backup note (dashboard objects rebuildable via postrun).

**Key modules/files:** `dashboard/pages/3_ratings.py`, `dashboard/pages/7_ops.py`,
`dashboard/rules.py` (R-QUIET), `Dockerfile.dashboard`, runbook edits.

**Exit criteria:**
- Funnel reconciles to M-02 on both fixture and live DB (within the documented "≈"
  approximation); Groq gauges match raw `llm_usage` sums.
- Manual re-link on the fixture's ambiguous pair updates `theme_lineage` only and
  trends rebuild on next read; `themes` byte-identical before/after.
- Full test suite green (`test_write_paths` and the `gmail_send_email` grep as the
  final gates); p95 page render < 2 s against the live DB.
- Deployed URL reachable only through auth; a pipeline run on the deployed volume
  advances the freshness banner without a dashboard restart.

**Evals:** remaining `test_rules_*` (R-QUIET), full-suite pass, release-gate scorecard
(all deterministic gates + manual visual pass per page — design §12.3).

**Effort:** 2 days.

---

## 2. Milestone Summary

| Milestone | Phases | Outcome |
|---|---|---|
| **DM0 — Honest numbers** | D-pre, D0 | Live DB migrated + backfilled; every M-xx golden-tested; lineage, contracts, postrun in place; volume/health history lights up immediately |
| **DM1 — The 2-minute answer** | D1 | Pulse + 4 rules deployed to the fixture standard; leadership zero-click test passes |
| **DM2 — Evidence machine** | D2 | Theme trends over lineage; searchable verbatims; validated quote packs via MCP |
| **DM3 — Closed loop** | D3 | Release verdicts; action tracker with the payoff chart; insight→commitment→confirmation rules live |
| **DM4 — Production** | D4 | Ops page, all 8 rules, hardening, deployed behind auth, runbook updated |

**Rough total effort (solo):** 12–15 working days ≈ **2.5–3 weeks** (design §14),
plus 0.5 day for D-pre. Front-loaded risk is entirely in D0 — grain correctness and
backfill fidelity; every later phase is display and rules on top of tested numbers.

**Cold-start reminder (design §14):** after DM0, volume/health trends show ~6 weeks of
backfilled history immediately; theme trends, baselines, and most rules accumulate from
the first post-D0 weekly run and reach full power ~4 weeks later. This is expected and
is what the empty-state copy must say.

---

## 3. New Risks Introduced by This Plan (beyond design §17)

| Risk | Impact | Mitigation |
|---|---|---|
| Backfill against the live DB corrupts real data | Loss of the only production history | D0.2 protocol: run on a copy first, verify DQ-5/DQ-1 on the copy, then live; backups per runbook before migrating; migrations additive-only so worst case is dropping dashboard objects |
| Pipeline touches regress the pipeline | Weekly note breaks — the one thing that must not | Touches are additive writes with paired tests; a full scratch-DB pipeline run is a D0 exit criterion; one-way dependency means dashboard bugs cannot propagate back |
| Golden values computed wrong by hand | Tests enshrine a wrong formula | G-1 worked example is double-computed (spreadsheet + code) before freezing `golden.json`; METRIC_VERSION bump rule (design §4) if any formula changes later |
| Fixture drifts from as-built schema | Tests pass, production breaks | `make_db.py` builds via the **pipeline's own `Storage` class** where possible, not raw SQL — schema drift then breaks fixtures loudly |
| D1–D3 interleaving tempts page-local SQL "just this once" | One-formula-home erodes | Import-graph check (pages must not import `db.py`) run in CI from D1 onward |
| Streamlit query-param/caching quirks burn UI time | D1 overruns | Cache-epoch + query-param plumbing is isolated in `app.py`/`ui.py` in D1 and reused; if Streamlit fights back, degrade to coarser caching — correctness lives in `metrics.py`, not the cache |

---

## 4. Definition of Done (whole project)

1. All design-§12.2 suites green in CI, including the two safety gates
   (`test_quote_export`, `test_write_paths`).
2. Release-gate scorecard (design §12.3): manual visual pass of all 7 pages against the
   fixture DB — every common state sighted, no black-box numbers (design §10.2 spot
   check: pick any number on any page and trace it to an M-xx and its guard).
3. D-C1..D-C8 traceability holds as built (arch §11 mechanisms in place, not just
   documented).
4. Deployed, authenticated, and the next real weekly pipeline run flows through postrun
   to a fresh Pulse without operator intervention.
