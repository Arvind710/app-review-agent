# App Review Analyst Agent — Dashboard Edge Cases & Corner Scenarios

> A pre-launch checklist and code-review companion for the **dashboard**, tracing every
> edge case to a concrete component, metric, flow, or constraint in
> [`dashboarddesign.md`](./dashboarddesign.md) (design v3),
> [`architecture.md`](./architecture.md) (arch v1), and
> [`implementationplan.md`](./implementationplan.md) (plan D-pre/D0–D4); how each
> handling is *measured* lives in [`evals.md`](./evals.md).
> The pipeline's own edge cases live in [`../pipeline/edgecases.md`](../pipeline/edgecases.md)
> and are **not** repeated here — this doc starts where the pipeline's data lands in
> SQLite.
>
> **Priority legend** (same as the pipeline doc):
> - **P0 — must-handle for MVP.** Launch blocker: wrong numbers shown as right ones,
>   privacy/safety violation (D-C1..D-C8), silent data corruption, or a crash on a
>   routine input.
> - **P1 — should-handle.** Degrades trust or operability; will likely bite within the
>   first month of real weekly runs.
> - **P2 — can defer.** Rare, cosmetic, or explicitly documented as a limitation.
>
> Section order mirrors the data's path through the dashboard: identity → grain →
> backfill → slices → lineage → guards/metrics → rules → actions → releases → VoC/export
> → UI state → concurrency/ops → security. Each section names the test suite(s)
> (design §12.2) that must cover its P0 rows.
>
> Cases marked **⚠ observed** are already present in the live DB — they are not
> hypothetical.

---

## 1. Canonical-Run Resolution & Week Identity (design §3.0.1, arch §3.2; `test_canonical_run`)

The single highest-stakes area: get this wrong and every theme number double-counts or
reads a failed run. The live DB already has nine W28 runs.

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 1.1 | **A week has runs but none completed** (all failed/in_progress — ⚠ observed: W28 has failed `publish_doc` runs alongside completed ones; a fully-failed week is one bad Monday away). | `v_canonical_run` yields no row for that week. Theme metrics render "no completed run for W{n}" (empty state naming the failed stage from `runs`), never zeros. Volume/health (review-grain, run-independent) still render. Freshness banner pins to the last canonical week. | P0 |
| 1.2 | **Two completed runs for the same week** (⚠ observed: retry after success). | `MAX(timestamp)` picks the later; DQ-8 asserts exactly one resolution. Earlier completed run's themes/assignments are dead rows — never read, never deleted. | P0 |
| 1.3 | **Two completed runs with identical `timestamp`** (second-resolution granularity + fast retry, or clock reset). | SQLite bare-column pick would be arbitrary → make the tiebreak deterministic: `ORDER BY timestamp DESC, run_id DESC LIMIT 1` semantics in the view (or in `metrics.py`). Document the tiebreak; DQ-8 still asserts uniqueness of the *resolution*, not of candidates. | P1 |
| 1.4 | **A retry completes *after* postrun already processed the week** — canonical(w) changes retroactively. | Re-running postrun re-links lineage to the new theme set (arch §4.1); recommendations stand (week-keyed UNIQUE — design §8.3); slices silently switch to the new run. The ops page run history shows both runs with the canonical mark moved. Payload numbers frozen in `recommendations.payload_json` may now disagree with recomputed metrics — cards show their **fired-at** numbers by design; add "as of run …" provenance line to the card. | P1 |
| 1.5 | **`runs.status/stage` vocabulary drifts** (a future pipeline change renames `done`/`completed`). | `v_canonical_run` filter values live in one place (the view); DQ-8 turning "0 canonical runs despite completed-looking rows" is the tripwire — surface a distinct contract message ("no run matches canonical criteria — vocabulary drift?"). | P1 |
| 1.6 | **Week has a canonical run but zero themes** (cluster produced none — tiny window). | Theme board renders its empty state ("run completed; no themes met the clustering threshold"), not an error; DQ-1 trivially passes (0 = 0); rules needing themes are silent. | P1 |
| 1.7 | **Pipeline skipped a week entirely** (operator on holiday — no runs at all for W{n}). | Week appears in volume/health trends (reviews still arrived, iso_week backfilled by the *next* run's ingest); theme trend shows a gap (no slice), rendered as "no run", visually distinct from hollow-zero "not in top 5" (design §5.3). Baselines treat it per §7.2 (its M-01 may still qualify). | P0 |
| 1.8 | **`--week` passed to postrun for a week with no canonical run.** | Postrun exits cleanly with "nothing to do for W{n}" — not an exception, not a partial write. | P1 |

---

## 2. ISO-Week Grain & Date Arithmetic (design §3.2a, §4.5; `test_metrics_golden`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 2.1 | **Year boundary: late-December reviews belong to week 1 of the next ISO year, and some years have W53** (e.g. 2026-12-28 → 2026-W53; 2025-12-29 → 2026-W01). | `date.isocalendar()` handles this correctly — the *edge* is consistency: every consumer sorts and compares `iso_week` as a string, so the format **must** be zero-padded `YYYY-Www` (`2026-W07`, never `2026-W7`). Backfill, normalize touch, and fixture generator all emit the same format; a golden test asserts string-sort == chronological-sort across a year boundary including a W53 year. | P0 |
| 2.2 | **"Prior 4 weeks" arithmetic across the year boundary** (baseline for 2027-W02 = 2026-W52/53 + 2027-W01). | Week arithmetic uses `isocalendar`-aware date math in `metrics.py` (one helper: `prior_weeks(w, n)`), never string decrement. Golden case pinned across a boundary. | P0 |
| 2.3 | **`review_date` NULL or unparseable** (export drift; pipeline admits it). | `iso_week` stays NULL; the review is excluded from weekly metrics (it has no week) but still counted in an "undated" bucket on the ops page so the loss is visible, and still searchable in VoC (no week chip). Backfill logs the count. | P1 |
| 2.4 | **`review_date` in the future** (device clock garbage; the pipeline's window stage filters these from clustering but they persist in `reviews`). | Weekly metrics ignore weeks beyond the latest canonical week for baselines/trends; a future-dated review shows in its (future) week only if the operator navigates there, with the standard "no run" state. Not silently dropped. | P2 |
| 2.5 | **Timezone: `review_date` carries a time component; a review at 23:30 UTC Sunday lands in a different week than local time suggests.** | Convention fixed once: ISO week of the **UTC date** of `review_date`. Documented in the glossary; DQ-5 validates against the same convention, so drift is impossible. | P2 |
| 2.6 | **A review is re-served by the source and upserted with a new `review_date`** (store edits move the date). | Its `iso_week` must be recomputed on upsert (the normalize touch writes it on every persist, not only inserts). Otherwise DQ-5 catches the mismatch. Past-week metrics legitimately shift — see §3.6 for the trust implication. | P0 |

---

## 3. Migrations & Backfills (arch §3.3, plan D0.1–D0.2; `test_contracts`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 3.1 | **Backfill run against the live DB corrupts it** (bug in the explode/week-compute). | Plan D0.2 protocol is mandatory: copy → backfill → DQ-5/DQ-1 on the copy → then live, after a backup. Backfills touch only NULL targets (idempotent), so a re-run repairs rather than compounds. | P0 |
| 3.2 | **`member_review_ids` JSON is malformed, empty, or `NULL`** for a historical theme (⚠ plausible: hand-edited or crash-truncated rows). | `backfill_assignments.py` skips the row, logs `theme_id` + reason, and reports a summary count; DQ-1 then fails **loudly** for that run (Σ member_count ≠ assignment count) with the theme named — visible, not silent. | P0 |
| 3.3 | **`member_review_ids` references a `review_id` not in `reviews`** (review predates retention or ids drifted). | Insert the assignment anyway? No — skip and count; DQ-2 exists to catch exactly this, and the skip log feeds the ops page. Slices simply lack that member. | P1 |
| 3.4 | **Migration interrupted mid-apply** (Ctrl-C, disk full, container OOM). | Each migration applies in one transaction and records its ledger row in the same transaction — the DB is always "migration N fully applied" or "not applied". Postrun re-run resumes at N+1. Pages render the "migrating" banner if the ledger is behind the code's expected version (arch §5.3). | P0 |
| 3.5 | **Dashboard code older than the DB schema** (rollback of the app after migrations ran). | Additive-only schema means old code ignores new columns/tables — reads still work. The ledger version being *ahead* of the code's known list is logged as a warning, never an error. | P1 |
| 3.6 | **A store-edited review is upserted with different `rating`/`text` — historical metrics silently change** (M-04 for a past week shifts after the fact). | Accepted and honest (the store is the source of truth), but must be *visible*, not silent: postrun logs week-level metric drift when a past week's M-01/M-04 changes vs its last computation (cheap: compare against the freshness snapshot). Ops page shows "history revised for W{n}" note. Quote packs are protected independently (§10.4). | P1 |
| 3.7 | **`ALTER TABLE ADD COLUMN` fails because a column already exists** (operator ran a migration manually once). | Migration runner treats "duplicate column" on an ADD COLUMN as satisfied-and-record, or checks `pragma table_info` first — never leaves the ledger inconsistent with reality. | P1 |
| 3.8 | **Historical weeks that predate any run can never get theme slices** (reviews backfilled to W23 but the first canonical run is W28). | Expected: theme trends begin at the first canonical week; the coverage calendar (M-23) shows why. Empty-state copy on theme pages names the first themed week. Never render 0-share points for pre-run weeks. | P0 |

---

## 4. Weekly Slices & Theme Metrics (design §5.3, arch §3.2; `test_metrics_golden`, `test_canonical_run`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 4.1 | **A review appears in multiple runs' assignments** (⚠ guaranteed: windows overlap ~90 %). | Only canonical(w)'s assignments joined to `rv.iso_week = w` count (the `v_theme_week` double joins). `test_canonical_run` asserts a fixture review assigned by 3 runs is counted once. | P0 |
| 4.2 | **Same review assigned to two themes within one run** (clustering allows overlap or a bug). | DQ-1 still passes (it compares totals), so add the check where it belongs: slices tolerate it (share sums may exceed coverage) but M-08a > 100 % is the tripwire — cap display at 100 % with a ⚠ "overlapping assignments" tooltip and log it. | P1 |
| 4.3 | **Theme exists in canonical(w) but its week-w slice is empty** (all its members are older window weeks). | `share_t_w = 0` is real and rendered (the theme genuinely had no week-w voice) — distinct from "not in run" (no row at all → hollow point) and "no run" (§1.7). Three states, three renderings. | P0 |
| 4.4 | **Slice has members but none rated** (`rating` NULL across the slice). | M-09 → NULL → "unrated" badge; theme excluded from priority ranking (design §5.3) but still listed with share. R-ACCEL cannot fire on it (M-09 term missing). | P0 |
| 4.5 | **All five themes score priority 0** (all unrated or all shares 0 for the week). | Priority board falls back to share-ordered with a "priority unavailable this week" note — never an empty board when themes exist. | P2 |
| 4.6 | **Theme trend baseline weeks are all low-signal or absent** ("prior 4 weeks where t appeared" is an empty set with ≥2 observations impossible). | M-10 rule already covers it: < 2 prior observations → "new"/"—", trend = 1.0 for scoring. Guard boundary tested (`test_guards`). | P0 |
| 4.7 | **Priority ties** (two themes at identical M-11). | Deterministic secondary sort (share desc, then canonical id) so ranking is stable across reruns — no flickering #1 between page loads. | P2 |
| 4.8 | **M-08a coverage near zero** (canonical run's window barely samples the current week — e.g., run executed Monday morning). | Coverage chip per design §5.3 (< 80 % → ⚠); at < 20 % add "themes reflect early-week data only". Never suppress the shares — annotate them. | P1 |
| 4.9 | **Late-arriving reviews push M-01_w up after canonical(w) ran** — shares for w drift down over subsequent ingests. | Accepted (denominator is honest); M-08a makes it visible. Golden test pins one late-arrival case so the behavior is intentional, not accidental. | P1 |
| 4.10 | **`member_count` drifts from assignment count for a canonical run** (pipeline bug after a resume). | DQ-1 red banner names the run; analytics keep using assignments (source of truth per design §17); member_count is display-only on the ops page. | P0 |

---

## 5. Theme Lineage (design §6, arch §2.4; `test_lineage`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 5.1 | **Two themes in the *same* run both match the same prior canonical theme** (the taxonomy split a theme; both halves fuzzy-match the old label). | Lineage must stay **injective per run**: best-scoring theme takes the link; the other falls through to NEW + `ambiguous` flag for the ops queue. Otherwise `v_theme_week` silently merges two current themes into one canonical series. Fixture case required. | P0 |
| 5.2 | **Normalization strips a label to nothing** ("Issues" → "" after filler-token removal). | Fall back to the un-stripped normalized label for matching; never compare empty strings (everything matches everything at 1.0). | P0 |
| 5.3 | **Rename chain across weeks: A → B → C.** | Each link resolves to the *canonical* id (A's), not the previous label's theme_id — matching runs against canonical themes' **latest** labels within the lookback, and `first_seen_week` never changes. Fixture already has one rename; extend to a chain. | P1 |
| 5.4 | **Theme disappears for 9+ weeks, then returns** (outside the 8-week lookback). | By design it mints a new canonical id (design §6 rationale) — the old series ends, a "new" badge appears. Ops queue is the correction path if the operator disagrees (manual re-link to the old id is allowed and audited). Document in the theme detail: "possibly related: {expired candidates ≥ threshold}" as a hint, not a link. | P1 |
| 5.5 | **Manual re-link changes a theme's canonical id after rules fired and actions were created against the old id.** | Cards keep their frozen payload (provenance). Actions, however, are *live* trackers: on a re-link that orphans a canonical id referenced by open actions, the ops flow prompts "N open actions reference the retired id — move them to {new id}?" — explicit, logged, GuardedWriter-only. Never silent re-pointing, never a dead payoff chart without explanation. | P1 |
| 5.6 | **Manual re-link creates a merge** (operator points theme's id at an existing canonical) mid-history. | Allowed; trends recompute through `v_theme_week` naturally. The lineage history panel shows the manual link with before/after, and the trend line gets a rename/merge marker at that week (design §5.3 drift-surfacing stance). | P1 |
| 5.7 | **Non-ASCII / emoji / mixed-case labels** (LLM labeling drift). | `normalize` lowercases and strips punctuation but must not strip non-ASCII word characters (a Hindi or accented label should survive); similarity operates on what remains. Emoji-only labels normalize to "" → §5.2 fallback. | P2 |
| 5.8 | **Every theme in a new week is flagged ambiguous** (taxonomy rewrite — all labels changed at once, e.g., after D-pre lands). | The ops queue renders all of them with bulk-confirm; rules that depend on M-12 (R-NEW) hold off for ambiguous-flagged themes that week (a taxonomy rewrite must not fire five "new theme" cards). Explicitly: R-NEW skips themes whose lineage row is flagged ambiguous. | P1 |
| 5.9 | **Lineage runs before assignments/backfill exist for the run** (postrun ordering bug or partial failure). | Postrun sequencing is fixed (arch §4.1: lineage → contracts); DQ-4 catches a skipped lineage, and a lineage crash aborts before contracts so the banner shows the true state. Each postrun step is separately resumable. | P1 |

---

## 6. Guards & Metric Edge Values (design §5, §7; `test_guards`, `test_metrics_golden`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 6.1 | **Division-by-zero family:** M-01a with prior week = 0; M-03 with M-02 = 0; M-08 with M-01_w = 0; health with 0 rated reviews. | Every ratio in `metrics.py` goes through one guarded-div helper returning the design-specified "—"/guard state; SQL views use `NULLIF`. `test_guards` enumerates each. | P0 |
| 6.2 | **A week with reviews but zero rated** (all NULL ratings — Play exports sometimes omit). | M-04/M-05/M-06 → guard state "no rated reviews"; volume metrics still render; the week still counts toward volume baselines but never health baselines. | P0 |
| 6.3 | **Exact boundary values:** week with exactly 30 admitted; version with exactly 20 rated; slice of exactly 5; denominator exactly 10; trend exactly at clamp 0.25/4.0. | Comparisons are `≥ min` passes (inclusive), clamp inclusive; every §7.1 row gets a just-below/at-boundary test pair (design §12.2). Off-by-one here silently reclassifies weeks. | P0 |
| 6.4 | **The two low-signal signals disagree** (window flag set but week has 200 reviews, or vice versa — ⚠ plausible with threshold 50 over 10 weeks vs 30 over 1). | "Either fires" per design §7.2, but the badge names *which*: "low signal (pipeline window)" vs "low signal (weekly n=12)". Conflating them confuses the operator debugging why alerts are silent. | P1 |
| 6.5 | **`runs.low_signal` is NULL for pre-touch historical runs.** | NULL ≠ 0: treat as "unknown → fall back to the weekly N rule only". Never treat NULL as low-signal (it would hatch all history). | P0 |
| 6.6 | **All four baseline weeks excluded** (low-signal streak) for M-01b/M-04b. | Baseline → guard state "no qualifying baseline"; WoW may still render if w−1 qualifies. R-VOL/R-QUIET cannot fire without a baseline (their triggers reference it). | P0 |
| 6.7 | **Rating outside 1..5** (DQ-3 trip: a 0 or 6 from export drift). | Contracts flag it; metrics defensively clamp the *denominatorship* (exclude invalid ratings from rated counts) so one bad row doesn't shift health while the banner is up. | P1 |
| 6.8 | **Health at exact extremes** (−100 or +100 with tiny n). | Renders normally *if* guards pass (n ≥ 10 for percentages); the M-05 distribution pairing (design §3.3) is the honesty backstop. | P2 |
| 6.9 | **Sparklines with < 4 points** (cold start). | Draw what exists with no interpolation; if < 2 points, show the value without a sparkline — never a fake flat line. | P1 |

---

## 7. Rules Engine & Recommendations Lifecycle (design §8; `test_rules_fire`/`_silent`, `test_rule_lifecycle`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 7.1 | **R-RECOV false positive when the theme simply left the top-5** (absence is not zero — design §5.3 hollow-point rule). | R-RECOV's "share fell ≥ 40 %, sustained 2 weeks" must require **observed slices** (theme present in canonical run) in both sustaining weeks. Absence → not eligible, no card. Paired silent fixture required. | P0 |
| 7.2 | **R-STALE when the theme vanished entirely** (action open, theme no longer measured). | Trigger requires "still top-3 by M-11" — unmeasured theme can't be top-3, so silent. The *tracker* (not a card) shows "theme no longer observed" on the action row so it isn't forgotten forever. | P1 |
| 7.3 | **Dismissal cooldown interacting with low-signal weeks** (dismissed in W30; W31 low-signal; does it re-fire W32?). | Cooldown counts **calendar ISO weeks**, not evaluated weeks — dismissed W30 → eligible from W32 regardless of what happened in W31. Deterministic and explainable. `test_rule_lifecycle` case. | P1 |
| 7.4 | **More than 5 cards of class `crit`** (bad week: R-REG + multiple R-ACCELs). | Budget applies after ranking — the collapse holds even for crits ("2 more critical (expand)"). Never silently drop a crit; collapsed ≠ suppressed (all persist with status `new`). | P0 |
| 7.5 | **R-QUIET when there are no cards at all and health WoW is unavailable** (M-04a guard-failed). | R-QUIET requires a *computed* M-04a ≥ +10 — guard-failed operand → silent. "No news" is an empty feed with the standard empty-state copy, not a fabricated good-news card (D-C4). | P0 |
| 7.6 | **R-VOL when the volume swing is explained by a coverage change** (Play export resumed after a gap — ⚠ will happen). | The "not explained by a coverage change" clause (design §8.1) is code: if M-23 shows a source appearing/disappearing between w−1 and w, R-VOL is suppressed and R-COV (or its resolution) tells the story instead. Paired fixtures both ways. | P0 |
| 7.7 | **"Create action" clicked twice / double-submitted** (Streamlit rerun on interaction). | Idempotency key: one `actions` insert per (rec_id) — the card's `actioned` status is checked-and-set in the same transaction as the insert; second click is a no-op with a toast. | P0 |
| 7.8 | **Card's theme deep-link targets a theme not in the current week's board** (card from 3 weeks ago, theme faded). | Deep-link opens Theme detail (always valid for any canonical id) rather than the board; detail renders history even for a currently-absent theme. | P2 |
| 7.9 | **Rule evaluation crashes on one rule** (bug in a threshold comparison). | Per-rule isolation: one rule's exception is caught, logged, surfaced as an ops-page warning ("R-ACCEL evaluation failed for W{n}"), and the other rules still persist. Never a half-written week (all-or-nothing per rule, not per week). | P1 |
| 7.10 | **Postrun evaluates a week twice with changed metrics between** (late reviews arrived — trigger values now differ). | `INSERT OR IGNORE` keeps the original card (frozen payload, §1.4); a rule newly crossing its threshold on re-evaluation *does* insert (it wasn't there before). A rule no longer meeting its threshold does **not** retract its card — cards are a log, not a live query. Documented in card footer ("fired {date}"). | P1 |
| 7.11 | **`canonical_theme_id` NULL uniqueness** — SQLite treats NULLs as distinct in UNIQUE, so two R-VOL cards for the same week would both insert. | Non-theme rules write a sentinel (`'-'`) instead of NULL in the unique key column (or a partial unique index) so week-level rules are truly once-per-week. `test_rule_lifecycle` covers it. | P0 |

---

## 8. Actions Tracker (design §9.6, §3.2d; `test_write_paths`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 8.1 | **Action created in a week that later gets a new canonical run** (slices shift under the payoff chart). | Payoff view reads current metrics (live), action row keeps `iso_week` + `run_id` provenance; a "history revised" note (§3.6) covers the rare drift. | P2 |
| 8.2 | **Status transition races** (two tabs: one sets `done`, other sets `dropped`). | Last-write-wins on a single row is acceptable for a single-team tool, but the UPDATE is conditional on `updated_at` matching what the tab last read — on mismatch, refresh and show "changed elsewhere". Cheap optimistic concurrency. | P1 |
| 8.3 | **Illegal status jump** (e.g., `done` → `accepted`). | The CHECK constraint validates values, not transitions; `GuardedWriter`'s action-update path validates the transition table in code. Backwards moves allowed only `done/dropped → in_progress` (reopen), logged. | P2 |
| 8.4 | **Action text is empty / whitespace on manual add.** | Form validation; DB `NOT NULL` is the backstop. | P2 |
| 8.5 | **Payoff view for an action whose theme has < 2 observed weeks since the action.** | "Too early to judge — {n} more weekly runs needed" state; R-RECOV independently guarded (§7.1). Never a two-point trend presented as a verdict. | P1 |

---

## 9. Version / Release Metrics (design §5.4; `test_guards`, `test_rules_*` for R-REG)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 9.1 | **Version strings don't sort semantically** ("6.3.10" vs "6.3.9", "1.2.3-beta", whitespace variants — ⚠ likely across two stores). | Never sort or compare version strings; order releases by **first-seen week** (design §9.4 already says sorted by first-seen). Dedup trims whitespace but preserves case/format for display. Two spellings of one release ("6.3" vs "6.3.0") stay separate rows — merging would be fabrication; a P2 note in the UI explains. | P0 |
| 9.2 | **The same version ships on both stores at different times** (staged rollout). | M-15's "4 weeks preceding first appearance" uses global first-seen; the per-source coverage split (design §5.4) is the disclosure. Optional per-source verdict deferred. | P2 |
| 9.3 | **Pre-release baseline window contains low-signal weeks or a coverage change.** | Low-signal weeks are excluded from the baseline (may leave < 4 weeks — then N-guard decides); a coverage change inside the window adds the ⚠ mix-shift marker to the verdict chip (design §7.4). | P0 |
| 9.4 | **Version first seen in backfilled history** (release predates the dashboard and most stored reviews). | "Too early/insufficient pre-release data" — the baseline window may have zero stored reviews; guard, don't extrapolate. Release markers on trends render only within the data range. | P1 |
| 9.5 | **`app_version` NULL share spikes in one week** (one store's export dropped the field). | `version_coverage_w` split by source makes it visible; version metrics compute over the covered subset (design §7.4); a coverage drop > 30 pts week-over-week gets an ops-page warning (it silently weakens M-15). | P1 |
| 9.6 | **A version with reviews spread so thin no week passes guards, ever.** | Row renders grey with cumulative N and "too early" indefinitely — honest. M-17 uptake still shows its adoption curve (volume needs no rating guard). | P2 |
| 9.7 | **M-16 for a version whose weeks include the current partial week.** | "Same weeks" for the overall-share denominator = the version's observed weeks including partial; symmetric numerator/denominator so the ratio stays fair. Golden-pinned. | P2 |

---

## 10. Voice of Customer, Quote Basket & MCP Export (design §9.5, arch §2.8/§4.3; `test_quote_export`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 10.1 | **FTS5 query syntax from users** (`"unbalanced quotes`, `AND OR NEAR`, `*`, hyphens — FTS5 raises on malformed queries). | Sanitize: wrap user input as a quoted phrase-or-terms query (escape embedded `"`); on FTS syntax error, fall back to `LIKE` match and note "literal search". Never a stack trace on a search box. | P0 |
| 10.2 | **Search matches thousands of rows / empty query / emoji-only query.** | Paginate (server-side LIMIT/OFFSET), empty query → prompt state, no-hit → suggest removing filters. | P1 |
| 10.3 | **FTS index stale after review upserts** — incremental refresh keyed on `created_at` **misses edited rows** (upsert doesn't change `created_at`). | Known flaw of the incremental key: at this scale (~10³–10⁴ rows), postrun does a **full FTS rebuild** instead — seconds of work, zero staleness. (If volume ever forces incremental, switch the key to a proper `updated_at` or triggers.) Arch §2.2's incremental note is superseded by this. | P0 |
| 10.4 | **Quote selected in the basket, then the underlying review is upserted with edited text before export.** | Exactly why export re-validates: substring validation runs against **current** stored text at export time; a mismatch surfaces the quote as rejected with "review text changed since selection". Never export the stale wording (D-C2). | P0 |
| 10.5 | **`google_docs_append` times out / errors after the request may have been applied** (append is not idempotent — a blind retry duplicates the pack). | On ambiguous failure: do **not** auto-retry. Surface "export may or may not have completed — check the Doc" with the Doc link and a manual retry button labeled as potentially duplicating. Basket is preserved either way (arch §5.3). | P0 |
| 10.6 | **Quote pack exceeds a single append's practical size** (PM baskets 100 quotes). | Cap the basket (config, e.g. 30) with UI counter; beyond that, "export in batches". Prevents both API limits and unreadable evidence packs. | P2 |
| 10.7 | **Quote text containing Docs-markup-significant characters or looking like PII** (an email-shaped string that survived scrub — scrub failure upstream). | Text is inserted as plain text (no markup interpretation). Export runs the DQ-7 regex set over the outgoing pack as a final gate — a hit blocks that quote and flags the ops page (defense in depth for D-C1 at the *egress* point). | P0 |
| 10.8 | **`dashboard.export.doc_id` unset / MCP auth token expired.** | Config-missing → export button disabled with setup hint; auth failure → actionable error naming the MCP env var, basket intact. | P1 |
| 10.9 | **Draft email requested with no configured recipient.** | Falls back to the pipeline's self/alias default (C10 convention); never an empty `to:` field. | P2 |
| 10.10 | **Session state loss mid-basket** (Streamlit restart, browser refresh). | Basket lives in session state only (deliberate — it's ephemeral selection, not data); loss is acceptable but the UI warns "basket clears on refresh" once per session. Persisting baskets is out of scope (design §16). | P2 |

---

## 11. UI State, URLs & Caching (arch §2.7, design §10.1)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 11.1 | **Invalid/garbage query params** (`?week=2026-W99`, `?week=<script>`, malformed theme ids). | Validate against known weeks/ids; on failure fall back to the default (latest canonical week) with a dismissible "unknown week in URL" notice. Params are never echoed raw into HTML/markdown (XSS hygiene even behind auth). | P0 |
| 11.2 | **URL references a canonical theme id that was retired by a manual merge.** | Theme detail resolves through lineage: retired id → redirect to its absorbing canonical id with a "merged into…" note; only a never-existed id gets the unknown-id state. Shared URLs must survive curation (design §10.1's pasteable-URL promise). | P1 |
| 11.3 | **Cache epoch based on DB file mtime misses WAL-mode writes** (commits land in `-wal`; the main file's mtime may not change until checkpoint) — dismissing a card could render stale on the next run. | Do not trust file mtime: epoch = `PRAGMA data_version` (changes on any other-connection commit) + latest canonical week; UI write callbacks additionally invalidate explicitly after commit. This corrects arch §2.7's "(db mtime, …)" formula — data_version is the reliable signal. | P0 |
| 11.4 | **Week selector offered for weeks with reviews but no canonical run** (backfilled history). | Selectable — volume/health pages are meaningful; theme zones show the §1.7 "no run" state. The selector marks such weeks visually (hollow dot) so the gap is expected before clicking. | P1 |
| 11.5 | **Two tabs, one dismisses a card, the other still shows it.** | Acceptable staleness for a single-team tool; the second tab's dismiss becomes a no-op UPDATE (status already `dismissed`) — idempotent, no error. | P2 |
| 11.6 | **First-ever page load: empty DB / no migrations / fixture accidentally pointed at prod** (`DASHBOARD_DB` misconfig). | Startup sanity: DB exists, ledger present, `reviews` non-empty → else a single full-page state explaining what's missing and the env var to check. A fixture DB is detectable (its known seed marker artifact) → banner "FIXTURE DATA" so nobody screenshots synthetic numbers into a real deck. | P0 |
| 11.7 | **Plotly rendering of a single-point trend / all-identical values** (flat axis autorange). | Chart helpers set explicit y-ranges per design §10.3 (volumes from 0; health fixed or consistent), so degenerate series render sanely. | P2 |

---

## 12. Concurrency, Database & Operations (arch §5; `test_write_paths`, ops)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 12.1 | **`mode=ro` open fails on a WAL database in a read-only filesystem/mount** (SQLite needs `-wal`/`-shm` access; a truly read-only volume breaks WAL reads). | Deployment doc + startup check: the DB directory must be writable by the reader for WAL files, *or* the connection falls back to `immutable=1` only when the file is guaranteed static (never for the live DB). Fail with a precise message, not a generic "unable to open". | P0 |
| 12.2 | **Pipeline writing while postrun writes** (manual pipeline re-run overlapping the scheduled postrun). | WAL + busy_timeout (set explicitly, e.g. 30 s) + idempotent week-keyed writes → worst case is a delayed no-op. `postrun` also takes a coarse advisory lock (a `schema_migrations`-adjacent lock row) so two concurrent postruns serialize rather than interleave lineage. | P1 |
| 12.3 | **DB file replaced wholesale** (restore from backup while the dashboard is running — new file, same path). | `data_version` epoch (§11.3) resets; stale connections error on next use → connection factory reopens on failure. One failed render then recovery, never a crash loop. | P1 |
| 12.4 | **Disk full during postrun.** | Transactions roll back (§3.4); postrun exits nonzero with the OS error; pipeline unaffected (one-way dependency). Ops page shows last-successful-postrun timestamp so silence is noticeable. | P1 |
| 12.5 | **Clock skew between pipeline host and dashboard host** (canonical-run `MAX(timestamp)` ordering, `llm_usage` attribution). | Single-writer-of-timestamps: all timestamps compared come from SQLite `CURRENT_TIMESTAMP` on whichever host wrote — cross-host skew only affects M-22's run attribution (approximate by design, labeled "≈"). No correctness dependency on wall clocks agreeing. | P2 |
| 12.6 | **postrun runs against a DB mid-pipeline-run** (scheduler misfire: postrun starts while stage 4 of 8 is executing). | Canonical-run resolution only sees completed runs — postrun processes the *previous* canonical week, correctly. When the run completes, the next postrun (or startup self-heal) picks it up. No partial-week processing is possible by construction. | P0 |
| 12.7 | **The "Run now" button pressed repeatedly** (impatient operator). | Button disabled while a run for the current week is `in_progress` (visible from `runs`); the pipeline's own idempotency is the backstop (pipeline plan Phase 11). | P1 |
| 12.8 | **Timing logs show p95 > 2 s only on one page** (e.g., VoC with a broad search). | The design-§13 materialization trigger applies to *metric* queries; page-specific slowness (FTS) is tuned separately (LIMIT, debounce) — don't materialize `metrics_weekly` to fix a search box. | P2 |

---

## 13. Security & Privacy (arch §6; `test_quote_export`, `test_contracts`, `test_write_paths`)

| # | Scenario | Required handling | Priority |
|---|---|---|---|
| 13.1 | **DQ-7 fires: PII regex matches stored review text** (scrub regression upstream). | **Deliberate exception to "banner + data still shown" (design §9):** review-text surfaces (VoC results, member tables, quote cards, Pulse quotes) render redacted placeholders ("text hidden — PII check failed, see ops") until DQ-7 clears; numeric metrics keep rendering. Fail-closed for text, fail-open for counts. Export is independently blocked (§10.7). | P0 |
| 13.2 | **A future MCP server update adds new tools / renames tools.** | `ALLOWED_MCP_TOOLS` is an exact-name allowlist — unknown tools are unreachable by construction; a rename breaks the export path loudly (error naming the missing tool) instead of falling back to anything broader (D-C3). | P1 |
| 13.3 | **Query params or exported Doc URLs leak into logs/analytics.** | URLs contain only weeks/ids (no text, no tokens) — safe-to-share is a checked property: a test asserts the query-param serializer's whole vocabulary. Doc URLs appear only in the UI, never in dashboard logs. | P1 |
| 13.4 | **Auth misconfiguration exposes the dashboard publicly** (Railway service deployed before Access is wired). | D4 deploy order: auth first, then DNS/URL sharing; smoke test asserts unauthenticated request → 401/redirect. Also a `DASHBOARD_REQUIRE_AUTH=1` app-level password fallback so the app itself refuses to serve unauthenticated if the proxy layer is missing (belt + suspenders for a PII-free but internal tool). | P0 |
| 13.5 | **`GuardedWriter` bypass via clever SQL** (multi-statement strings, `ATTACH`, CTE-wrapped writes, `PRAGMA` writes). | The allowlist parses/normalizes before matching: single statement only, no `ATTACH`/`PRAGMA`/`;`-chaining, table extracted from the parsed statement not a regex on raw text. `test_write_paths` includes these adversarial shapes. | P0 |
| 13.6 | **Fixture DB accidentally deployed as production** (or vice versa). | §11.6's fixture marker banner; deploy smoke test asserts the marker is absent in prod and present in CI. | P1 |

---

## Coverage Summary

| Section | P0 cases | Primary gate suite(s) | Phase where handled |
|---|---|---|---|
| 1. Canonical run & week identity | 1.1, 1.2, 1.7 | `test_canonical_run`, DQ-8 | D0 |
| 2. ISO-week grain | 2.1, 2.2, 2.6 | `test_metrics_golden` (boundary goldens), DQ-5 | D0 |
| 3. Migrations & backfills | 3.1, 3.2, 3.4, 3.8 | `test_contracts`, D0.2 protocol | D0 |
| 4. Weekly slices & theme metrics | 4.1, 4.3, 4.4, 4.6, 4.10 | `test_canonical_run`, `test_metrics_golden`, DQ-1/2 | D0 |
| 5. Lineage | 5.1, 5.2 | `test_lineage` (incl. injectivity fixture) | D0 |
| 6. Guards & metric values | 6.1–6.3, 6.5, 6.6 | `test_guards` boundary pairs | D0 |
| 7. Rules & recommendations | 7.1, 7.4–7.7, 7.11 | `test_rules_fire`/`_silent`, `test_rule_lifecycle` | D1/D3 |
| 8. Actions tracker | — (P1 highest) | `test_write_paths`, `test_rule_lifecycle` | D3 |
| 9. Version metrics | 9.1, 9.3 | `test_guards`, R-REG paired fixtures | D3 |
| 10. VoC & export | 10.1, 10.3, 10.4, 10.5, 10.7 | `test_quote_export` | D2 |
| 11. UI state & caching | 11.1, 11.3, 11.6 | epoch unit test + smoke; visual pass | D1/D4 |
| 12. Concurrency & ops | 12.1, 12.6 | startup checks; deploy smoke | D0/D4 |
| 13. Security & privacy | 13.1, 13.4, 13.5 | `test_quote_export`, `test_write_paths`, deploy smoke | D2/D4 |

**Three corrections this document surfaced in the companion docs** (now applied there —
listed for traceability):

1. **§10.3 / §11.3:** the FTS incremental refresh keyed on `created_at` and the cache
   epoch keyed on file mtime (arch §2.2, §2.7) are both unreliable under upserts/WAL —
   use a full FTS rebuild per postrun and `PRAGMA data_version` for the epoch.
2. **§7.11:** `recommendations`' UNIQUE with a NULL `canonical_theme_id` does not
   deduplicate in SQLite — non-theme rules need a sentinel value (or partial index).
3. **§13.1:** DQ-7 (PII) is the one contract that fails **closed** for review-text
   display, refining design §9's "data still shown" rule.

Every P0 row above must have a named test or startup/deploy check before its phase is
called done (plan §4 definition of done); P1 rows need at least an issue/backlog entry
with the chosen stance; P2 rows are accepted limitations once documented.
