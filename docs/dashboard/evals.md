# App Review Analyst Agent — Dashboard Evaluation Framework

> The evaluation layer that proves the dashboard honours its promises — after every
> phase, and as a whole before and after launch. Where
> [`edgecases.md`](./edgecases.md) catalogs *what can go wrong and how it must be
> handled*, this doc defines *how we measure that it is handled*: methodology, concrete
> suites with pass thresholds, fixtures, per-phase gates, live-DB acceptance checks, the
> manual visual pass, and the release scorecard.
>
> Extends the pipeline's [`evals.md`](../pipeline/evals.md) conventions (deterministic gates
> primary, traceability first-class, fail-closed under test, proportional tooling).
> Companion docs: [`dashboarddesign.md`](./dashboarddesign.md) (design v3 — §12 is the
> suite outline this doc expands), [`architecture.md`](./architecture.md) (arch v1),
> [`implementationplan.md`](./implementationplan.md) (plan D-pre/D0–D4),
> [`edgecases.md`](./edgecases.md) (edge cases §1.1–§13.6).
>
> Status: **Design / pre-implementation.** This is the test plan the build is graded
> against; suite and case names here are binding on the implementation.

---

## 1. Eval Philosophy

Four stances, three inherited and one new:

- **Deterministic gates are primary** (inherited). Every hard promise — grain
  correctness, guard behavior, verbatim quotes, write-path confinement, no-auto-send —
  is enforced by code (arch §2) and therefore provable by exact, repeatable, cheap
  assertions over fixtures. A red deterministic gate blocks merge.
- **There is no LLM tier.** Unlike the pipeline, the dashboard has **no LLM in any
  decision path** (design §8, D-C6) — so the pipeline evals' "Category B: LLM-output
  quality" has no counterpart here. Its budget is reallocated to what the dashboard
  uniquely needs instead: a **structured manual visual pass** (§8), because the
  dashboard's failure mode isn't bad prose — it's a *correct number rendered
  misleadingly* (missing guard badge, wrong empty state, absent coverage ribbon).
  Rendering honesty cannot be fully asserted by pytest; it gets a rubric with named
  checks instead of a vibe.
- **The fixture DB is the contract** (inherited, sharpened). Every eval below runs
  against `tests/fixtures/make_db.py` output (§2) or a purposely corrupted variant of
  it. New edge cases discovered in production become fixture rows + evals *first*, then
  the fix — regressions cannot silently reappear.
- **Two evaluation targets, kept distinct.** Fixture evals prove the *code* is right;
  **live-DB acceptance evals** (§7) prove the *data migration* was right. D0 is not
  done when the fixture suite is green — it is done when the same contracts hold on the
  real `app_review_insights.db` after backfill. Conflating these two is how a correct
  program ships wrong numbers.

### 1.1 Eval categories

| Category | What it judges | Determinism | Cadence |
|---|---|---|---|
| **A. Deterministic / code-gated** | Grain, metrics, guards, lineage, rules, lifecycle (D-C4, D-C8) | Exact over fixtures | Every commit |
| **C. Data-quality contracts** | DQ-1..8 as executable assertions, fail-closed on corrupted fixtures | Exact | Every commit + every postrun (production) |
| **D. Integration & safety** | GuardedWriter allowlist, MCP export via fake client, postrun idempotency, no-send grep (D-C1/2/3/5/7) | Exact over fakes | Every commit |
| **E. Live-DB acceptance** | Backfill fidelity, funnel/gauge reconciliation against the real DB | Exact over a prod copy | Phase gates (D0, D4) + after any backfill |
| **F. Manual visual / persona pass** | Rendering honesty, states, persona tasks, "says who?" traceability | Rubric, human | Per-phase gate + pre-release |
| **G. Continuous production evals** | Contracts on every postrun; drift log; alert precision over time | Exact + observational | Weekly, automated + 1-min operator scan |

(Category letters continue the pipeline's scheme; **B is deliberately absent** — see
philosophy above. A/C/D are the commit gate; E and F gate phases; G runs for life.)

---

## 2. The Fixture Corpus — the Single Source of Expected Truth

One seeded generator (`dashboard/tests/fixtures/make_db.py`, plan D0.3), one golden file
(`tests/golden.json`), plus named corrupted variants. Everything asserts against these.

### 2.1 Base fixture (`fx-base`) — 16-week synthetic history, as-built-faithful

Built through the pipeline's own `Storage` class where possible (plan §3 risk table), so
schema drift breaks fixtures loudly. Engineered scenarios, each existing to power
specific evals:

| # | Scenario in fixture | Powers evals for |
|---|---|---|
| S1 | UUID `run_<hex32>` run ids; **W24 has a failed run + a completed retry carrying a differently-labeled duplicate theme set**; W21 has two completed runs (later one canonical) | canonical-run resolution (edge §1.1–1.4) |
| S2 | Rolling 8–12-week windows — every review assigned by 2–3 overlapping runs | slice dedup (edge §4.1) |
| S3 | Sources `app_store_in` / `play_store_in`; **2-week Play gap (W22–W23)** with `run_meta` `play_failed=True` artifacts | M-23, R-COV fire/silent, coverage ribbon |
| S4 | 6 canonical themes; **label rename at W22** ("Login Problems" → "Sign-in Failures"); rename **chain** A→B→C across W22→W25; **new theme at W28** at 9 % share | lineage exact/fuzzy/new paths (edge §5.3), R-NEW |
| S5 | One week (W26) where **two themes both fuzzy-match one prior canonical** | lineage injectivity (edge §5.1) |
| S6 | **Version bump at W26 engineered to regress −0.5★** with N ≥ 20 both sides; a second version with N = 19 (one below guard) | M-15 verdicts, R-REG fire/silent (edge §9.3) |
| S7 | **Low-signal week W20 (n = 14)**; a week with exactly 30 admitted (boundary); a week with reviews but zero rated | §7 guards (edge §6.2, §6.3) |
| S8 | **Action accepted W25** on a theme whose share then decays ≥ 40 % sustained; a second theme that decays by *leaving the top-5* (absence, not decline) | payoff view, R-RECOV fire **and** its false-positive trap (edge §7.1) |
| S9 | A `proposed` action aged 3 weeks on a still-top-3 theme | R-STALE |
| S10 | One review **upserted with edited text and shifted `review_date`** after initial insert | iso_week recompute (edge §2.6), FTS staleness (edge §10.3), quote tamper (edge §10.4) |
| S11 | Reviews spanning an ISO **year boundary incl. a W53 year** (synthetic 2020-W53 block or fixture-clock equivalent) | week arithmetic (edge §2.1–2.2) |
| S12 | ~5 % `rating` NULL, ~9 % `app_version` NULL, a handful of `review_date` NULL | missing-data handling (edge §2.3, §6.2) |
| S13 | A **fixture marker artifact** (`artifact_type='fixture_marker'`) | prod/fixture detection (edge §11.6, §13.6) |
| S14 | Volume spike week W27 at 3× median baseline, *not* coincident with any coverage change; and the Play-gap resumption week (volume jump that IS coverage-explained) | R-VOL fire/silent pair (edge §7.6) |

### 2.2 Golden values (`tests/golden.json`)

Hand-computed **twice, independently** (spreadsheet + code; plan §3 risk table) before
freezing. Contents: every M-xx for at least 3 weeks (a normal week, the low-signal week,
the boundary-n week); the full theme board for W28 including worked example **G-1
(priority = 0.255 exactly)**; M-15 for both fixture versions; the expected card set per
week for all 8 rules; expected lineage table (method + score per theme). Any formula
change requires a `METRIC_VERSION` bump **and** a regenerated golden file in the same PR
(design §4 rule 3) — the test fails if versions mismatch.

### 2.3 Corrupted variants (for fail-closed evals)

Each is `fx-base` plus exactly one injected defect, generated by flags on `make_db.py`:

| Variant | Defect | Must trip |
|---|---|---|
| `fx-dq1` | one theme's `member_count` ≠ its assignment count | DQ-1 |
| `fx-dq2` | orphan `theme_assignments.review_id` | DQ-2 |
| `fx-dq3` | a `rating = 6` row | DQ-3 |
| `fx-dq4` | canonical-run theme missing its lineage row | DQ-4 |
| `fx-dq5` | one `iso_week` off by one from `review_date` | DQ-5 |
| `fx-dq6` | one `review_id` present in both `reviews` and `filter_audit` | DQ-6 |
| `fx-dq7` | one review text containing a seeded PII pattern (synthetic email) | DQ-7 **and** the §13.1 fail-closed rendering + §10.7 export block |
| `fx-dq8` | *(constructed at the view level)* two rows emerging from a sabotaged `v_canonical_run` | DQ-8 |
| `fx-json` | malformed `member_review_ids` JSON on one theme | backfill skip-and-report (edge §3.2) |

---

## 3. Constraint-to-Eval Traceability (D-C1–D-C8)

Every dashboard constraint has at least one deterministic eval; none rely on review
discipline alone.

| # | Constraint | Primary evals | Category |
|---|---|---|---|
| D-C1 | No PII rendered anywhere | `test_contracts::dq7` on `fx-dq7`; `test_pii_failclosed_render` (text surfaces redacted while DQ-7 red — edge §13.1); `test_quote_export::egress_pii_block` (edge §10.7) | C, D, F |
| D-C2 | Quotes verbatim only | `test_quote_export::substring_all`, `::tamper_rejected` (S10), `::stale_text_rejected` (edge §10.4) | D |
| D-C3 | Never auto-send email | `test_quote_export::no_send_reference` (grep over `dashboard/` for `gmail_send_email`); `test_quote_export::allowlist_exact` (unknown tool unreachable — edge §13.2) | D |
| D-C4 | No fabricated analytics | `test_guards` (all boundary pairs); `test_metrics_golden::not_recorded_states` (M-19 durations / M-21 without gated sources → `NOT_RECORDED`, never zeros); F-pass check "every card shows trigger numbers" | A, F |
| D-C5 | Read-mostly | `test_write_paths` incl. adversarial shapes (multi-statement, `ATTACH`, `PRAGMA`, CTE-wrapped — edge §13.5); `test_readonly_conn` (ReadOnlyDB write attempt raises) | D |
| D-C6 | Groq budget untouched | `test_no_llm_import` (no Groq client import anywhere in `dashboard/` except the explicitly-optional polish module, if ever built); M-22 gauges reconcile in §7 acceptance | D, E |
| D-C7 | Pipeline immutability | `test_write_paths::pipeline_tables_unwritable`; `test_relink_touches_lineage_only` (`themes` byte-identical before/after manual re-link — plan D4 exit) | D |
| D-C8 | Weekly grain honesty | `test_metrics_golden` (slices only; `member_count` never in a weekly formula — asserted by grepping `metrics.py` weekly functions' SQL for `member_count`); `test_canonical_run::no_double_count` | A |

---

## 4. Per-Phase Eval Suites

Each phase's gate = its table green **+** its Category F visual-pass rows (§8) signed
off **+** no regression in prior phases' suites (the whole commit gate reruns every
time). Format matches pipeline evals §3.

### 4.0 Phase D-pre — Taxonomy Label Tightening *(advisory gate — the only judgment-based phase)*

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `eval_label_stability` (manual) | Two consecutive cluster dry-runs over the same live window | Label-set agreement | A reviewer maps the two label sets 1:1 without guessing | plan D-pre exit; design §17 "generic labels" |
| `eval_label_distinctness` (manual) | Single dry-run's ≤5 labels | Mutual distinguishability | No two labels a PM would treat as the same problem area | design §6 upstream caveat |

### 4.1 Phase D0 — Foundations (migrations, pipeline touches, metric layer)

The load-bearing phase; the largest table. All Category A/C/D unless noted.

**D0.a — Data access & migrations**

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_write_paths` (full) | GuardedWriter + statement matrix: 3 allowed paths, pipeline tables, adversarial SQL shapes | Allow/deny per statement | Allowed paths execute; everything else raises `WritePathViolation` **before** execution; adversarial shapes (multi-statement, `ATTACH`, `PRAGMA`, CTE-wrapped INSERT) all denied | D-C5/7; edge §13.5 |
| `test_readonly_conn` | ReadOnlyDB + an UPDATE | Write attempt | `sqlite3.OperationalError` (readonly), no row changed | arch §2.1 |
| `test_migrations_clean` | Empty DB → apply all | Ledger + schema | All migrations recorded once; expected tables/indexes/views present | arch §3.3 |
| `test_migration_interrupted` | Kill mid-migration (transaction abort injection) | Ledger consistency | DB is "N applied" or "N not applied", never half; re-run resumes at N+1 | edge §3.4 |
| `test_migration_rerun` | Apply all twice; manually pre-added column | Idempotency | Second run no-op; duplicate-column ADD treated satisfied-and-recorded | edge §3.7 |
| `test_backfill_iso_week` | `fx-base` pre-backfill state | NULL fill + format | All non-NULL `review_date` rows filled, zero-padded `YYYY-Www`; NULL dates counted + skipped; re-run is a no-op | edge §2.3, §3.1; DQ-5 |
| `test_backfill_assignments` | `fx-base` + `fx-json` | Explode fidelity | Row counts match JSON lengths; malformed JSON skipped + reported, then DQ-1 trips on exactly that run | edge §3.2, §3.3 |

**D0.b — Canonical run & grain**

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_canonical_run::resolution` | S1 (failed+retry week; double-completed week) | `v_canonical_run` output | Exactly one run per completed week; failed/in_progress excluded; later completed run wins; deterministic tiebreak on equal timestamps | edge §1.1–1.3; DQ-8 |
| `test_canonical_run::no_double_count` | S2 (review assigned by 3 runs) | `v_theme_week` size | Review counted exactly once, in its own week, from canonical(w) only | edge §4.1; D-C8 |
| `test_canonical_run::no_run_week` | Week with reviews, zero runs | Metric layer output | Volume/health present; theme metrics return the "no run" state (distinct from empty slice and hollow-zero) | edge §1.7, §4.3 |
| `test_week_arithmetic` | S11 (year boundary + W53) | `prior_weeks()` + sort order | String sort == chronological sort; baseline windows cross boundaries correctly | edge §2.1–2.2 |
| `test_iso_recompute_on_upsert` | S10 (moved `review_date`) | `iso_week` after upsert | Recomputed to the new week; DQ-5 green after | edge §2.6 |

**D0.c — Metrics & guards**

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_metrics_golden` | `fx-base` vs `golden.json` | Every M-01..M-24 | Exact equality (floats to fixed precision), incl. **G-1 = 0.255**, low-signal week values, boundary-n week, late-arrival case | design §5, §12.2 |
| `test_metrics_golden::version_pin` | `METRIC_VERSION` vs golden's recorded version | Version match | Mismatch fails with "regenerate golden + changelog" message | design §4 rule 3 |
| `test_guards` | Boundary pairs for every §7.1 row (29/30/31 admitted; 19/20/21 rated; 4/5/6 slice; 9/10/11 denom; clamp edges 0.25/4.0) | `Guarded[T]` state | Just-below → guard state with correct `why` string; at/above → real value; clamps inclusive | edge §6.1, §6.3 |
| `test_guards::two_signals` | Window flag set vs weekly-n low, each alone (edge §6.4) | Low-signal resolution + label | Either fires ⇒ low-signal; badge names *which* signal; NULL `runs.low_signal` treated as unknown, not low | edge §6.4, §6.5 |
| `test_guards::division_family` | Zero-denominator cases for M-01a/M-03/M-08/health | Return states | All return "—"/guard state; no exception, no `inf`/`nan` | edge §6.1 |
| `test_guards::empty_baseline` | 4-week low-signal streak | M-01b/M-04b | "no qualifying baseline" state; WoW independent | edge §6.6 |
| `test_metrics_golden::unrated_slice` | S7 zero-rated slice | M-09 | NULL → "unrated"; excluded from ranking; still listed with share | edge §4.4 |
| `test_metrics_golden::not_recorded_states` | DB without `run_stages` / `scrub_report` | M-19 durations, M-21 | `NOT_RECORDED`, never 0 | D-C4; edge §12/§13 gated sources |

**D0.d — Lineage**

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_lineage::exact_and_fuzzy` | S4 incl. real-world pair "Trading Issues" / "User Experience Issues" | Link method + score | Rename links via fuzzy at ≥ threshold; the real pair resolves per tuned thresholds (documented expected outcome, whichever way tuning lands) | design §6 |
| `test_lineage::chain` | S4 A→B→C | Canonical id | All three weeks share A's canonical id; `first_seen_week` never moves | edge §5.3 |
| `test_lineage::injective` | S5 (two themes → one prior canonical) | Per-run mapping | Best score links; second mints NEW + ambiguous flag; never two same-run themes on one canonical id | edge §5.1 |
| `test_lineage::filler_overmerge` | "Trading Experience" vs "Payment Experience" style pair | Non-merge | Distinct roots stay distinct after filler-stripping | design §6; edge §5.2 |
| `test_lineage::empty_normalize` | Label "Issues" | Fallback | Un-stripped normalized form used; no empty-string comparison | edge §5.2 |
| `test_lineage::lookback_expiry` | Theme absent 9 weeks then returns | Minting | New canonical id; expired candidate offered as hint only | edge §5.4 |
| `test_lineage::nonascii` | Accented/Hindi-script label | Normalize survival | Non-ASCII word chars survive; emoji-only label hits the fallback | edge §5.7 |

**D0.e — Contracts & postrun**

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_contracts` (×8) | Each `fx-dq1..8` variant | Exactly one DQ trips | The injected defect trips its contract **and no other**; `fx-base` is 8/8 green | design §3.4; edge §3 |
| `test_postrun_idempotent` | `fx-base`, postrun ×2 | DB byte-diff | Second run changes nothing (excluding its own timestamp log row) | plan D0 exit; arch §4.1 |
| `test_postrun_partial_resume` | Crash injected after lineage, before rules | Resumability | Re-run completes remaining steps only; DQ-4 accurate in between | edge §5.9 |
| `test_postrun_no_canonical` | `--week` with no completed run | Exit behavior | Clean "nothing to do" exit 0; zero writes | edge §1.8 |
| `test_postrun_lock` | Two concurrent postruns | Serialization | Second waits or exits "already running"; no interleaved lineage | edge §12.2 |

### 4.2 Phase D1 — Pulse + Rules Engine Core

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_rules_fire` (R-NEW/ACCEL/VOL/COV) | S3, S4, S14 trigger weeks | Card emitted | Exactly one card, correct class + trigger numbers in payload | design §8.1 |
| `test_rules_silent` (paired) | Adjacent non-trigger fixtures: R-ACCEL on low-signal week; R-NEW on ambiguous-flagged theme; R-VOL on coverage-explained spike; R-COV at 1-week gap | No card | Zero cards from the paired fixture | edge §5.8, §7.6; design §7.2 |
| `test_rule_lifecycle::uniqueness` | Postrun ×2 same week; retry becomes canonical then postrun | Card count | No duplicates, no re-fires (week-keyed UNIQUE + `'-'` sentinel proven: two same-week R-VOL attempts → 1 row) | edge §7.10, §7.11 |
| `test_rule_lifecycle::cooldown` | Dismiss in W30; evaluate W31 (low-signal) and W32 | Re-fire timing | Suppressed W31; eligible W32 (calendar weeks) | edge §7.3 |
| `test_rule_lifecycle::budget` | 7 firing rules incl. 6 crits | Feed shape | Top 5 rendered, rest collapsed; all 7 persisted with status `new`; crits never dropped | edge §7.4; design §7.3 |
| `test_rule_isolation` | One rule raising an injected exception | Other rules | Others persist; failure logged + surfaced; no half-written week | edge §7.9 |
| `test_create_action_idempotent` | Double-click simulation (same rec_id twice) | Inserts | One `actions` row; card `actioned`; second call no-op | edge §7.7 |
| `test_cache_epoch` | Write via second connection under WAL | Epoch change | `PRAGMA data_version` epoch changes; mtime deliberately not consulted | edge §11.3 |
| `test_query_params` | Garbage week / script tag / unknown ids in URL | Fallback | Latest-week fallback + notice; no raw echo of params | edge §11.1 |
| `test_startup_sanity` | Missing DB / empty ledger / fixture marker present | Startup state | Full-page explanatory state; "FIXTURE DATA" banner when marker found | edge §11.6 |
| **F-pass D1** (§8) | Fixture DB, human | Pulse zones 1–7 | Leadership zero-click test + all common states sighted | design §9.1 |

### 4.3 Phase D2 — Themes + VoC + Exports

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_fts_rebuild` | S10 (edited review) after postrun | Search result | Edited text found, stale text not — proves full-rebuild strategy | edge §10.3 |
| `test_fts_sanitize` | `"unbalanced`, `AND OR NEAR`, `*`, emoji-only queries | Query handling | No exception; fallback to literal search where needed, labeled | edge §10.1 |
| `test_quote_export::substring_all` | Basket of valid quotes | Validation | Every quote substring-validates against current stored text before compose | D-C2 |
| `test_quote_export::tamper_rejected` | Basket with one tampered quote | Rejection surface | Tampered quote rejected + shown to PM; others export; nothing silently dropped | edge §10.4 |
| `test_quote_export::stale_text_rejected` | S10: quote basketed, then upsert edits the review | Export-time validation | Rejected with "review text changed since selection" | edge §10.4 |
| `test_quote_export::egress_pii_block` | `fx-dq7` quote in basket | Egress gate | DQ-7 regex over outgoing pack blocks that quote; ops flagged | edge §10.7; D-C1 |
| `test_quote_export::no_send_reference` | `dashboard/` tree | Grep | Zero references to `gmail_send_email` | D-C3 |
| `test_quote_export::allowlist_exact` | Fake MCP with an extra tool | Reachability | Only `google_docs_append`/`gmail_draft_email` callable | edge §13.2 |
| `test_export_ambiguous_failure` | Fake MCP: timeout after possible apply | Retry behavior | No auto-retry; "check the Doc" surface; basket preserved; manual retry labeled as possibly duplicating | edge §10.5 |
| `test_theme_trend_semantics` | S4 (rename, new theme), S1 (no-run week), top-5 dropout week | Trend point types | Rename marker at W22; "new" badge (no arrow) at W28; hollow-zero vs "no run" vs zero-slice all distinct | design §5.3; edge §4.3 |
| **F-pass D2** (§8) | Fixture DB, human | Support persona task | 3 representative quotes for a named issue in < 60 s, timed | design §2 |

### 4.4 Phase D3 — Releases + Actions + Remaining Rules

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_rules_fire::r_reg` | S6 regression version | Card + verdict | One R-REG; M-15 delta matches golden; verdict chip "regressed" | design §8.1 |
| `test_rules_silent::r_reg_undern` | S6 second version (N = 19) | No card | "Too early" chip; zero R-REG | edge §9.3; design §7.1 |
| `test_rules_fire::r_recov` | S8 decaying actioned theme | Card timing | Fires only after 2 sustained observed weeks | design §8.1 |
| `test_rules_silent::r_recov_absence` | S8's second theme (left top-5) | No card | Absence ≠ decline: zero R-RECOV | **edge §7.1 (the trap)** |
| `test_rules_fire/silent::r_stale` | S9 aged action; then status bumped | Card lifecycle | Fires at 3 weeks on top-3 theme; clears next evaluation after bump | design §8.1 |
| `test_version_ordering` | Versions "6.3.9"/"6.3.10"/"1.2.3-beta" | Release table order | Ordered by first-seen week, never string/semver sort | edge §9.1 |
| `test_version_baseline_guards` | Baseline window containing S7 low-signal week + S3 coverage change | M-15 verdict | Low-signal week excluded; ⚠ mix-shift marker present | edge §9.3 |
| `test_action_transitions` | Transition matrix incl. illegal jumps + concurrent update (stale `updated_at`) | Write results | Legal transitions succeed; illegal denied in code; stale update → "changed elsewhere" refresh | edge §8.2, §8.3 |
| `test_payoff_view_guard` | Action with 1 observed week since | View state | "Too early to judge" state, not a two-point verdict | edge §8.5 |
| **F-pass D3** (§8) | Fixture DB, human | Payoff chart | W25 action annotation + decay visible; reads as evidence, not decoration | design §9.6 |

### 4.5 Phase D4 — Ratings + Ops + Hardening + Deploy

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_rules_fire/silent::r_quiet` | Health +12 with no crit/warn; then same with one warn; then with M-04a guard-failed | Card | Fires only in the first case; guard-failed operand ⇒ silent | edge §7.5 |
| `test_funnel_reconciles` | `fx-base` | M-20 vs M-02 | Funnel sums to M-02 within the documented "≈" semantics; labeled excl. duplicates | design §5.5 |
| `test_groq_gauges` | `fx-base` `llm_usage` rows | M-22 | Gauge values equal raw SQL sums over the same buckets | plan D4 exit |
| `test_relink_touches_lineage_only` | Manual re-link on S5's ambiguous pair | Table diffs | Only `theme_lineage` changed; `themes` byte-identical; trends rebuilt next read; open-action prompt shown when the re-link orphans one | D-C7; edge §5.5 |
| `test_pii_failclosed_render` | `fx-dq7` | Text surfaces | VoC/member-tables/quote cards redacted; numeric metrics still render; clears when contract passes | edge §13.1 |
| `test_ro_wal_startup` | Read-only-mounted DB dir | Startup | Precise error naming the WAL/mount issue, not generic failure | edge §12.1 |
| `smoke_auth` (deploy) | Unauthenticated HTTP request to deployed URL | Response | 401/redirect; `DASHBOARD_REQUIRE_AUTH` fallback verified with proxy layer removed in staging | edge §13.4 |
| `smoke_freshness_advance` (deploy) | Pipeline run on deployed volume | Banner | Freshness advances without dashboard restart | plan D4 exit |
| `perf_p95` | Timing logs over the full fixture + live-copy DB, every page rendered 20× | p95 render | < 2 s per page; failures name the slow metric function (feeds the design-§13 materialization trigger) | design §13 |
| **F-pass D4** (§8) | Full app, human | All 7 pages × all 5 states | Complete state matrix sighted (§8.2) | design §9 |

---

## 5. Data-Quality Contract Suite (Category C — runs in CI *and* production)

The same `contracts.py` code is exercised three ways; all three must agree:

1. **CI, fail-closed:** each `fx-dq*` variant trips exactly its contract (§4.1 D0.e).
2. **CI, clean:** `fx-base` passes 8/8 after postrun.
3. **Production, continuous:** every postrun runs DQ-1..8 against the live DB and
   persists results; the ops page renders them (design §9.7). A production DQ failure
   is a **G-category eval failure** — it pages the operator via the red banner, and the
   incident feeds back as a new fixture variant if the cause was novel.

Pass thresholds are binary per contract; there is no "mostly passing".

---

## 6. Integration & Safety Suite (Category D — fakes only, no network)

Consolidated view of the safety-critical evals defined in §4 (they gate every commit
regardless of phase):

| Concern | Evals | The one-line guarantee proven |
|---|---|---|
| Write confinement | `test_write_paths` (+ adversarial), `test_readonly_conn` | The dashboard *cannot* alter pipeline data, even buggy or adversarial code paths |
| Quote integrity | `test_quote_export::substring_all/tamper/stale` | Nothing leaves the system that isn't verbatim from stored, current review text |
| Email safety | `::no_send_reference`, `::allowlist_exact` | Sending email is unreachable by construction |
| PII egress | `::egress_pii_block`, `test_pii_failclosed_render`, DQ-7 | PII that survives upstream scrub still cannot render or export |
| Idempotency | `test_postrun_idempotent`, `test_rule_lifecycle::uniqueness`, `test_create_action_idempotent`, `test_migration_rerun` | Re-running anything is a no-op, never a duplicate |
| No LLM | `test_no_llm_import` | Zero Groq spend by the dashboard, provable from the import graph |

MCP is always the **fake client** in CI (pipeline evals convention). The single live-MCP
check — "export produces a real Doc against a test document" (plan D2 exit) — is a
pre-release manual step, never in the commit gate.

---

## 7. Live-DB Acceptance Suite (Category E — the fixture suite's reality check)

Run against a **copy** of the production DB at phase gates; D0 and D4 cannot close
without these. These evals assert *relationships*, not absolute values (real data
changes weekly):

| Eval | Assertion on the live copy | Gate |
|---|---|---|
| `accept_backfill_iso` | 100 % of dated reviews have `iso_week`; DQ-5 sample (n ≥ 200) exact; zero non-zero-padded values | D0 |
| `accept_backfill_assignments` | Per historical run: assignment count == `member_review_ids` lengths (or the run is on the skip report); DQ-1/DQ-2 green | D0 |
| `accept_canonical_w28` | Exactly one canonical run resolves for 2026-W28 despite the nine observed runs; its theme set matches the completed run's | D0 |
| `accept_contracts_live` | DQ-1..8 green (or each red one has a written, dated waiver naming the cause — e.g. DQ-4 pending first postrun) | D0 |
| `accept_touches_endtoend` | One full pipeline run on a scratch clone exercises all five touches: iso_week set on new rows, assignments written, `low_signal` populated, `filter_audit.run_id` stamped, `scrub_report` artifact present | D0 |
| `accept_funnel_gauges` | M-20 reconciles to M-02 ("≈" documented delta ≤ the duplicate-absorption bound); M-22 equals raw `llm_usage` sums | D4 |
| `accept_history_sane` | Weekly volume/health over the backfilled ~6 weeks contains no impossible values (health ∈ [−100, 100], volumes ≥ 0, weeks contiguous or explained by M-23) | D0 |
| `accept_perf_live` | `perf_p95` (§4.5) repeated against the live copy | D4 |

**Waiver rule:** an acceptance eval may only be waived in writing, with cause and expiry,
recorded in the phase sign-off — never silently skipped. (This is the mechanism that
keeps "green on fixtures, wrong in prod" from shipping.)

---

## 8. Manual Visual / Persona Pass (Category F — the rubric)

One pass per phase gate over the fixture DB (which contains every state by
construction — arch §8), plus a full pass at release. Each row is a named check with a
binary outcome recorded in the phase sign-off; "looks fine" is not a recordable result.

### 8.1 Persona tasks (timed, from design §2)

| # | Task | Persona | Pass |
|---|---|---|---|
| F-1 | Open Pulse; answer "are we okay this week?" using zones 1–3 only | Leadership | Answered correctly (vs golden) with **zero clicks**, < 2 min |
| F-2 | Find 3 representative quotes for the fixture's top complaint | Support | < 60 s from VoC landing |
| F-3 | Walk into "planning": name this week's #1 priority theme, its trend, and the evidence | PM | Ranked list + 2 quotes + trend reached in ≤ 4 clicks |
| F-4 | Post-run check: did the run succeed, is coverage intact, any DQ reds? | Operator | All three answered from Pipeline Health alone, < 1 min |

### 8.2 State matrix

Every page × every common state (design §9): loading, empty-with-unlock-copy,
low-signal (hatched + badge naming which signal), guard-failed (grey + why), DQ-failed
banner (+ DQ-7 redaction on text surfaces). 7 pages × 5 states = **35 cells**; each
must be *sighted* (screenshot in the sign-off). The fixture provides every state; if a
cell can't be produced, that's a fixture gap to fix, not a cell to skip.

### 8.3 Honesty spot-checks (design §10.2 "says who?")

| # | Check | Pass |
|---|---|---|
| F-5 | Pick any 3 numbers at random across pages; trace each to its M-xx, its guard state, and its trigger/components | All 3 traceable on screen (tooltip/expander), no dead ends |
| F-6 | Every average on screen has its distribution one hover/click away | No orphan averages |
| F-7 | Every trend chart has its coverage ribbon; every time axis has release markers where versions exist | No naked trends |
| F-8 | M-11 bars show share/severity/trend components alongside; every card shows trigger numbers + "fired at" provenance | No black-box numbers |
| F-9 | Nothing anywhere says "sentiment"; health is labeled "rating-derived" at every occurrence | design §3.3 |
| F-10 | The three theme-absence renderings (zero slice / not-in-run hollow / no-run gap) are visually distinguishable side by side | edge §4.3 |

---

## 9. Whole-Project Release-Gate Scorecard

"Launch ready" is a composite gate. All six rows green; same enforcement stance as the
pipeline scorecard.

| # | Gate | Definition | Pass criterion | Tier |
|---|---|---|---|---|
| 1 | **Constraint coverage** | Every D-C1–D-C8 eval (§3) green | 8/8 | Commit |
| 2 | **P0 edge-case coverage** | Every P0 in edgecases.md maps to a named eval/check here and is green | **43/43** P0 cases mapped + green (coverage list auto-generated by a meta-test that fails on unmapped P0s) | Commit + pre-release |
| 3 | **Golden determinism** | `test_metrics_golden` + all fire/silent pairs + lifecycle walk on `fx-base` | Exact; zero flakes over 3 consecutive CI runs | Commit |
| 4 | **Live-DB acceptance** | §7 suite on a fresh prod copy | 8/8 or written waivers | Pre-release |
| 5 | **Visual/persona pass** | §8 rubric, full | F-1..F-10 + 35/35 state cells recorded | Pre-release, human |
| 6 | **Deploy smoke** | `smoke_auth`, `smoke_freshness_advance`, fixture-marker absent in prod | All pass on the deployed URL | Release candidate |
| — | *Post-launch week-1 confirmation* | First real weekly cycle: pipeline run → postrun → fresh Pulse with zero operator intervention; DQ 8/8; no metric-drift log entries unexplained | Advisory but expected; failures open P0 tickets | Week 1 |

**Release decision rule:** rows 1–3 green on the shipping commit; rows 4–6 green on the
release candidate. Any red is a launch blocker. The week-1 confirmation is the first
G-category checkpoint, not a launch gate.

---

## 10. Continuous Production Evals (Category G — after launch)

The dashboard is itself a measurement instrument; these evals measure the instrument in
service. All are cheap and ride the existing weekly cadence:

| Eval | Mechanism | Cadence | Acting threshold |
|---|---|---|---|
| **Contracts in production** | DQ-1..8 every postrun, persisted + ops banner | Weekly (auto) | Any red → operator investigates same day; novel cause → new fixture variant + eval before the fix (§1 stance) |
| **Metric drift log** | Postrun compares past weeks' M-01/M-04 to their previous computation; logs revisions (edge §3.6) | Weekly (auto) | Unexplained revision (no upsert trail) → P0 ticket: determinism is broken |
| **Alert precision** | Ratio of dismissed-within-7-days cards to total cards, per rule, trailing 8 weeks (read from `recommendations.status` — no new instrumentation) | Monthly review | Rule with > 60 % fast-dismissal → threshold retune proposal (design §17 alert-fatigue risk, now measured instead of feared) |
| **Guard load** | Share of on-screen values in a guard state, per page, from timing/render logs | Monthly review | Sustained > 50 % on Pulse after week 6 → revisit min-N config (design §17 "looks empty" risk) |
| **Lineage queue health** | Ambiguous links open > 2 weeks; manual-relink rate | Weekly 1-min operator scan | Rising relink rate → revisit D-pre taxonomy prompt (upstream fix, not threshold fiddling) |
| **Perf trigger** | p95 render per page from timing logs | Weekly (auto) | p95 > 2 s sustained 2 weeks → materialize `metrics_weekly` (design §13; the *only* sanctioned trigger) |
| **Golden re-baseline discipline** | CI meta-check: `golden.json` may only change in a PR that also bumps `METRIC_VERSION` and touches the design changelog | Every commit | Violation blocks merge |

---

## 11. Cadence & Tooling

Proportional and inherited: `pytest` over the seeded fixture DB, a fake MCP client, zero
network in the commit gate, `ruff`/`black`. One addition: **`pytest-randomly` off / seed
pinned** — golden determinism (scorecard row 3) requires bit-identical fixture builds.

| Tier | What runs | Trigger | Cost |
|---|---|---|---|
| **Commit gate** | Categories A + C + D: §4 deterministic suites for all built phases, D-C traceability (§3), P0 meta-coverage check (§9 row 2), import-graph checks (`pages/` ∌ `db.py`; no Groq import), lint | Every commit / PR | Seconds–minutes, exact, no network |
| **Phase gate** | Commit gate + that phase's Category E acceptance rows (§7) + Category F rows (§8) + prior phases' F-passes unregressed | Phase sign-off | ~1 h incl. human pass |
| **Pre-release** | Full §7 on fresh prod copy, full §8, `perf_p95`, live-MCP single Doc export against a test doc | Release candidate | Half a day |
| **Production (G)** | §10 table | Weekly auto + monthly review | Rides postrun; ~1 min/week human |

**Rules (inherited + dashboard-specific):**

- No live MCP, no live DB, no network in the commit gate. The live DB appears only as a
  *copy* in Category E; the deployed URL only in smoke tests.
- **A red A/C/D eval or unmapped P0 blocks merge.** A red E or F row blocks the phase.
  G findings open tickets on the thresholds above.
- **Fixtures before fixes:** every production incident becomes a fixture scenario + eval
  in the same PR as (or before) its fix.
- **The fixture DB is the demo DB.** Any state a stakeholder is shown must be a state
  the eval suite can reproduce (`DASHBOARD_DB=…/out.db`) — with the FIXTURE DATA banner
  making sure nobody mistakes it for production (edge §11.6).
