# App Review Analyst Agent — PM Dashboard Design

> Design specification for an analytics dashboard built **on top of** the existing weekly
> pipeline (architecture.md) and its SQLite store. The weekly Doc + Gmail draft remain the
> push artifact; the dashboard is the **pull/drill-down surface** that answers *why*,
> *what changed*, and *what to do next*.
>
> Status: **Design v3 / pre-implementation.**
> Companion docs: [`architecture.md`](./architecture.md) (dashboard structure — modules,
> flows, enforcement mechanisms), [`implementationplan.md`](./implementationplan.md)
> (phase-wise build order D-pre/D0–D4), [`edgecases.md`](./edgecases.md) (edge-case
> catalog), [`evals.md`](./evals.md) (evaluation framework — §12 here is its outline),
> plus the pipeline's
> [`architecture.md`](../pipeline/architecture.md), [`implementationplan.md`](../pipeline/implementationplan.md), [`evals.md`](../pipeline/evals.md), [`runbook.md`](../pipeline/runbook.md).
>
> **v2 changes:** concrete DDL for all schema additions; SQL view definitions; a formal
> metric catalog with IDs, edge cases, and display rules; statistical guard policy (§7);
> theme lineage matching algorithm (§6); rule engine pseudocode and lifecycle (§8);
> per-page component inventories with states (§9); testing/evals plan (§12); performance
> and operations (§13). Section numbering is new — v1 references map via the document map.
>
> **v3 changes (as-built reconciliation):** every definition re-verified against the live
> `app_review_insights.db` and `app_review_insights/` source. New §3.0 records the four
> ground truths that v2 got wrong: run identity is a UUID with many runs per week (not
> the ISO week); themes are clustered over a rolling 8–12-week window (not the week);
> the embedder is per-batch TF-IDF (so §6 lineage now uses fuzzy label matching, not
> embeddings); and a short list of small pipeline touches **is** required (v2 claimed
> none). §3.1 now lists actual columns; §5.3 theme metrics are redefined as weekly
> slices of the canonical run; §7.2 reconciles the two low-signal definitions; DQ
> contracts, fixtures, phases, and risks updated to match.

---

## 0. Document Map

| § | Contents | Read if you are… |
|---|---|---|
| 1–2 | Purpose, personas, PM questions | anyone |
| 3 | Data foundation: existing tables, new DDL, honesty constraints, data contracts | building D0 |
| 4 | Analytics framework and metric governance | building D0 |
| 5 | Metric catalog (formulas, SQL, edge cases) | building D0 |
| 6 | Theme lineage algorithm | building D0 |
| 7 | Statistical guards | building D0/D1 |
| 8 | Recommendations engine | building D1/D3 |
| 9 | Page-by-page spec | building D1–D4 |
| 10 | Cross-cutting UX conventions | building D1–D4 |
| 11 | Architecture and module layout | building D0–D4 |
| 12 | Testing and evals | every phase |
| 13 | Performance and operations | building D4 |
| 14 | Build phases | planning |
| 15–17 | Traceability, non-goals, risks, glossary | reviewing |

---

## 1. Purpose & Positioning

The pipeline already produces a ≤250-word weekly pulse. What it deliberately does **not**
do (architecture §8 non-goals) is week-over-week trends, historical comparison, or any
visualization — yet the SQLite store accumulates everything needed for exactly that:
cumulative `reviews`, per-run `themes`, `runs` checkpoints, `filter_audit`, `llm_usage`.

**The dashboard's job:** convert that accumulated history into ranked, decision-ready
answers for a PM. Every widget must answer one of these five questions, or it doesn't ship:

| # | PM question | Dashboard answer | Spec |
|---|---|---|---|
| Q1 | What is hurting users most *right now*? | Theme priority ranking | §5.3, §9.1 |
| Q2 | Is it getting better or worse? | WoW trends over theme lineage | §5.3, §6, §9.2 |
| Q3 | Did our last release help or hurt? | Version analytics with N-guards | §5.5, §9.4 |
| Q4 | What evidence do I take to stakeholders? | Verbatim quote explorer + MCP export | §9.5 |
| Q5 | Did the actions we committed to work? | Action tracker tied to theme trends | §9.6 |

**Anti-goals:** vanity metrics (word clouds, raw counters with no comparison), real-time
anything (the pipeline is weekly batch — the dashboard refreshes when a run completes),
and any metric the schema cannot honestly support (§3.4).

---

## 2. Users, Jobs, Cadence

| Persona | Job to be done | Primary pages | Cadence | Success looks like |
|---|---|---|---|---|
| **PM / Growth** | Triage, prioritize, justify roadmap items | Pulse, Themes, Releases, Actions | Weekly deep-dive (~20 min) | Walks into planning with a ranked list + evidence |
| **Support** | Align macros/messaging with live complaints | Voice of Customer, Themes | Ad hoc lookup (~2 min) | Finds 3 representative quotes for an issue in under a minute |
| **Leadership** | Health check without reading reviews | Pulse only (KPI strip + top-3 + recs) | 2-min scan | One screen answers "are we okay?" |
| **Operator (you)** | Trust the data; catch pipeline decay | Pipeline Health | Post-run check (~1 min) | Sees at a glance the run succeeded and coverage is intact |

Design consequence: the Pulse page must be self-sufficient for leadership (no clicks
required), while every element on it deep-links for the PM.

---

## 3. Data Foundation

### 3.0 As-built ground truth (verified against the live DB and code)

Everything in §3–§8 is written against the schema as it exists in
`app_review_insights/storage/schema.sql` and the behavior of the shipped stages — not an
idealized pipeline. Four facts shape every definition below:

1. **`run_id` is a UUID, not the ISO week.** Runs are `run_<hex32>` with `iso_week` as a
   separate column, and one week accumulates many runs (retries and failures — the live DB
   has nine W28 runs, several carrying their own duplicate theme sets). Definition used
   throughout: the **canonical run** of a week is the most recent run for that `iso_week`
   with `stage = 'done' AND status = 'completed'`. All theme analytics read canonical runs
   only; everything with weekly identity (recommendations, actions, lineage) keys on
   `iso_week`, keeping `run_id` as provenance.

   ```sql
   -- SQLite bare-column semantics: MAX(timestamp) selects the row the
   -- other columns come from.
   CREATE VIEW v_canonical_run AS
   SELECT iso_week, run_id, MAX(timestamp) AS completed_at
   FROM runs
   WHERE stage = 'done' AND status = 'completed'
   GROUP BY iso_week;
   ```

2. **Themes are clustered over a rolling 8–12-week window, not the week's reviews**
   (`window/select.py` clamps `window_weeks` to 8–12). `themes.member_count` therefore
   counts members across the whole window — it is a *window-grain* number and must never
   be divided by a weekly denominator. Weekly theme metrics (§5.3) are instead computed
   as **weekly slices**: the canonical run's `theme_assignments` restricted to reviews
   whose own `iso_week` is the week being measured.

3. **The embedder is per-batch TF-IDF** (`cluster/embed.py`, `LocalTfIdfEmbedder` —
   `fit_transform` on each batch). Vectors from different runs share no vector space, so
   cross-run cosine matching is meaningless; `themes` also has no `description` column.
   Lineage (§6) therefore matches on normalized + fuzzy label similarity, not embeddings.

4. **A short list of pipeline touches IS required** (v2's "no pipeline changes" claim was
   wrong). Exhaustively, all additive, none changing the DAG or any artifact:
   - write `reviews.iso_week` at ingest (+ one-time backfill from `review_date`);
   - persist `theme_assignments` rows in the cluster stage (explode `member_review_ids`);
   - persist `runs.low_signal` in the window stage (currently computed and discarded);
   - stamp `filter_audit.run_id` on new rows (historical rows stay NULL);
   - persist the normalize stage's `total_audit_counts` as a `scrub_report` artifact
     (currently returned and discarded — gates M-21);
   - *(optional, gates per-stage durations in M-19)* append to a `run_stages` log.

### 3.1 Existing tables (as-built)

Columns are verbatim from `schema.sql`; "gotchas" are observed properties of the live data.

| Table | Actual columns | Dashboard-usable signal | Gotchas |
|---|---|---|---|
| `reviews` | review_id PK, source, original_id, title, text (scrubbed **before** persist — normalize stage), rating INTEGER nullable, review_date, app_version nullable, storefront, locale, created_at | The entire analytical base | No run linkage and no `ingested_at` (use `created_at`); source values are `app_store_in` / `play_store_in` |
| `themes` (per run) | theme_id PK, run_id, label, member_count, member_review_ids (JSON array in TEXT) | Theme analytics, after §3.2b explodes membership | No `description`/`size`/`avg_rating` columns; `member_count` is window-grain (§3.0.2); duplicated across retried runs — read via canonical run only |
| `runs` | run_id PK (UUID), iso_week, stage, status, timestamp, output_pointer | Freshness stamp; canonical-run resolution | **One row per run, `stage`/`status` overwritten in place** — no checkpoint history, so no per-stage durations without §3.2f; no low-signal column until §3.2f |
| `filter_audit` | review_id PK, reason, created_at (**no text** — C7) | Admission funnel (approximate) | No run_id, no counts — one row per rejected review, ever; reasons in code: too_short, has_emoji, hindi_language, pii_quarantine; **duplicates are silently absorbed by upsert, never audited**; weekly attribution via `created_at` until §3.2f |
| `llm_usage` | id, ts, minute_bucket, day_bucket, tokens_used, request_count | Groq budget gauges | Not linked to run_id; attribute to runs by timestamp overlap |
| `artifacts` | artifact_id PK, run_id, artifact_type, content | Footer links, run meta | Observed types: `markdown_note`, `run_summary`, `gmail_draft_id`, `gmail_sent_id`; Play-export failure is recorded as a `run_meta` artifact with `play_failed=True`; there is no dedicated doc-URL column — resolve from content by type |

### 3.2 Schema additions — DDL

All additive; none change the pipeline DAG. Items (a), (b), and (f) are the pipeline
touches from §3.0.4 — small writes added to stages that already exist. Apply as a
versioned migration per the Phase 1 convention (hand-rolled SQL).

**(a) `iso_week` on `reviews`.** SQLite's `strftime('%W', …)` is *not* ISO 8601 week
numbering. Normalize writes `iso_week` via Python `date.isocalendar()` from `review_date`
at persist time; a one-time backfill script does the same for the ~1,400 existing rows
(this immediately unlocks §5.1–§5.2 history back to the earliest stored review):

```sql
ALTER TABLE reviews ADD COLUMN iso_week TEXT;          -- 'YYYY-Www', backfill once
CREATE INDEX ix_reviews_week ON reviews(iso_week);
CREATE INDEX ix_reviews_version ON reviews(app_version);
```

**(b) Theme membership as rows.** The cluster stage already computes
`member_review_ids`; it additionally writes them relationally so SQL can join them.
Historical runs are backfillable by exploding the stored JSON arrays. Because run windows
overlap (§3.0.2), the same review legitimately appears under multiple runs — **every
analytical query filters `run_id` through `v_canonical_run`**:

```sql
CREATE TABLE theme_assignments (
  run_id     TEXT NOT NULL REFERENCES runs(run_id),
  theme_id   TEXT NOT NULL REFERENCES themes(theme_id),
  review_id  TEXT NOT NULL REFERENCES reviews(review_id),
  PRIMARY KEY (run_id, theme_id, review_id)
);
CREATE INDEX ix_ta_review ON theme_assignments(review_id);
CREATE INDEX ix_ta_theme  ON theme_assignments(theme_id);
```

**(c) Theme lineage** (algorithm in §6 — fuzzy label matching, per §3.0.3):

```sql
CREATE TABLE theme_lineage (
  theme_id            TEXT PRIMARY KEY REFERENCES themes(theme_id),
  canonical_theme_id  TEXT NOT NULL,
  label               TEXT NOT NULL,
  match_method        TEXT NOT NULL CHECK (match_method IN ('exact','fuzzy','manual','new')),
  match_score         REAL,               -- normalized similarity when method='fuzzy'
  first_seen_week     TEXT NOT NULL       -- iso_week whose canonical run minted the id
);
CREATE INDEX ix_tl_canonical ON theme_lineage(canonical_theme_id);
```

**(d) Actions.** Rows are created dashboard-side only — "create action" on a
recommendation card (§8.3) or manual add in the tracker (§9.6); the pipeline never
writes this table (the as-built summarizer produces the note, not action records).
Weekly identity is `iso_week`; `run_id` is provenance:

```sql
CREATE TABLE actions (
  action_id           TEXT PRIMARY KEY,
  iso_week            TEXT NOT NULL,      -- week the action was proposed
  run_id              TEXT NOT NULL REFERENCES runs(run_id),   -- provenance
  canonical_theme_id  TEXT NOT NULL,
  text                TEXT NOT NULL,
  status              TEXT NOT NULL DEFAULT 'proposed'
                      CHECK (status IN ('proposed','accepted','in_progress','done','dropped')),
  created_at          TEXT NOT NULL,
  updated_at          TEXT NOT NULL
);
```

**(e) Recommendations** (rule engine output, §8). Uniqueness is per **week**, not per
run — a W28 retry must not re-fire W28's cards:

```sql
CREATE TABLE recommendations (
  rec_id              TEXT PRIMARY KEY,
  iso_week            TEXT NOT NULL,
  run_id              TEXT NOT NULL REFERENCES runs(run_id),   -- provenance
  rule_id             TEXT NOT NULL,
  canonical_theme_id  TEXT NOT NULL DEFAULT '-',  -- '-' sentinel for non-theme rules
                                                  -- (R-VOL, R-COV): SQLite UNIQUE
                                                  -- treats NULLs as distinct, so NULL
                                                  -- would not dedupe (edgecases §7.11)
  payload_json        TEXT NOT NULL,      -- trigger numbers, rendered copy
  status              TEXT NOT NULL DEFAULT 'new'
                      CHECK (status IN ('new','seen','dismissed','actioned')),
  created_at          TEXT NOT NULL,
  UNIQUE (iso_week, rule_id, canonical_theme_id)
);
```

**(f) Pipeline-observability columns** (rest of §3.0.4):

```sql
ALTER TABLE runs         ADD COLUMN low_signal INTEGER;  -- 0/1, window stage writes it
ALTER TABLE filter_audit ADD COLUMN run_id TEXT;         -- stamped on new rows only

-- Optional; unlocks per-stage durations (M-19). Append-only log written by
-- RunManager.advance_stage alongside its existing in-place update.
CREATE TABLE run_stages (
  run_id  TEXT NOT NULL REFERENCES runs(run_id),
  stage   TEXT NOT NULL,
  status  TEXT NOT NULL,
  ts      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_rs_run ON run_stages(run_id);
```

The normalize stage additionally persists its `total_audit_counts` dict (already
computed, currently discarded) as a `scrub_report` artifact — this gates M-21.

**Deliberately deferred:** `metrics_weekly` materialization. Start with views (§5);
materialize only when the §13 performance trigger fires.

### 3.3 Honesty constraints — what the dashboard must NOT claim

- **No sentiment scores.** There is no sentiment model (architecture §8). Use the
  rating-derived health score (M-04) and label it as such everywhere: *"review health
  (rating-derived)"*. Never render a "sentiment" axis.
- **No device/OS analytics.** Public exports don't carry device data. `app_version`,
  `source`, `storefront`, `locale` are the only dimensions. Period.
- **Coverage is partial and must be visible.** App Store RSS is a rolling capped feed;
  Play depends on operator exports and can be absent (architecture §9). Every trend chart
  carries a **coverage ribbon** (which sources contributed per week) so a volume dip is
  never misread as a demand dip.
- **Low-signal weeks are flagged, not hidden.** The pipeline's sparse-data guard
  propagates: metrics render with a "low signal" badge, are drawn hatched on trends, and
  are excluded from baselines and alerts (§7.2).
- **Only scrubbed text is displayed.** The dashboard reads the same post-scrub `text` the
  pipeline persists; `filter_audit` contains no text. No new PII surface (C7 holds by
  construction).
- **Ratings are ordinal, not cardinal.** Averages are shown because PMs expect them, but
  every average is paired with the distribution (M-05) at one click or hover.

### 3.4 Data quality contracts

A `contracts.py` check runs after each pipeline run (and on dashboard start); failures
render a red banner on the ops page rather than silently corrupting charts:

| ID | Assertion | Catches |
|---|---|---|
| DQ-1 | per canonical run: Σ `themes.member_count` = COUNT of that run's `theme_assignments` rows (window grain, per §3.0.2 — **not** compared against a weekly count) | membership explode drift |
| DQ-2 | every `theme_assignments.review_id` exists in `reviews` | orphaned membership |
| DQ-3 | `rating` ∈ {1..5} or NULL | export format drift |
| DQ-4 | every theme belonging to a **canonical** run has a `theme_lineage` row | lineage step skipped |
| DQ-5 | `reviews.iso_week` = ISO week of `review_date` (sampled) | backfill bugs |
| DQ-6 | no `review_id` appears in both `reviews` and `filter_audit` | a review counted as both admitted and rejected |
| DQ-7 | no `reviews.text` matches PII regex set (sampled re-scan, reuses pipeline rules) | scrub regressions — defense in depth for C7 |
| DQ-8 | `v_canonical_run` yields exactly one run per `iso_week` that has any completed run | canonical-run resolution ambiguity |

---

## 4. Analytics Framework & Metric Governance

Three layers, strictly ordered. Every number on screen traces to a layer-1 definition.

```mermaid
flowchart TB
    L1["Layer 1 — Metric definitions (SQL views + metrics.py)<br/>one formula, one ID, one place"]
    L2["Layer 2 — Comparisons<br/>WoW delta · 4-week rolling baseline · release boundary splits"]
    L3["Layer 3 — Judgments<br/>priority scores · alerts · recommendations (rule engine)"]
    L1 --> L2 --> L3
```

**Governance rules:**

1. **Every metric has an ID** (M-xx below). UI code references metrics by ID through
   `metrics.py`; no page computes a number from raw tables.
2. **A number without a comparison is decoration.** Every layer-1 metric surfaces with a
   WoW delta and a 4-week baseline, or it isn't a KPI (it can still be a label).
3. **Changing a formula = new metric version.** Bump a `METRIC_VERSION` constant and note
   it in this doc's changelog; trend history must not silently change meaning.
4. **Judgments run in code, not in the LLM** — same philosophy as the pipeline's
   code-enforced caps (C2, C6): reproducible, auditable, testable.
5. **The ISO week is the universal display grain.** Two grains exist internally and must
   never be mixed in one formula: the *review-week* grain (`reviews.iso_week`, from
   `review_date`) is what every chart and denominator uses; the *run/window* grain
   (§3.0.2 — a run's 8–12-week clustering window) exists only inside the pipeline and is
   never divided by, or compared to, a weekly number. No daily charts — the data is
   weekly-batch; pretending finer granularity would be false precision.

---

## 5. Metric Catalog (Layer 1 & 2)

Notation: *w* = ISO week (review-week grain), *t* = canonical theme, *v* = app version.
"Admitted" = rows in `reviews` (rejected reviews never persist as full rows;
`filter_audit` stores review_id + reason only, so `reviews` = admitted by construction).
`slice_t_w` = COUNT of canonical(w)'s `theme_assignments` for theme *t* restricted to
reviews with `iso_week = w` — the weekly slice from §3.0.2, and the only theme size any
weekly formula uses.

### 5.1 Volume & admission

| ID | Metric | Definition | Edge cases / display rules |
|---|---|---|---|
| M-01 | `reviews_admitted_w` | `COUNT(*)` from `reviews` where `iso_week = w` | The analytical denominator everywhere below |
| M-02 | `reviews_ingested_w` | M-01 + COUNT of `filter_audit` rows attributed to w — by `run_id` where present, by `created_at` for pre-migration rows | **Approximate by construction:** duplicates are absorbed by the upsert and never audited (§3.1), and `created_at` attribution is when-rejected, not when-written. Label "≈" on screen |
| M-03 | `admission_rate_w` | M-01 / M-02 | A sudden drop = filter or language-mix shift, not user behavior; render on ops page, not Pulse; inherits M-02's "≈" |
| M-01a | `volume_wow` | (M-01_w − M-01_{w−1}) / M-01_{w−1} | Undefined if prior week = 0 or low-signal → render "—" |
| M-01b | `volume_baseline_w` | median(M-01 over prior 4 non-low-signal weeks) | Median not mean: robust to one spike |
| M-01c | `source_mix_w` | share by source / storefront / locale | Feeds the coverage ribbon (§10.3) |

Reference view:

```sql
-- source values as stored: 'app_store_in' / 'play_store_in'
CREATE VIEW v_weekly_volume AS
SELECT iso_week,
       COUNT(*)                                   AS reviews_admitted,
       COUNT(rating)                              AS reviews_rated,
       SUM(source = 'app_store_in')               AS n_app_store,
       SUM(source = 'play_store_in')              AS n_play_store
FROM reviews
GROUP BY iso_week;
```

### 5.2 Rating health

| ID | Metric | Definition | Edge cases / display rules |
|---|---|---|---|
| M-04 | **`health_w`** | %(rating ≥ 4) − %(rating ≤ 2), over rated reviews, range −100..+100 | **The headline number.** NPS-analog from ratings. Label "review health (rating-derived)". Denominator = `COUNT(rating)`, not `COUNT(*)` — nullable ratings excluded |
| M-05 | `rating_dist_w` | share of each star 1–5 | Always one hover away from any average; a 4.0 of all-4s ≠ a 4.0 of half-5s-half-3s |
| M-06 | `avg_rating_w` | `AVG(rating)` | Show to 1 decimal; pair with M-05 |
| M-04a | `health_wow` | M-04_w − M-04_{w−1} | Skip low-signal weeks in both operands |
| M-04b | `health_4w` | M-04_w − mean(M-04 over prior 4 non-low-signal weeks) | The damped comparison; drives R-QUIET |
| M-07 | `star_share_trend` | per-star share across weeks (heatmap) | Detects slow 5★→4★ erosion before the mean moves |

Reference view:

```sql
CREATE VIEW v_weekly_health AS
SELECT iso_week,
       COUNT(rating)                              AS reviews_rated,
       ROUND(AVG(rating), 2)                      AS avg_rating,
       ROUND(100.0 * SUM(rating >= 4) / NULLIF(COUNT(rating), 0)
           - 100.0 * SUM(rating <= 2) / NULLIF(COUNT(rating), 0), 1) AS health
FROM reviews
WHERE rating IS NOT NULL
GROUP BY iso_week;
```

### 5.3 Theme metrics (requires §3.2 b–c)

All computed per **canonical** theme so renamed labels don't break trends, and all on
**weekly slices** (§3.0.2): week *w*'s numbers come from canonical(w)'s assignments
restricted to reviews dated in *w*. Each week's themes are thus frozen at that week's
run — matching what that week's note said — and are never rewritten by later runs'
overlapping windows.

| ID | Metric | Definition | Edge cases / display rules |
|---|---|---|---|
| M-08 | `share_t_w` | slice_t_w / M-01_w | "Share of voice"; comparable across weeks as volume moves. Both operands are week-w counts — never `member_count`, which spans the whole window |
| M-08a | `theme_coverage_w` | Σ_t slice_t_w / M-01_w | Share of week-w admitted reviews that canonical(w) assigned at all. Late-arriving reviews (ingested after w's run) are in M-01 but unthemed; if coverage < 80 %, theme shares carry a ⚠ chip |
| M-09 | `severity_t_w` | (5 − avg_rating over slice_t_w members) / 4, clamped to [0, 1] | How angry, not just how big. If slice has no rated members → NULL, render "unrated", excluded from priority ranking |
| M-10 | `trend_t_w` | share_t_w / mean(share_t over prior 4 weeks where t appeared), **clamped to [0.25, 4.0]** | Requires ≥ 2 prior observations; else theme is **"new"** (trend set to 1.0 for scoring, "new" badge shown instead of an arrow, R-NEW eligible) |
| M-11 | **`priority_t_w`** | M-08 × M-09 × M-10 | **Orders every theme list in the UI.** A small, furious, growing theme outranks a big flat mild one. Bars normalized to the week's max; components always shown alongside (§10.2 — no black-box scores) |
| M-12 | `theme_age_t` | weeks since `first_seen_week` | "New this week" badge; feeds R-NEW |
| M-13 | `theme_rating_dist_t_w` | M-05 restricted to slice_t_w members | The "how angry" histogram on the theme detail page |

**Worked example (fixture `golden.json` case G-1):** withdrawals in W28: weekly slice 56
of 312 admitted in W28 → share 0.179; slice avg ★2.3 → severity (5−2.3)/4 = 0.675;
baseline share over W24–W27 = 0.085 → raw trend 2.11, within clamp. Priority = 0.179 ×
0.675 × 2.11 = **0.255** — ranked #1 if no theme scores higher. The unit test asserts
this exact value.

Reference view — note both canonical-run and same-week restrictions; without them,
overlapping windows double-count every review once per run that assigned it:

```sql
CREATE VIEW v_theme_week AS
SELECT rv.iso_week,
       tl.canonical_theme_id,
       MAX(tl.label)                              AS label,
       COUNT(*)                                   AS size,        -- = slice_t_w
       ROUND(AVG(rv.rating), 2)                   AS avg_rating
FROM theme_assignments ta
JOIN v_canonical_run   cr ON cr.run_id    = ta.run_id
JOIN reviews           rv ON rv.review_id = ta.review_id
                         AND rv.iso_week  = cr.iso_week
JOIN theme_lineage     tl ON tl.theme_id  = ta.theme_id
GROUP BY rv.iso_week, tl.canonical_theme_id;
```

(Share, trend, and priority are computed in `metrics.py` on top of this view because
clamps, minimum-observation rules, and low-signal exclusions are clumsy in SQL — see §11.2.)

**Trend-line display rules (Q2):** themes that fall out of the weekly ≤5 cap plot a
hollow point at 0 for that week — "not in top 5" is visually distinct from "measured at
zero". Label renames show a small marker on the line (drift surfaced, not hidden —
mirrors the architecture §9 stance).

### 5.4 Version / release metrics

`app_version` is populated only when the export provides it — every version metric
carries its own coverage: `version_coverage_w` = share of admitted reviews with
non-NULL version (live DB: ~91 % populated overall, but coverage differs by source —
report it split by `app_store_in` / `play_store_in` so a store-specific gap is visible).

| ID | Metric | Definition | Guard (§7.1) |
|---|---|---|---|
| M-14 | `avg_rating_v` | mean rating where `app_version = v` | N ≥ 20 rated; below → shown grey, excluded from alerts |
| M-15 | **`version_delta_v`** | M-14 − mean rating over the 4 full weeks preceding v's first appearance | **The release verdict number.** Both operands need N ≥ 20; verdict chip: improved (≥ +0.2) / regressed (≤ −0.4) / neutral / too early |
| M-16 | `theme_mix_v` | per-theme share within v ÷ per-theme share overall (same weeks) | Rendered as ratio ("login over-indexes 3.1×"); theme needs ≥ 5 members within v |
| M-17 | `version_uptake` | share of weekly reviews per version, stacked over weeks | Adoption proxy; also shows *when* it's fair to judge a release |
| M-18 | `version_cohort_trend_v` | M-14 recomputed per week since release | "Do complaints fade as fixes land?" |

### 5.5 Operational metrics

| ID | Metric | Source | Display |
|---|---|---|---|
| M-19 | run status; per-stage duration **only after §3.2f `run_stages` ships** | `runs` (one row per run — furthest stage + status); `run_stages` for timing | "Data as of 2026-W28 ✓" freshness banner (from `v_canonical_run`) on every page; ops table lists all runs per week incl. failures/retries, with resume hints per runbook.md. Until `run_stages` exists, show status only — never invented durations |
| M-20 | admission funnel | `filter_audit` (by `run_id`, `created_at` fallback) | ingested → too_short → has_emoji → hindi_language → pii_quarantine → admitted. **No duplicate bar** — dedup is silent upsert (§3.1); funnel labeled "excl. duplicates" |
| M-21 | scrub audit trend | `scrub_report` artifacts (§3.2f — **gated**: counts are currently discarded by the normalize stage) | Redactions by category; pii_quarantine > 0 → warning chip. Until the artifact ships, panel renders "not recorded", never zeros |
| M-22 | Groq budget | `llm_usage` (attributed to runs by timestamp overlap) | Peak TPM per run vs 1,000; TPD vs 100,000; calls per run vs ≤3 target |
| M-23 | source coverage calendar | per-week source mix from `reviews` + `run_meta` artifacts (`play_failed=True`) | Which weeks have App Store / Play / both; feeds every coverage ribbon and R-COV |
| M-24 | MCP publish/draft success | `runs` status + `artifacts` by type (`markdown_note`, `run_summary`, `gmail_draft_id`, `gmail_sent_id`) | Retry status per runbook |

---

## 6. Theme Lineage Algorithm

Run inside the clustering stage after labels are final. Purpose: link the canonical run's
`theme_id`s to stable `canonical_theme_id`s (retried runs' themes get lineage rows only
if their run later becomes canonical).

**Why fuzzy string matching, not embeddings (§3.0.3):** the pipeline's embedder is
per-batch TF-IDF — vectors from different runs share no space, so cross-run cosine is
meaningless — and `themes` has no `description` column to embed. Labels are short 2–4
word LLM titles, so normalized string similarity is both honest and sufficient. The live
DB already exhibits the failure mode lineage must handle: the same W28 cluster is labeled
*"Trading Issues"* in one run and *"User Experience Issues"* in a retry.

```
for each theme T in the current canonical run:
  1. EXACT:   normalize(T.label) == normalize(L.label) for any prior lineage row L
              → link to L.canonical_theme_id, method='exact'
  2. FUZZY:   sim = token_set_similarity(normalize(T.label), normalize(L.label))
              over canonical themes seen in the last 8 canonical runs (weeks)
              → best ≥ 0.85 AND (best − second_best) ≥ 0.10
                → link to best, method='fuzzy', match_score=best
              → best ≥ 0.85 AND margin < 0.10
                → link to best BUT flag 'ambiguous'; surface on ops page
                  for manual confirmation
  3. NEW:     otherwise mint canonical_theme_id = theme_id, method='new',
              first_seen_week = current iso_week
```

Rules and rationale:

- `normalize` = lowercase, strip punctuation, collapse whitespace, singularize, and drop
  generic filler tokens ({issue, problem, experience}, config) before comparing —
  "Trading Experience" and "Trading Issues" both normalize toward "trading". The filler
  list is deliberately short; over-stripping merges distinct themes, so it is tuned
  against fixtures (§12) like the thresholds.
- `token_set_similarity` starts as stdlib `difflib.SequenceMatcher` over sorted token
  sets — zero new dependencies; swap in `rapidfuzz` only if fixture accuracy demands it.
- The 8-week lookback stops a long-dead theme from absorbing a genuinely new one.
- Thresholds (0.85 / 0.10) are config values, tuned once against fixture data (§12).
- **Upstream caveat:** lineage cannot rescue a taxonomy that relabels the same cluster
  differently on every run. The observed labels are generic and overlapping — tightening
  the clustering/label prompt is a pipeline improvement worth making before D0 freezes
  labels into canonical history (risk logged in §17).
- **Manual override** is the dashboard's third write path (§11.3): the ops page lets the
  operator re-link a mislinked theme (`match_method='manual'`). Corrections rewrite only
  `theme_lineage` — never `themes` — so raw pipeline output stays immutable.
- Every link decision persists `match_method` + `match_score`: lineage is auditable, in
  the same spirit as the scrub audit.

---

## 7. Statistical Guards

Ratings from a few hundred weekly reviews are noisy. The dashboard's credibility depends
on refusing to over-read them. Central policy, implemented once in `metrics.py.guards`:

### 7.1 Minimum-N table (config, defaults below)

| Context | Minimum | Below minimum |
|---|---|---|
| Week counts as a data point in baselines/trends | 30 admitted | Week flagged low-signal (§7.2) |
| Theme trend arrow (M-10) | 2 prior observations AND size ≥ 5 | "new"/"—" badge, trend excluded from priority (set 1.0) |
| Version verdict (M-15) | 20 rated reviews on both sides | "too early" chip, grey row, no R-REG |
| Theme-within-version ratio (M-16) | 5 members | Row hidden |
| Any percentage on screen | denominator ≥ 10 | Render "n too small" instead of the % |

### 7.2 Low-signal weeks

Two distinct sparse-data signals exist as-built and must not be conflated:

| Signal | Definition | Scope | Consequence |
|---|---|---|---|
| **Pipeline flag** (`runs.low_signal`, §3.2f) | < `low_signal_threshold` (config, default 50) reviews in the run's whole 8–12-week *window* (`window/select.py`) | "The app is quiet overall" | Banner on every page; all §8 rules skip that week's run |
| **Weekly low-signal** (dashboard rule) | M-01_w < 30 admitted in week *w* (config `low_signal_week_n`) | "This week is too thin to compare" | Week excluded from 4-week baselines; hatched band on trends; WoW deltas against it render "—"; §8 theme rules skip it |

A week is treated as low-signal if **either** fires. Both thresholds live in the same
config as the pipeline's (`config.yaml`) so there is one tuning surface — the numbers are
intentionally different because they measure different windows (50 over ~10 weeks vs 30
over 1 week).

### 7.3 Noise damping

- Baselines use the **median** of the prior 4 qualifying weeks for volume (robust to
  spikes) and the **mean** for health/share (we *want* sensitivity to drift).
- Trend clamp [0.25, 4.0] (M-10) stops a 2-review theme from posting a "12× growth".
- Volume anomaly (R-VOL) uses a ratio test against the median baseline, not a z-score —
  with 4-week windows a z-score would be pseudo-rigor; the honest tool is a blunt one.
- **Alert budget:** max 5 recommendation cards per week, by §8 priority order. If more
  fire, the rest collapse under "N more (expand)". An alert feed that cries wolf gets
  ignored by week 3.

### 7.4 Missing data

| Gap | Handling |
|---|---|
| `rating` NULL | Excluded from rating metrics' denominators (never imputed) |
| `app_version` NULL | Version pages show coverage % prominently; version metrics computed over the covered subset only |
| Play export absent (M-23) | Coverage ribbon shows App-Store-only; R-COV fires after 2 consecutive weeks; WoW comparisons across a coverage change get a ⚠ marker — mix shift, not user shift |
| Theme absent from a week's top-5 | Hollow zero point (§5.3), not interpolated |

---

## 8. Recommendations Engine (Layer 3)

Deterministic rules over layer-2 comparisons, run as a post-pipeline step, persisted to
`recommendations`. **No LLM in the decision path** — preserves the Groq budget and makes
every card reproducible and testable, extending the pipeline's code-enforced-caps
philosophy. (Optional later: one budgeted Groq call to prose-polish the top card's
wording — never to decide.)

### 8.1 Rule catalog

All thresholds are config with the defaults shown. Every card renders its trigger numbers.

| Rule | Class | Trigger | Card copy pattern |
|---|---|---|---|
| **R-REG** — release regression | crit | M-15 ≤ −0.4 AND both N ≥ 20 | "v{v} rates {d}★ below pre-release baseline; over-indexes on *{top theme}* {y}×. Investigate before next release." |
| **R-ACCEL** — accelerating pain | crit | M-10 ≥ 1.5 AND M-09 ≥ 0.5 AND size ≥ 10 | "*{label}* grew {x}× vs its 4-week baseline with avg ★{r}. Now priority #{n}." |
| **R-NEW** — emerging theme | warn | M-12 = 0 (first week) AND M-08 ≥ 8% | "New theme *{label}* at {share}% of reviews (avg ★{r}). Review member quotes; consider an action." |
| **R-STALE** — stale action | warn | action `proposed`/`accepted` ≥ 3 weeks AND theme still top-3 by M-11 | "Action from W{n} on *{label}* has no progress and the theme is still top-3." |
| **R-VOL** — volume anomaly | info | M-01 > 2.5× or < 0.4× of M-01b AND not explained by a coverage change | "Review volume {x}× baseline — check for a store feature, incident, or press." |
| **R-COV** — coverage gap | info | a source absent ≥ 2 consecutive weeks (M-23) | "No Play Store data for {n} weeks — trends are App-Store-only. Drop an export or fix ingestion." |
| **R-RECOV** — recovery confirmation | good | theme with accepted action: M-08 fell ≥ 40% from action-week level, sustained ≥ 2 weeks | "*{label}* down {x}% since action W{n} — likely working. Consider closing the action." |
| **R-QUIET** — good news | good | M-04a ≥ +10 AND no crit/warn cards this week | "Health up {d} pts with no emerging complaints — this is what shipping well looks like." |

### 8.2 Engine pseudocode

```python
def run_rules(week: str, db) -> list[Recommendation]:
    ctx = MetricsContext(week, db)          # all layer-1/2 values, guards pre-applied
    if ctx.low_signal:
        return []                           # §7.2 — no alerts off noise
    cards = [c for rule in RULES for c in rule.evaluate(ctx)]
    cards = suppress(cards, db)             # cooldown + dismissal memory (§8.3)
    cards = rank(cards)                     # class order: crit > warn > info > good;
                                            # within class: theme priority M-11 desc
    return cards[:ALERT_BUDGET] + collapse(cards[ALERT_BUDGET:])
```

### 8.3 Lifecycle & suppression

```mermaid
stateDiagram-v2
    [*] --> new: rule fires
    new --> seen: rendered on Pulse
    seen --> dismissed: PM dismisses
    seen --> actioned: PM clicks "create action"
    dismissed --> [*]: 2-week cooldown for same (rule, theme)
    actioned --> [*]: R-RECOV / R-STALE take over tracking
```

- `UNIQUE (iso_week, rule_id, canonical_theme_id)` guarantees one card per
  rule-theme-week — keyed on the week, not the run, so a retried run cannot re-fire an
  already-issued card (§3.0.1).
- Dismissing suppresses the same (rule, theme) pair for 2 weeks — re-fires after that if
  still true (a real problem should be allowed to nag, slowly).
- "Create action" inserts into `actions` with `status='accepted'` linked to the theme,
  and marks the card `actioned` — the loop from insight → commitment is one click.

---

## 9. Page-by-Page Specification

Seven pages. Pulse is home; everything else is one click deep. All filter context
(week, theme, version) lives in query params so any view is shareable as a URL.
Every page shows the M-19 freshness banner and, where relevant, low-signal badges.

Common states, specified once and applied to every component:

| State | Rendering |
|---|---|
| Loading | skeleton block (Streamlit spinner acceptable in D1, skeletons by D4) |
| Empty (no data yet) | explanatory placeholder: what will appear here and after which run |
| Low-signal week selected | hatched/badged per §7.2 |
| Guard-failed (N too small) | grey value + "n too small" tooltip, never a hidden row without explanation |
| DQ contract failed | red banner naming the failed DQ-x, data still shown — **except DQ-7 (PII)**: review-text surfaces render redacted placeholders until it clears; numeric metrics keep rendering (fail-closed for text, fail-open for counts — edgecases §13.1) |

### 9.1 Pulse (home) — "the weekly note, made interactive"

| # | Zone | Component | Metrics | Interactions |
|---|---|---|---|---|
| 1 | Status ribbon | data-as-of, source coverage, low-signal badge | M-19, M-23 | click → Pipeline Health |
| 2 | KPI strip | 4 cards, each with WoW delta + 4-week sparkline: health · avg rating · admitted volume · active alerts | M-04/M-04a, M-06, M-01/M-01a, count(recs) | click → Ratings / Recommendations |
| 3 | **Recommendations feed** | ranked cards per §8, max 5 + collapse | `recommendations` | dismiss · create action · deep-link to theme/version. **Above the fold deliberately: the dashboard leads with judgments, not charts** |
| 4 | Theme priority board | ≤5 current themes, horizontal bars sorted by M-11, annotated share/severity/trend/new | M-08–M-12 | click → Theme detail |
| 5 | Top-3 detail cards | mirrors weekly note: label, the note's theme bullet (from the week's `markdown_note` artifact — `themes` has no description column), 2 verbatim quotes with ★/version/source/week chips, linked action + status | themes, `artifacts`, quotes, `actions` | quote → VoC filtered; action → Actions tracker |
| 6 | Health trend | M-04 line over all weeks; release markers (version first-seen); coverage ribbon; hatched low-signal weeks | M-04, M-17, M-23 | hover values; click release marker → Releases |
| 7 | Footer | links to this week's Doc + Gmail draft | `artifacts` | external links |

Leadership test (§2): zones 1–3 alone must answer "are we okay?" with zero clicks.

### 9.2 Themes explorer

Left rail: every canonical theme ever seen — sortable by priority / share / severity /
age; small-multiple share trendlines. Right detail (on select):

| Component | Metrics | Notes |
|---|---|---|
| Share + severity dual-axis trend | M-08, M-09 | label-rename markers per §5.3 |
| Rating distribution within theme vs overall | M-13 vs M-05 | the "how angry" histogram |
| Member reviews table | `theme_assignments` join | scrubbed text; filter by rating/version/week; paginated |
| Lineage history | `theme_lineage` | match method + score per link; ambiguous links flagged |
| Linked actions + status | `actions` | inline status timeline |
| **Export quote pack** button | — | §9.5 flow, pre-filtered to this theme |

### 9.3 Ratings & volume

Combo chart (bars = M-01, line = M-06) with release markers + coverage ribbon; star-share
heatmap (M-07: week × star — catches slow 5★→4★ erosion); splits by source, storefront,
locale. The locale split doubles as an audit of the admission filters: what share of raw
feedback the pipeline chooses not to hear (ties to M-20).

### 9.4 Releases

Version table sorted by first-seen: N, coverage %, M-14, M-15 with verdict chip
(improved / regressed / neutral / too early — thresholds per §5.4). Selected version:
M-16 diverging bars ("what this release changed in the conversation"), M-18 cohort trend
(do complaints fade as fixes land?).

### 9.5 Voice of Customer (quote explorer)

- Full-text search over scrubbed `title`/`text` (SQLite FTS5 virtual table, built in D2);
  filters: theme, rating, version, source, storefront, week range.
- Result card: quote-formatted text, chips (★ · version · source · week), copy button,
  substring-validation badge — the same C4 guarantee as the weekly note.
- **Quote basket:** collect quotes across searches → one click composes a formatted
  evidence pack via `google_docs_append`, optionally followed by `gmail_draft_email`
  linking it. Sequence:

```mermaid
sequenceDiagram
    participant PM
    participant Dash as Dashboard
    participant Val as Quote validator (pipeline module)
    participant MCP as google-workspace-mcp
    PM->>Dash: basket → "Export quote pack"
    Dash->>Val: substring-validate each quote vs source review
    Val-->>Dash: all pass (else quote rejected, shown to PM)
    Dash->>MCP: google_docs_append(document_id, formatted pack)
    MCP-->>Dash: ok → Doc URL
    Dash->>PM: link + optional "draft stakeholder email"
    PM->>Dash: confirm draft
    Dash->>MCP: gmail_draft_email(to, subject, body with Doc link)
```

  **Draft only — never auto-send.** The MCP's `gmail_send_email` tool is deliberately not
  wired into any dashboard control (extends C10).

### 9.6 Actions tracker

- Table of every action: text, theme, week proposed, status (the dashboard's write path:
  `proposed → accepted → in_progress → done/dropped`), age.
- **The payoff view:** per accepted action, the linked theme's M-08/M-09 trend *since the
  action's week*, annotated with the action date — "login theme share fell 21% → 6% over
  four weeks after the W25 fix" is the single most career-useful chart this system can
  produce for a PM.
- Staleness column feeds R-STALE; done actions with sustained theme decline get an
  R-RECOV "confirmed" chip.

### 9.7 Pipeline Health (operator page)

Run history grouped by `iso_week` — all runs shown, canonical run marked, failures with
resume hints (mirrors runbook.md); per-stage durations appear only once `run_stages`
(§3.2f) exists, status-only until then; admission funnel (M-20) as stacked bars
reconciling to M-02 (labeled "≈", excl. duplicates); scrub audit trend (M-21, "not
recorded" until the `scrub_report` artifact ships) with quarantine alerts; Groq gauges
(M-22): peak TPM per run vs 1,000, TPD vs 100,000, calls vs ≤3; source coverage calendar
(M-23); MCP publish/draft history (M-24); DQ contract results (§3.4, DQ-1..8); ambiguous
lineage queue with the manual re-link control (§6).

---

## 10. Cross-Cutting UX Conventions

### 10.1 Navigation & sharing
Sidebar with the 7 pages in §9 order. Global week-selector (defaults to latest run) and
filters serialize to query params — any state is a pasteable URL.

### 10.2 No black-box numbers
Composite scores (M-11) always render components alongside. Recommendation cards always
show trigger values. Guard failures say *why* ("n=12 < 20"). Rule of thumb: every number
on screen must survive the PM asking "says who?"

### 10.3 Chart conventions
One semantic palette everywhere: red = worsening/severity, green = improving, blue =
neutral series, amber = warnings/coverage gaps, grey = guard-failed. Release markers are
vertical dashed lines with version labels on every time axis. Coverage ribbon is a thin
strip under every trend chart. Low-signal weeks are hatched bands. Weekly grain only —
no fake daily interpolation. Y-axes start at 0 for volumes; health may use −100..+100 or
a data-fitted range but must be consistent across pages.

### 10.4 Text
All review text on screen is scrubbed verbatim, quote-styled, never paraphrased by the
dashboard. Theme labels are pipeline output; the dashboard never invents copy beyond
rule-card templates (§8.1).

---

## 11. Architecture

### 11.1 Stack (proportional-tech, per architecture §6)

| Concern | Choice | Justification |
|---|---|---|
| Framework | **Streamlit** multipage app | Same language as the pipeline; solo dev ships 7 pages in days; no JS build chain. Revisit only if this becomes multi-tenant |
| Charts | **Plotly** via Streamlit | Hover/zoom is the drill-down PMs actually use |
| Search | SQLite **FTS5** table over scrubbed text | Zero new infrastructure |
| Data access | read-only SQLite connection (`mode=ro`) + `metrics.py` | One formula home; WAL mode lets a mid-week re-run write while the dashboard reads |
| Writes | separate narrow connection used only by §11.3 paths | Least privilege by construction |
| Deploy | Dockerized Streamlit on the same Railway account as the MCP server; or local | One platform you already operate |
| Auth | Railway/Cloudflare Access, or Streamlit password gate | Single-team tool; data is PII-free but still internal |

Alternative if outgrown: Evidence.dev (SQL-first static reports) → Next.js + Recharts
only if this becomes a product.

### 11.2 Module layout

```
dashboard/
  app.py                # Streamlit entry, routing, global filters
  metrics.py            # every M-xx as a typed function; the ONLY module querying SQL
  guards.py             # §7 policy: min-N table, low-signal, clamps
  rules.py              # §8 engine: RULES list, evaluate/suppress/rank
  lineage.py            # §6 matching (shared with pipeline clustering stage)
  contracts.py          # §3.4 DQ assertions
  exports.py            # quote pack composer + MCP client calls (reuses mcp_http_client)
  views.sql             # v_canonical_run, v_weekly_volume, v_weekly_health, v_theme_week, …
  pages/                # one file per §9 page — display only, zero SQL
  tests/                # §12
```

Representative `metrics.py` signatures (all return typed dataclasses, all N-guarded):

```python
def weekly_health(weeks: int = 26) -> list[WeekHealth]          # M-04..M-07
def theme_board(week: str) -> list[ThemeScore]                  # M-08..M-12, ranked
def theme_trend(canonical_id: str) -> list[ThemeWeekPoint]      # hollow-zero semantics
def version_table() -> list[VersionVerdict]                     # M-14..M-17, guarded
def admission_funnel(run_id: str) -> FunnelCounts               # M-20, reconciles M-02
def groq_budget(run_id: str) -> BudgetGauge                     # M-22
```

### 11.3 Write paths — exhaustive list

1. `actions` — insert via "create action" / tracker add; thereafter `status` +
   `updated_at` only (§3.2d).
2. `recommendations` — insert by the post-run rule engine (§8); thereafter `status`
   (seen/dismissed/actioned) only.
3. `theme_lineage` manual re-link (ops page, §6).

Nothing else. The dashboard can never alter `reviews`, `themes`, `runs`, or any pipeline
output — it is structurally incapable of becoming a second pipeline.

### 11.4 Refresh model
Pages read the DB live; the freshness banner shows the last completed run. Optional
"Run now" button shells the existing CLI (equivalent to `workflow_dispatch`) and streams
stage checkpoints — the weekly batch remains the source of truth.

---

## 12. Testing & Evals (extends evals.md conventions)

### 12.1 Fixture database
A seeded generator (`tests/fixtures/make_db.py`) builds a synthetic 16-week history
**mirroring the as-built schema exactly** (§3.1: UUID run_ids, `member_count`,
`app_store_in`/`play_store_in` source values, rolling 8–12-week windows): two sources
with a 2-week Play gap; 6 canonical themes including one label rename at W22 and one
genuinely new theme at W28; **one week with a failed run plus a completed retry carrying
a differently-labeled duplicate theme set** (canonical-run resolution must ignore the
failure, lineage must link the rename); a version bump at W26 engineered to regress
−0.5★; one low-signal week (W20, n=14); one action accepted W25 on a theme whose share
then decays. Golden expected values live in `tests/golden.json`.

### 12.2 Suites

| Suite | Proves | Style |
|---|---|---|
| `test_metrics_golden` | every M-xx reproduces golden.json exactly (incl. worked example G-1 = 0.255) | deterministic gate |
| `test_guards` | each §7.1 row: value just below min → guard state; just above → real value | boundary pairs |
| `test_lineage` | rename links via fuzzy path (incl. the real "Trading Issues"/"User Experience Issues" pair); filler-token normalization doesn't over-merge distinct themes; new theme mints id; ambiguous margin flags; 8-week lookback expiry | deterministic gate |
| `test_canonical_run` | retried/failed runs are excluded; exactly one canonical run per completed week; weekly slices never double-count a review across overlapping windows (DQ-8, §3.0.1–2) | deterministic gate |
| `test_rules_fire` / `test_rules_silent` | every §8.1 rule: one fixture that triggers, one adjacent fixture that must NOT (e.g. R-ACCEL blocked by low-signal week) | paired cases |
| `test_rule_lifecycle` | dismissal cooldown, uniqueness constraint, alert budget collapse | state machine walk |
| `test_contracts` | each DQ-1..7 fails on a purposely corrupted fixture | fail-closed |
| `test_quote_export` | every exported quote substring-validates; a tampered quote is rejected (C4 parity); `gmail_send_email` is unreferenced by any UI module (D-C3, enforced by a grep-style test) | privacy/safety gate |
| `test_write_paths` | attempting any write beyond §11.3 raises | least-privilege gate |

### 12.3 Release gate
Same scorecard pattern as evals.md: all deterministic gates green + a manual visual pass
of each page against the fixture DB before a phase is called done.

---

## 13. Performance & Operations

- **Expected volume:** a few thousand reviews, tens of runs — trivially within SQLite
  view performance. Target p95 page render < 2 s.
- **Materialization trigger:** if p95 exceeds 2 s (measure via simple timing logs),
  materialize `metrics_weekly` in the post-run step. Do not build it speculatively.
- **Concurrency:** WAL mode; dashboard opens `mode=ro` for reads. A pipeline re-run
  mid-view at worst shows the freshness banner advancing.
- **Backup:** the SQLite file is already the pipeline's state; dashboard adds no new
  state beyond three small tables — same backup as the pipeline (runbook.md).
- **Failure mode:** if the DB is mid-migration or contracts fail, pages render with the
  red DQ banner; the dashboard never blocks the pipeline (one-way dependency).

---

## 14. Build Phases (extends implementationplan.md numbering)

| Phase | Deliverable | Exit criteria (testable) | Effort |
|---|---|---|---|
| **D0 — Metrics layer** | migrations (§3.2 a–f) **incl. the §3.0.4 pipeline touches** (iso_week write + backfill, theme_assignments write + JSON backfill, runs.low_signal, filter_audit.run_id, scrub_report artifact); `views.sql` incl. `v_canonical_run`; `metrics.py` + `guards.py` + `lineage.py` + `contracts.py`; fixture generator + golden tests | `test_metrics_golden`, `test_guards`, `test_lineage`, `test_canonical_run`, `test_contracts` green; backfill verified by DQ-5 on the live DB | 4–5 d |
| **D1 — Pulse** | §9.1 complete; `rules.py` with R-NEW, R-ACCEL, R-VOL, R-COV; `recommendations` table + lifecycle | rule fire/silent pairs green; low-signal suppression proven; leadership zero-click test passes on fixture | 2–3 d |
| **D2 — Themes + VoC** | §9.2, §9.5 incl. FTS5, quote basket, `exports.py` MCP flows | `test_quote_export` green; export produces a Doc via MCP against a test doc | 2–3 d |
| **D3 — Releases + Actions** | §9.4, §9.6; `actions` table + write path; R-REG, R-STALE, R-RECOV | version guards proven; payoff chart renders action-week annotation from fixture | 2 d |
| **D4 — Ops + hardening + deploy** | §9.3, §9.7; lineage override UI; states polish; Dockerfile; Railway deploy + auth | funnel reconciles M-02; Groq gauges match `llm_usage`; `test_write_paths` green; deployed URL behind auth | 2 d |

Total, solo: **≈ 2.5–3 weeks.** Strict order: D0 blocks everything; D1–D3 can
interleave; D4 last.

**Cold-start expectations (live DB has runs for 2026-W28/W29 only):** the iso_week
backfill lights up volume/health trends (§5.1–5.2) immediately over the ~6 weeks of
stored review history, but theme trends, 4-week baselines, and most §8 rules accumulate
only from the first post-D0 run — full power arrives ~4 weeks after D0 ships. Empty
states must say exactly this ("unlocks after N more weekly runs"), per §9's empty-state
convention.

---

## 15. Constraint Traceability (dashboard-specific)

| # | Constraint | Enforcement | Verified by |
|---|---|---|---|
| D-C1 | No PII rendered anywhere | Reads only post-scrub fields; `filter_audit` has no text; DQ-7 re-scan | `test_contracts` |
| D-C2 | Quotes verbatim only | Export re-runs pipeline substring validator | `test_quote_export` |
| D-C3 | Never auto-send email | `gmail_send_email` unwired; grep-test asserts no reference | `test_quote_export` |
| D-C4 | No fabricated analytics | No sentiment axis; guards render "too early"/"n too small"; every card shows trigger numbers | `test_guards`, §10.2 review |
| D-C5 | Read-mostly | Write paths exhaustively = §11.3; read connection is `mode=ro` | `test_write_paths` |
| D-C6 | Groq budget untouched | Rule engine deterministic; optional polish call opt-in + budget-checked via `llm_usage` | code review + M-22 |
| D-C7 | Pipeline immutability | Dashboard never writes pipeline tables; lineage overrides live in `theme_lineage` only | `test_write_paths` |
| D-C8 | Weekly grain honesty | No sub-weekly charts anywhere | §10.3 review |

---

## 16. Non-Goals

- Real-time / streaming updates (weekly batch is the grain).
- Competitor benchmarking (no data source in scope).
- Sentiment/NLP modeling beyond rating-derived health (revisit only with a concrete
  need — themes + severity already carry most of the signal).
- Replying to reviews or any store write-back.
- Multi-app portfolio views (one product per DB, per architecture §8).
- Public/multi-tenant hosting; role-based access control.
- Custom report builder / arbitrary query UI (the VoC search + URL-shareable filters
  cover the real need).

---

## 17. Risks & Open Questions

| Risk / question | Impact | Mitigation / stance |
|---|---|---|
| Lineage mislinks distort trends | A merged pair fakes continuity; a missed link fakes a "new" theme | Thresholds tuned on fixtures; ambiguous links surfaced for manual review; overrides audited (§6) |
| PMs game or over-trust the priority score | Score becomes the goal | Components always visible (§10.2); doc labels it a triage aid, not a verdict |
| Alert fatigue | Feed ignored by week 3 | Alert budget (5), cooldowns, class ordering, R-QUIET positive reinforcement |
| Low volume makes most guards fire | Dashboard looks "empty" for a small app | Guards render explanatory states, not blanks; copy explains what unlocks at higher N |
| Streamlit ceiling (layout, auth, multi-user) | Rework later | Accepted consciously: pages are display-only; `metrics.py`/`rules.py` port unchanged to any frontend |
| `themes.member_count` vs `theme_assignments` drift | DQ-1/DQ-2 violations | Contracts fail loudly; assignments are source of truth for analytics |
| Version field sparsity | Release page unusable for some stores | Coverage % shown first-class (live NULL rate is ~9 % — healthy); verdicts guard on N (§7.1) |
| Generic, overlapping theme labels ("Trading Experience" vs "Trading Issues" vs "Trade Execution Issues" — observed in live data) | Priority ranking over near-synonyms isn't decision-ready; lineage merges/splits become judgment calls | Tighten the clustering taxonomy/label prompt **before** D0 freezes labels into canonical history; filler-token normalization (§6) absorbs some churn; ambiguous queue catches the rest |
| Cold start: 2 weeks of runs in the live DB | Theme trends/baselines/rules inert for ~a month; dashboard could look broken | §14 cold-start note; explanatory empty states with "unlocks after N runs" copy; volume/health backfill gives immediate value |
| Retried runs mistaken for weekly data | Double-counted themes, re-fired alerts | Canonical-run resolution (§3.0.1), week-keyed uniqueness (§3.2e), `test_canonical_run`, DQ-8 |

---

## 18. Glossary

| Term | Meaning |
|---|---|
| Admitted | Review that passed admission filters and persists in `reviews` |
| Canonical run | The most recent `done`/`completed` run for an `iso_week`; the only run analytics read (§3.0.1, `v_canonical_run`) |
| Canonical theme | Stable identity across weekly runs, via `theme_lineage` |
| Coverage ribbon | Per-week strip showing which sources contributed data |
| Health (M-04) | %(4–5★) − %(1–2★), rating-derived, −100..+100 |
| Low-signal week | Week failing either §7.2 signal (pipeline window flag or weekly N < 30); excluded from baselines and alerts |
| Priority (M-11) | share × severity × trend; orders all theme lists |
| Quote pack | Validated verbatim quotes exported to a Google Doc via MCP |
| Severity (M-09) | (5 − avg_rating)/4 per theme slice; 0 = happy, 1 = furious |
| Trend (M-10) | Theme share vs its 4-week baseline, clamped [0.25, 4.0] |
| Weekly slice | Canonical(w)'s theme assignments restricted to reviews with `iso_week = w` — the only theme size weekly formulas use (§3.0.2) |
| Window grain | A run's rolling 8–12-week clustering scope; `themes.member_count` lives here and never mixes with weekly numbers |
