# App Review Analyst Agent — Evaluation Framework

> The evaluation layer that proves the pipeline honours its promises before and after every
> release. Where [`edgecases.md`](./edgecases.md) catalogs *what can go wrong and how it must
> be handled*, this doc defines *how we measure that it is handled* — the eval methodology,
> concrete suites, fixtures, and pass/fail thresholds.
>
> Status: **Design / pre-implementation.** No code exists yet; this is the test plan the
> build is graded against.
> Companion docs: [`problemstatement.md`](./problemstatement.md),
> [`architecture.md`](./architecture.md), [`implementationplan.md`](./implementationplan.md),
> [`edgecases.md`](./edgecases.md).

---

## 1. Eval Philosophy

The architecture's central stance is **"the cap is guaranteed by code, not by prompt
compliance"** (§2.5, §2.6, §7). The evaluation framework inherits that stance directly:

- **Deterministic gates are primary.** Every hard product promise (≤5 themes, top-3, ≤250
  words, verbatim quotes, no PII, draft-only, MCP-only) is enforced by code and therefore
  provable by an exact, repeatable, cheap assertion. These are the load-bearing evals. They
  run on every commit, they are pure functions of fixtures, and a red one blocks merge.
- **LLM-output judgment is secondary and supplementary.** Groq generates note prose, action
  ideas, theme labels, and the Gmail subject/intro. Quality of that text (fluency,
  non-genericness, tone) *cannot* be exact-matched. We evaluate it with rubrics,
  keyword/tag grounding checks, and — sparingly — an LLM-as-judge. Crucially, **no hard
  guarantee depends on an LLM judgment passing.** If the LLM writes a mediocre-but-valid
  note, the deterministic gates still hold; the quality eval only flags a regression for
  human attention. This mirrors the design's treatment of the LLM as non-load-bearing for
  correctness.
- **Traceability is a first-class property.** Just as architecture §7 traces every
  constraint to an enforcing component, every eval here traces to a constraint (C1–C13), a
  plan phase (0–13), and/or an edge-case number (#1–137). A promise with no eval is a gap;
  an eval with no promise is noise.
- **Fail-closed behaviour is itself under test.** The privacy quarantine, the budget-guard
  deferral, and the MCP graceful-degradation paths are not error handling we hope never
  runs — they are evaluated with fixtures that *force* the failure and assert the safe
  outcome.
- **Proportional tooling.** Evals are `pytest` tests over recorded fixtures with a fake MCP
  client and a mocked Groq HTTP layer — exactly the testing stack the architecture (§6) and
  plan (Phase 12) already specify. No new CI framework, no live-service calls in the commit
  gate, no network in the deterministic tier.

### 1.1 Eval categories

| Category | What it judges | Determinism | Cadence |
|---|---|---|---|
| **A. Deterministic / code-gated** | Hard caps and invariants (C1–C13) | Exact, repeatable | Every commit |
| **B. LLM-output quality** | Groq-generated prose/actions/labels/subject | Rubric + grounding; nondeterministic | Pre-release + spot-check |
| **C. Data / pipeline quality** | Ingestion completeness, admission boundaries, PII audit, dedup, clustering | Exact over fixtures | Every commit |
| **D. Integration** | MCP idempotency, resumability, Groq budget-guard behaviour | Exact over fakes/mocks | Every commit (mocked) |
| **E. End-to-end / release-gate** | Whole-pipeline golden run + P0 regression checklist + load | Exact artifact assertions; load timed | Pre-release |

Categories A, C, and D are the deterministic commit gate. Category B is advisory. Category
E is the launch scorecard (§8).

---

## 2. Constraint-to-Eval Traceability (C1–C13)

One row per constraint, mirroring architecture §7: constraint → the eval(s) that prove it →
the exact pass criterion. Every eval named here is deterministic (Category A) unless marked
otherwise.

| # | Constraint | Eval(s) that prove it | Pass criterion |
|---|---|---|---|
| **C1** | Public exports only; no scraping / no ToS violation | `test_c1_no_scraping_adapter`: enumerate the concrete `ReviewSource` implementations; assert the set ⊆ {app_store RSS, play_store file, file_import}. Static check that no adapter opens a login-gated/session endpoint. | No adapter outside the allowed set exists; no login/scraping code path present (#20, #61-style surface check). |
| **C2** | ≤5 themes | `test_c2_theme_cap`: feed a fixture engineered to yield >5 raw clusters; assert `len(themes) <= 5` after code post-processing. | `len(themes) <= 5` for every fixture, including the >5-cluster one (#57). |
| **C3** | Pulse highlights top-3 themes | `test_c3_top3_selection`: assert the note contains exactly `min(3, n_themes)` themes and that they are the deterministic top-ranked set. | Exactly 3 themes when ≥3 exist; `n_themes` when <3, never padded (#68). |
| **C4** | 3 real quotes, no invented wording | `test_c4_quote_substring`: every quote in the note is an exact substring of a scrubbed source `text`; inject an LLM "quote" absent from sources and assert it is rejected. | 100% of emitted quotes substring-match a source review; fabricated quote never appears (#70, #46). |
| **C5** | 3 action ideas grounded in themes | `test_c5_actions_grounded`: exactly 3 actions; each carries a top-3 theme tag/reference. (Groundedness *quality* is Category B; count+tag is Category A.) | 3 actions, each tagged to a selected theme (#75); shortfall handled per #69 rule. |
| **C6** | Note ≤250 words | `test_c6_word_count`: post-generation word-count gate on a fixture that would exceed 250; assert final ≤250 after tighten/trim. | Final note word count ≤250 for all fixtures, including the over-length one (#72, #73). |
| **C7** | No PII in any artifact | `test_c7_pii_scrub` (regex categories), `test_c7_fields_dropped` (PII source fields never persisted), `test_c7_quarantine` (scrub error → quarantine, not pass-through), `test_c7_artifact_scan` (final Doc/draft/`.md`/scrub-report contain no PII patterns). Category C for audit counts. | Zero PII patterns in any artifact; excluded fields absent from DB; malformed record quarantined not leaked (#41-#49, #122, #124). |
| **C8** | MCP-only for Docs & Gmail | `test_c8_no_google_rest`: assert app imports/holds no Google OAuth client or REST call; Docs/Gmail reached only through the MCP adapter surface. | No `googleapiclient`/OAuth/`requests`-to-google path in the app; only MCP tool calls (#99, #125). |
| **C9** | 8–12 week window | `test_c9_window`: fixture spanning >12 weeks returns exactly the in-window subset; out-of-range config (<8 / >12) is clamped/rejected. | Window = `[run_date - N weeks, run_date]`, N in [8,12]; bad config errors clearly (#51-#53). |
| **C10** | Email is a draft to self/alias, never sent | `test_c10_no_send_tool`: assert the Gmail adapter surface exposes no "send" tool at all (not merely untriggered); recipient defaults to configured self/alias. | No send capability present in the adapter; only "create draft" invoked (#100, #130). |
| **C11** | Reviews <8 words dropped | `test_c11_min_words`: boundary fixtures — 7 words rejects, 8 words admits; rejected review never reaches clustering/summarization. | `word_count < 8` ⇒ rejected + `filter_audit` row; ≥8 admitted (#28, #29, #30). |
| **C12** | Reviews containing emoji dropped | `test_c12_emoji`: single-emoji review rejects; near-miss glyphs (™, ©, dingbats) do not over-reject. | `emoji.emoji_count(text) > 0` ⇒ rejected; non-emoji symbols admitted (#31, #32). |
| **C13** | Hindi (Devanagari) reviews dropped | `test_c13_devanagari`: pure-Devanagari rejects; majority-Devanagari mixed rejects; one Devanagari char in an English review does *not* reject. | Devanagari-block detection with the documented majority threshold; other scripts admitted (#34, #35, #37). |

**Traceability rule:** all 13 rows must be green for a release (see §8 scorecard). Each row
corresponds to a `tests/test_constraints.py` case, one per constraint (plan Phase 12).

---

## 3. Per-Phase Eval Suite (Phase 0–13)

For each build phase, the concrete evals that gate that phase's existing exit criteria (see
[`implementationplan.md`](./implementationplan.md)). These are the source rows summarised
back into the plan's per-phase "Evals" subsections. Anchors below (`#phase-N`) are the
link targets the plan references.

<a id="phase-0"></a>
### 3.0 Phase 0 — Bootstrap & Environment

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_dry_run_smoke` | `run --dry-run` on stub | Exit code, log line | Exit 0, logs "pipeline stub complete", no side effects | Exit criteria; #116 |
| `test_config_validation` | Config with missing App Store ID / bad storefronts / missing Groq key / recipient unset | Fail-fast behaviour | Clear typed error at load, not a silent empty run | #7, #89, #104 |
| `test_config_ranges` | Window <8 / >12; filter thresholds | Clamp/reject | Out-of-range rejected with message | C9, #53 |
| `test_lint_clean` | Repo source | `ruff`/`black` | Clean on empty suite | Exit criteria |

<a id="phase-1"></a>
### 3.1 Phase 1 — Data Model & Storage

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_upsert_idempotent` | Two writes with same `review_id` | Row count | Update not insert; count stays 1 | #117; C7 idempotency base |
| `test_schema_from_clean` | Fresh DB | Migration apply | All tables (`reviews`,`runs`,`themes`,`artifacts`,`llm_usage`,`filter_audit`) exist | Exit criteria |
| `test_usage_roundtrip` | `log_usage` then `get_usage_since` | Minute/day buckets | Values queryable and correct | Phase 7 dependency |
| `test_filter_audit_no_text` | Rejected review row | Stored columns | Only `id/hash` + `reason`; no excluded text | #122, C7 |

<a id="phase-2"></a>
### 3.2 Phase 2 — Ingestion Adapters

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_appstore_parse` | Recorded RSS JSON pages | Parsed `RawReview` list | Correct fields, storefront tag | Exit criteria |
| `test_appstore_pagination_cap` | Feed exhausts before window boundary | Loop termination | Stops on exhaustion; records "feed exhausted before window" | #2 |
| `test_appstore_empty` | Zero-review storefront | Return value | Empty list, no raise | #1 |
| `test_appstore_malformed` | HTML error / truncated body | Error handling | Page treated as fetch error, bounded retry, gap logged, no crash | #3 |
| `test_storefront_isolation` | One bad storefront among good | Partial failure | Others succeed; failing one logged | #5 |
| `test_play_missing_export` | No file, no config | Degradation | App-Store-only, gap logged, no crash, no scraping | #11 |
| `test_play_malformed_csv` | Wrong delimiter / bad header / partial file | Parse resilience | Skip bad rows, continue; required-col absence errors clearly | #12, #13 |
| `test_large_export_stream` | Full-history dump | Memory behaviour | Streamed, not load-all | #17 |

<a id="phase-3"></a>
### 3.3 Phase 3 — Normalization, Dedup & Admission Filters (C11–C13)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_review_id_fallback` | Source with no ID | Hash determinism | `sha256(source+text+date)` stable across runs | #21 |
| `test_pii_fields_dropped` | Export with username/email/device columns | Persisted fields | Excluded fields never stored, even transiently | #16, C7 |
| `test_min_word_boundary` | 7-word / 8-word / 9-word | Admit/reject | 7 rejects, 8 admits | C11, #28 |
| `test_tokenization` | "Good.Bad.Slow", multi-space, tabs | Word count | Punctuation-stripped whitespace tokenization; no inflation | #29, #30 |
| `test_emoji_drop` | Single emoji in long text | Reject | Dropped via `emoji_count>0` | C12, #31 |
| `test_emoji_nearmiss` | ™ © dingbats regional-indicator | Admit | Not over-rejected | #32 |
| `test_devanagari_drop` | Pure-Devanagari | Reject | Dropped | C13, #34 |
| `test_mixed_script_threshold` | Majority-Devanagari vs. one-Devanagari-in-English | Reject/admit | Majority-Hindi rejects; token-English admits | #35 |
| `test_other_scripts_admitted` | Arabic / Tamil / CJK | Admit | Not dropped | #37 |
| `test_rejected_not_persisted` | Any filtered review | Storage | `filter_audit` row only, no text | #38, #122 |
| `test_filter_audit_counts` | Mixed batch | Audit totals | Admitted/rejected split matches expected; single primary reason | Exit criteria, #39 |

<a id="phase-4"></a>
### 3.4 Phase 4 — PII Scrubbing Gate (C7)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_scrub_categories` | Email/phone/URL/@handle/account#/digit-run/name | Redaction | Each category redacted | C7, #43, #44, #45 |
| `test_scrub_title_and_body` | PII in title only | Both fields scrubbed | Title scrubbed too | #42 |
| `test_scrub_fail_closed` | Pathological input / regex ReDoS trigger | Quarantine | Record quarantined (`pii_quarantine`), no crash, no pass-through | #41, #129 |
| `test_scrub_before_downstream` | DAG ordering | Column reads | Clustering/window read only scrubbed columns | #46, #47 |
| `test_excluded_field_recheck` | Adapter that re-maps a PII field | Double-check | Scrub stage catches it | #48 |
| `test_audit_nonzero` | PII-bearing fixture | Audit counts | Non-zero, category-correct (zero ⇒ fail) | #49 |
| `test_ner_not_groq` | NER supplement wiring | Call routing | No Groq call from scrub stage | #50 |

<a id="phase-5"></a>
### 3.5 Phase 5 — Windowing (C9)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_window_subset` | Reviews spanning >12 weeks | Selected set | Exactly the in-window rows | C9, exit criteria |
| `test_low_signal_flag` | Below-threshold volume | Metadata flag | `low_signal` set, run continues | #51 |
| `test_zero_in_window` | All aged out / all filtered | Empty handling | Deliberate no-data path, no empty publish, no empty Groq corpus | #52 |
| `test_future_date` | `review_date > run_date` | Recency weighting | Garbage future date doesn't dominate | #54 |

<a id="phase-6"></a>
### 3.6 Phase 6 — Theme Clustering (≤5, code-capped, C2)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_cap_merge_to_5` | Fixture yielding >5 raw clusters | Theme count | ≤5 after code merge | C2, #57 |
| `test_n_less_than_k` | 3 reviews, k=5 | Crash safety | Degrades to ≤N; no empty themes | #58 |
| `test_cluster_determinism` | Fixed seed, two runs | Stability | Identical themes across runs | #64 |
| `test_embedding_not_groq` | Embedding call routing | Endpoint | Never hits Groq budget | #61, C2 budget isolation |
| `test_embedding_unavailable` | Endpoint error | Fallback | Taxonomy-only or checkpointed retry, no garbage themes | #60 |
| `test_reconcile_fires_below_threshold` | Novel vs. matching cluster, mocked Groq | Call trigger | Groq called only below similarity threshold; 0 calls in common case | #62 |
| `test_reconcile_failure_fallback` | Mocked Groq failure/deferral | Label fallback | Generic/derived label; run proceeds | #63 |
| `test_membership_valid` | Theme members | Referenced IDs | Only admitted/scrubbed/in-window IDs; no empty-member selectable theme | #67 |

<a id="phase-7"></a>
### 3.7 Phase 7 — Groq Client & Budget Manager (Category D)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_tpm_block_before_send` | Estimated call >900 TPM headroom | Guard decision | Blocked/queued before send, not after 429 | #81 |
| `test_pace_60s` | 5 back-to-back ~300-token calls | Spacing | Calls spaced/queued across minute windows, not all in one minute | #82 |
| `test_429_retry_after` | Simulated `Retry-After: 12` | Wait duration | ~12s wait then retry | #83 |
| `test_estimate_selfcorrect` | Under-counting estimate | Recorded usage | Actual API tokens logged to `llm_usage` | #84 |
| `test_budget_survives_restart` | Re-instantiate client mid-test | Persisted counters | Budget state unchanged across restart | #85 |
| `test_day_boundary_reset` | Wait spanning midnight | Bucket reset | Day bucket resets at correct calendar boundary | #86 |
| `test_tpd_exhausted_defers` | TPD/RPD exhausted | Outcome | Typed `GroqBudgetExceeded`; stage deferred, not crash | #87, #91 |
| `test_malformed_json_retry` | Bad JSON then good | Retry behaviour | One "fix your JSON" retry, then clean stage failure | #74 |
| `test_missing_key_failfast` | Invalid/missing key | Config load | Clear error, not mid-run 401 | #89 |
| `test_concurrent_usage_guard` | Overlapping runs on `llm_usage` | Counter integrity | SQLite locking / single-run enforcement; no under-count | #92 |

<a id="phase-8"></a>
### 3.8 Phase 8 — Summarization / Weekly Note (C3–C6)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_top3_deterministic` | ≤5 themes | Selected themes | Exactly 3 by composite rank (pre-LLM) | C3, #68 |
| `test_quotes_substring` | Theme members | Quote validity | 3 quotes, each exact substring of scrubbed source | C4, #70 |
| `test_quote_reject_fabricated` | Mocked LLM returns non-source quote | Rejection | Fabricated quote excluded from note | C4, #70 |
| `test_quote_shortfall` | <3 valid quotes available | Count | Emits as many as exist; never fabricates | #69 |
| `test_quote_trim_revalidate` | Over-long quote | Trim | Trimmed substring re-validated exact | #71 |
| `test_wordcount_gate` | Fixture that exceeds 250 | Final length | ≤250 after tighten/trim | C6, #72 |
| `test_wordcount_trim_fallback` | Rewrite also >250 / deferred | Fallback | Deterministic trim guarantees ≤250 | #73 |
| `test_actions_count_and_tag` | Generated actions | Count + tag | Exactly 3, each theme-tagged | C5, #75 |
| `test_snippets_scrubbed_truncated` | Groq prompt payload | Sent content | Only labels + short scrubbed truncated snippets; no full/unscrubbed text | #77, C7 |
| `test_low_signal_propagates` | `low_signal` set upstream | Note metadata | Caveat surfaced; note still generated | #78 |

<a id="phase-9"></a>
### 3.9 Phase 9 — Google Docs Publishing via MCP (C8)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_doc_create_then_update` | Two runs, same ISO week, fake MCP | Create vs update | 1st creates + stores `doc_id`; 2nd updates same doc | #93, C8 |
| `test_doc_deleted_recreate` | Stored `doc_id` gone | Recovery | Detect + recreate, update stored id; no infinite fail loop | #94 |
| `test_docs_unavailable_nonfatal` | MCP failure | Degradation | Local `.md` intact; failed-publish checkpoint; no crash | #95 |
| `test_no_google_rest` | App surface | REST/OAuth presence | None present; MCP-only | #99, C8 |

<a id="phase-10"></a>
### 3.10 Phase 10 — Gmail Draft via MCP (C10)

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_draft_create_then_update` | Two runs, same week, fake MCP | Create vs update | 1st creates + stores `draft_id`; 2nd updates | #101, C10 |
| `test_no_send_tool_present` | Gmail adapter surface | Capability set | No "send" tool exists at all | C10, #100 |
| `test_groq_fail_fallback_subject` | Mocked Groq failure | Draft outcome | Draft still produced via `App Review Pulse — <week>` fallback | #102 |
| `test_missing_doc_url_defers` | Publish failed this run | Dependency | Defer/skip draft rather than email a dead link | #105 |
| `test_recipient_default` | Recipient unset | Default | Self/alias default; validated; never broadcast | #104, #130 |

<a id="phase-11"></a>
### 3.11 Phase 11 — Orchestration, Scheduling & Idempotency

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_resume_after_cluster` | Kill after cluster, re-run | Resumption | Resumes at summarize; no re-ingest/re-cluster | #107 |
| `test_resume_gmail_only` | Gmail-step failure then re-run | Selective resume | Completes only missing draft step | #108 |
| `test_same_week_no_duplicate` | Scheduled + manual same week | Idempotency | Doc/draft updated not duplicated; single active run enforced | #109, #114 |
| `test_iso_week_boundary` | Week 53 / Dec–Jan boundary | Week key | Correct ISO week; no collision/skip | #111 |
| `test_partial_source_annotation` | No Play export | Note annotation | Continues; annotates note + log | #113 |
| `test_dry_run_no_side_effects` | `--dry-run` full pipeline | Side effects | No MCP writes, no Groq spend | #116 |
| `test_tpd_defer_checkpoint` | Budget exhausted mid-run | Deferral | Summarize checkpointed deferred; next run resumes | #87, #135 |
| `test_github_actions_workflow_valid` | `.github/workflows/weekly-run.yml` | YAML validity + cron | Valid YAML; cron `0 6 * * 1`; `GROQ_API_KEY` secret referenced; `workflow_dispatch` present | #138 |
| `test_real_mcp_client_protocol` | `McpHttpDocsClient` / `McpHttpGmailClient` | Protocol conformance | Satisfies `DocsClient` and `GmailClient` protocols; graceful fallback on connection error (logs warning, doesn't crash) | #139 |

<a id="phase-12"></a>
### 3.12 Phase 12 — Testing, QA & Fixtures

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_constraints_C1_C13` | One case per constraint | Green suite | All 13 pass (§2 table) | #137 |
| `test_e2e_golden` | Fixture reviews → fakes | Final artifact | Note content, Doc calls, draft calls all assert | E2E (§7) |
| `test_load_few_thousand` | Few-thousand-review corpus | LLM-stage wall time | Full summarize+draft well under 10 min at ≤3 calls ~60s apart | #135, #91 |
| `test_both_sources_empty` | App fail + no Play | No hollow note | Graceful abort or explicit "no data" note; no crash | #19 |

<a id="phase-13"></a>
### 3.13 Phase 13 — Observability, Docs & Runbook

| Eval | Input / fixture | Measured | Pass threshold | Traces |
|---|---|---|---|---|
| `test_run_summary_counts` | Completed run | Summary artifact | Filter-stage counts, PII redactions, theme sizes, Groq usage, publish/draft outcome all present | #131 |
| `test_correlation_id` | Run logs | `run_id` threading | Correlation id in every log line + artifact | #136 |
| `test_fresh_clone_run` (manual) | Clean clone + docs | Setup completeness | Documented steps produce a successful run against fakes | #132, #133 |
| Limitations documented (manual) | README/runbook | Coverage | Hinglish gap + RSS rolling-cap stated explicitly | #134, #56, #36 |

---

## 4. Groq / LLM Eval Suite

Groq-specific evals split into **budget-guard behaviour** (deterministic, Category D — a
mocked HTTP layer makes this exact) and **generation quality** (Category B — rubric and
grounding, advisory only).

### 4.1 Budget-guard behaviour (deterministic, mocked Groq)

Consolidated from §3.7; these are load-bearing and run on every commit against a scripted
mock (no live Groq). Key assertions:

- **Pre-send blocking** against a ~900 TPM headroom line (#81).
- **≥60s pacing** across a rolling minute; queue sleeps computed remaining seconds, not
  busy-wait (#82).
- **429 backoff** honouring `Retry-After`, else exponential + jitter, bounded, typed error
  on exhaustion (#83).
- **Actual-usage recording** into `llm_usage` so the estimator self-corrects (#84).
- **Restart durability** of budget counters (#85) and **day-boundary reset** (#86).
- **Malformed-JSON** single retry then clean stage failure (#74).

### 4.2 Generation-quality checks (Category B — supplementary)

These evaluate the *content* Groq produces. They are graded on fixtures with a **rubric of
mechanical sub-checks first**, and only where mechanical checks can't reach do we consider
an LLM-as-judge — as a flag, never a gate.

| Eval | Method | Measured | Threshold | Notes |
|---|---|---|---|---|
| `eval_note_length_tone` | Deterministic | Word count ≤250; sentence count within range; no first-person marketing filler keywords | Hard ≤250 (also C6); tone heuristics advisory | Length is Category A; tone is advisory |
| `eval_action_groundedness` | Keyword/tag grounding | Each action references its theme's label or an evidence token from that theme's snippets | ≥1 grounding hit per action; 0 hits flags "generic filler" | #76; mechanical, not LLM-judged |
| `eval_action_non_generic` | Denylist + optional LLM judge | Action not in a curated generic-filler denylist ("improve UX", "gather feedback"); optional LLM judge scores specificity 1–5 | Denylist = hard flag; LLM score <3 = advisory flag | LLM judge supplementary only |
| `eval_theme_label_sanity` | Rule + reconciliation check | Reconciled label is short, non-empty, not a raw cluster id; matches seed taxonomy where similarity was high | Label present + shape-valid | #62, #66 |
| `eval_gmail_subject_quality` | Deterministic + rubric | Subject non-empty, references the week/pulse, ≤ reasonable length; intro 2–3 sentences | Shape checks hard; phrasing advisory | Fallback subject always valid (#102) |
| `eval_json_schema_validity` | Deterministic | Response parses to `{note_prose, actions[3]}` (Phase 8) / `{subject, intro}` (Phase 10) | Exact schema match or triggers retry path | #74 |

**Where LLM-as-judge is and isn't appropriate:**

- **Appropriate (advisory):** scoring action *specificity* or note *readability* on a 1–5
  scale to catch quality regressions a human would notice but a keyword check misses. Run
  pre-release, not per-commit; a low score opens a review ticket, it does not fail the
  build.
- **Not appropriate (never load-bearing):** judging whether a quote is real (that is an
  exact substring check — C4), whether the note is ≤250 words (that is a code count — C6),
  whether a theme cap holds (code — C2), or any C1–C13 guarantee. An LLM judge adds cost
  (competes for the same tiny TPM budget if it were Groq) and nondeterminism; it must never
  sit on the critical path of a hard promise. Prefer an offline/cheap judge model if used
  at all, run in the pre-release tier only.

---

## 5. Data / Pipeline-Quality Eval Suite (Category C)

Deterministic evals over fixtures that assert *correct data handling* rather than a single
constraint. Overlaps with §3 phases but grouped here by concern for the pipeline-quality
scorecard line.

| Concern | Eval | Pass criterion | Traces |
|---|---|---|---|
| Ingestion completeness / gaps | `test_fetch_stats_recorded` | Per-source counts, pages walked, gaps logged; feed-exhausted-before-window recorded | #1, #2, #11 |
| Admission boundary correctness | §3.3 boundary suite | 7/8-word, single-emoji, majority-Devanagari all decided correctly | C11–C13, #28–#37 |
| PII-scrub audit correctness | `test_audit_categories_match` | Redaction counts by category match fixture-known PII; zero-on-PII ⇒ fail | C7, #49 |
| Dedup / idempotency | `test_reingest_no_dup` | Overlapping-window re-ingest updates rows, theme/quote counts unchanged | #14, #117 |
| Edited-review re-scrub | `test_edited_review_rescrub` | Same source id, changed text ⇒ updated + re-scrubbed | #23 |
| Missing-date handling | `test_missing_date` | Quarantine/default deliberately; not silently "now" | #24 |
| Clustering cap/stability | §3.6 suite | ≤5 always; deterministic under fixed seed | C2, #57, #64 |
| Membership grounding | `test_membership_valid` | Members ⊆ admitted+scrubbed+in-window | #67 |

---

## 6. Integration Eval Suite (Category D)

Deterministic over the fake MCP client and mocked Groq — no live services in this tier.

| Concern | Eval | Pass criterion | Traces |
|---|---|---|---|
| Docs idempotency (create vs update) | `test_doc_create_then_update` | Keyed by ISO week; update not duplicate | #93 |
| Gmail idempotency | `test_draft_create_then_update` | Keyed by ISO week; update not duplicate | #101 |
| No-send invariant | `test_no_send_tool_present` | Send capability absent from adapter | C10, #100 |
| MCP degradation | `test_docs_unavailable_nonfatal`, `test_gmail_unavailable_nonfatal` | Local `.md` intact; failed checkpoint; retried next run | #95, #103 |
| Resumability / checkpointing | `test_resume_after_cluster`, `test_resume_gmail_only` | Resume from last good checkpoint; only missing steps rerun | #107, #108 |
| Budget guard under load | `test_pace_60s`, `test_load_few_thousand` | Pacing holds; LLM stage <10 min | #82, #135 |
| 429 backoff + day reset | `test_429_retry_after`, `test_day_boundary_reset` | Honour Retry-After; reset at calendar boundary | #83, #86 |
| Concurrency / SQLite locking | `test_concurrent_usage_guard`, `test_sqlite_busy` | Serialized writes; single active run/week; no under-count | #92, #109, #118 |
| Checkpoint/side-effect ordering | `test_checkpoint_replay_safe` | Replay is idempotent (double publish/draft absorbed) | #112 |

---

## 7. End-to-End / Golden-Fixture Eval

A single whole-pipeline run over a curated golden fixture, asserting **every constraint
simultaneously** on the *final* artifacts — the strongest single signal that the product
promise holds end to end.

**Fixture (`tests/fixtures/golden/`):** a recorded corpus that deliberately includes:
short reviews (<8 words), emoji reviews, Devanagari reviews, PII-bearing reviews
(email/phone/@handle/name/device column), duplicate reviews across pages, a review with a
missing date, a majority-Devanagari mixed review, other-script (Tamil/CJK) reviews, and
enough substantive English reviews across ≥5 candidate topics to force a >5-cluster merge
and produce ≥3 themes with quotable members. Play export absent (App-Store-only path).

**`test_e2e_golden` asserts on the final Doc body + Gmail draft + local `.md`:**

| Assertion | Ties to |
|---|---|
| ≤5 themes clustered; note shows exactly 3 | C2, C3 |
| Exactly 3 quotes, each an exact substring of a scrubbed source review | C4 |
| Exactly 3 actions, each theme-tagged | C5 |
| Note ≤250 words | C6 |
| No PII pattern anywhere in Doc / draft / `.md` / scrub report | C7 |
| Doc reached only via MCP; second run updates same doc | C8, #93 |
| Window = configured 8–12 weeks; short/emoji/Devanagari reviews absent from themes | C9, C11–C13 |
| Gmail is a draft; no send tool invoked; recipient = self/alias | C10 |
| Play-absent gap annotated in note + run log | #11, #113 |
| Run summary reports filter/PII/theme/Groq counts | #131 |

**Regression checklist (P0 walk):** a parametrised test that walks **every P0 edge case in
edgecases.md** and asserts each has a passing eval. The P0 set (from edgecases.md, its
Coverage Summary): #1, #2, #3, #7, #11, #12, #16, #19, #20, #21, #28, #31, #34, #35, #38,
#41, #42, #46, #47, #48, #51, #52, #57, #58, #60, #61, #62, #68, #69, #70, #72, #73, #74,
#77, #81, #82, #83, #84, #85, #93, #95, #97, #99, #100, #101, #102, #107, #108, #109, #117,
#122, #124, #125, #126, #137. Each maps to a named eval in §2–§6; the checklist fails if any
P0 lacks a green eval. (#97 — MCP host OAuth — is asserted at the "surfaces failure as
needing host auth" level, since live authorization can't run in the commit tier.)

---

## 8. Whole-Project Release-Gate Scorecard

"Launch ready" is a **composite gate**, not a vibe. All four rows must be green.

| # | Gate | Definition | Pass criterion | Tier |
|---|---|---|---|---|
| 1 | **Constraint coverage** | Every C1–C13 traceability eval (§2) green | 13/13 pass | Commit |
| 2 | **P0 edge-case coverage** | Every P0 case in edgecases.md has a passing eval (§7 checklist) | 55/55 P0 cases mapped + green | Commit + pre-release |
| 3 | **E2E golden run** | `test_e2e_golden` (§7) asserts all constraints on final artifacts | All §7 assertions pass | Pre-release |
| 4 | **Load test** | `test_load_few_thousand` at few-thousand-review scale | Full LLM stage completes well under 10 min; run completes within target budget | Pre-release |

**Supplementary (advisory, non-blocking):** Category B generation-quality evals (§4.2) and
the manual rendered-artifact spot-check (§9). A regression here opens a ticket; it does not
block release, consistent with the LLM-non-load-bearing stance (§1).

**Release decision rule:** rows 1–2 must be green on the commit that ships; rows 3–4 must be
green on the release candidate build. Any red in rows 1–4 is a launch blocker (this is the
enforcement point behind edge case #137).

---

## 9. Eval Cadence & Tooling

Proportional to the plan's existing stack (`pytest`, `ruff`/`black`, recorded fixtures,
fake MCP client, mocked Groq HTTP layer — architecture §6, plan Phase 12). No new CI
framework is introduced.

| Tier | What runs | Trigger | Cost / determinism |
|---|---|---|---|
| **Commit gate** | Categories A, C, D: constraint tests (C1–C13), all deterministic unit/integration tests over fixtures + fakes + mocked Groq, `ruff`/`black` | Every commit / PR | Fast, exact, no network |
| **Pre-release** | `test_e2e_golden`, P0 regression walk (§7), `test_load_few_thousand`, Category B quality evals (§4.2), optional LLM-judge pass | Release candidate | Slower; mocked services + optional offline judge |
| **Manual / human** | Rendered Doc + Gmail draft readability spot-check (does the prose read well, does the Doc render cleanly), fresh-clone runbook walkthrough | Pre-release, human reviewer | Judgment-based; advisory |

**Rules:**

- **No live Groq or live Google in the commit gate.** Budget-guard evals use the scripted
  mock; MCP evals use the fake client. This keeps the gate fast, deterministic, and free of
  the very rate limits the system exists to respect.
- **The commit gate is the load-bearing tier.** If it is green, every hard promise (C1–C13)
  holds. The pre-release and manual tiers add confidence about *quality*, not *correctness*.
- **A red constraint or P0 eval blocks merge/release** (edge case #137). Advisory quality
  evals never block; they file findings for human review.
- **Fixtures are the contract.** New edge cases discovered in production become new fixture
  rows + evals here first, then the fix — so regressions can't silently reappear.
