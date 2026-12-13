# App Review Analyst Agent — Architecture

> Foundational architecture for turning public App Store and Play Store reviews into a
> weekly one-page "pulse", published to Google Docs and drafted into Gmail via MCP.
>
> Status: **Design / pre-implementation.** No code exists yet.
> Companion doc: [`problemstatement.md`](./problemstatement.md).

---

## 1. System Overview

The system is a **small, single-team weekly batch pipeline**. It runs once per week
(scheduled or manually triggered), pulls the last 8–12 weeks of public reviews for a
single product, clusters them into at most 5 themes, distills a ≤250-word note, publishes
that note to Google Docs, and creates a Gmail draft pointing at it.

It is deliberately **not** a distributed system: no message brokers, no microservices, no
orchestration cluster. State is a handful of local files / a single SQLite database. The
only "external services" are the two MCP servers (Docs, Gmail) and an LLM endpoint.

### High-level pipeline

```mermaid
flowchart LR
    subgraph Ingest["1. Ingestion (public exports only)"]
        A1[App Store<br/>RSS review feed]
        A2[Play Store<br/>public export / CSV]
    end

    A1 --> N
    A2 --> N

    N[2. Normalize + Dedup<br/>canonical ReviewRecord] --> P[3. PII Scrub<br/>anonymize text/quotes]
    P --> W[4. Windowing<br/>rolling 8-12 weeks]
    W --> C[5. Theme Clustering<br/>≤ 5 themes]
    C --> S[6. Summarize<br/>≤250-word note, top-3 themes,<br/>3 quotes, 3 actions]
    S --> D[7. Publish to Google Docs<br/>via MCP tool call]
    D --> G[8. Create Gmail draft<br/>via MCP tool call]

    subgraph Store["Local state (SQLite + files)"]
        DB[(reviews / runs / artifacts)]
    end

    N -.-> DB
    P -.-> DB
    C -.-> DB
    S -.-> DB
    D -.-> DB
```

### Design principles

- **MCP-first for Google surfaces.** Docs and Gmail are reached only through MCP tool
  calls. The app holds no Google OAuth client and writes no Google REST plumbing.
- **PII scrubbing is a first-class stage**, run before any text is embedded, sent to an
  LLM, or persisted in a form that could reach an artifact.
- **Verbatim-only quotes.** Quotes in the note are extracted (copied), never generated,
  to eliminate LLM fabrication of user wording.
- **Idempotent, checkpointed runs.** A run is keyed by ISO week; re-running mid-week
  updates the same Doc and reuses the same draft rather than duplicating.
- **Proportional tech.** Python + SQLite + a scheduler. Nothing heavier is justified by a
  weekly batch of a few thousand reviews.

---

## 2. Component Breakdown

Each stage below lists its **responsibility**, **inputs**, **outputs**, and **key design
decisions**.

### 2.1 Review Ingestion

**Responsibility:** Fetch recent public reviews for the product from both stores and hand
them to normalization as raw, source-shaped records.

**Inputs:** Product identifiers — App Store app ID (numeric) + country/storefront codes;
Play Store package name (`com.example.app`). A configured lookback window.

**Outputs:** Lists of raw review objects tagged with their `source`.

**Public-export mechanisms (and the constraint that governs them):**

The hard constraint is **"public review exports only — no scraping behind store logins,
no ToS-violating automation."** That rules some options in and others out:

| Source | Allowed mechanism (in scope) | Ruled out (out of scope) |
|---|---|---|
| **App Store** | Apple's **public RSS customer-reviews feed** (`.../rss/customerreviews/...json`), which returns recent reviews per app per storefront without authentication. Optionally App Store Connect's official *export* if the operator owns the app and has legitimate credentials. | Headless-browser scraping of the web storefront; unofficial private endpoints. |
| **Play Store** | A **documented review-export path**: Google Play Console's official CSV/review export (ratings & reviews reports in Cloud Storage) for an app the operator owns, or a **manually supplied public export file** dropped into an ingestion inbox folder. | Automated scraping of the public Play listing (Play has no first-party public review RSS; scraping the listing risks ToS violation). |

**Key decisions:**

- **Pluggable `ReviewSource` interface.** Each store is an adapter implementing
  `fetch(window) -> list[RawReview]`. This isolates the messy per-store differences
  (Apple RSS is paginated JSON; Play is an operator-provided export file) behind one
  contract, and lets us add a "local file import" adapter for manually supplied exports.
- **App Store RSS realities.** The feed is paginated and capped (only a rolling set of
  recent reviews, often most-recent-first, per storefront). The adapter walks pages until
  it passes the window boundary or exhausts pages, and iterates configured storefronts.
- **Play Store realities.** Because there is no sanctioned public review RSS, the primary
  supported path is an **export file** (owner's Console export, or a manually placed CSV).
  The architecture treats "no automated Play fetch available" as an expected, handled
  case: the run proceeds App-Store-only and records the gap in the run log.
- **Fetch is side-effect free w.r.t. downstream.** Ingestion only produces raw records;
  it never dedups or scrubs. That keeps each concern testable in isolation.

### 2.2 Normalization & Deduplication

**Responsibility:** Map heterogeneous raw records into one canonical `ReviewRecord`
schema, coerce types/dates, normalize locale, and drop duplicates.

**Inputs:** `RawReview` objects from each adapter.

**Outputs:** Canonical, de-duplicated `ReviewRecord` rows persisted to storage.

**Canonical `ReviewRecord` schema (explicitly no PII):**

| Field | Type | Notes |
|---|---|---|
| `review_id` | string (PK) | Stable hash: `sha256(source + source_review_id)` if a source ID exists, else `sha256(source + normalized_text + date)`. Used for dedup and idempotency. |
| `source` | enum | `app_store` \| `play_store`. |
| `storefront` | string | Country/locale storefront, e.g. `us`, `gb`. |
| `rating` | int (1–5) | Nullable if the export omits it. |
| `title` | string | Review title; may be empty (Play often has none). Scrubbed. |
| `text` | string | Review body, **PII-scrubbed** before persistence (see 2.5). |
| `review_date` | date (UTC) | Normalized from source timestamp. |
| `locale` | string | BCP-47 where available, e.g. `en-US`; used for windowing/filtering, not stored as PII. |
| `app_version` | string | If the export provides it; useful signal, not PII. |
| `ingested_at` | datetime | Provenance. |
| `run_id` | string | The run that first ingested this record. |

**Explicitly excluded fields (never stored):** reviewer username/nickname/handle,
reviewer profile URL/avatar, email, device ID, IP, or any account identifier — even if the
source export includes them. The normalizer **drops these at the mapping boundary** so
they never touch the database.

**Key decisions:**

- **Dedup strategy.** Prefer source-provided review IDs; fall back to a content hash.
  Dedup is *upsert on `review_id`* so re-ingesting overlapping windows is safe.
- **Idempotent upsert.** Re-running ingestion updates `ingested_at`/edited text but does
  not create new rows — foundational to whole-pipeline idempotency (§4).
- **Locale handling.** Locale is retained for filtering/theming context but is coarse
  (language/country), not a fingerprint.

### 2.3 PII Scrubbing / Anonymization (first-class stage)

**Responsibility:** Guarantee that no personally identifiable information survives into
storage or any artifact. Treated as a **gate**, not a post-hoc cleanup.

**Inputs:** Normalized (but raw-text) review fields.

**Outputs:** Scrubbed `title`/`text`; a scrub report per run.

**What it removes / masks:**

- **Structural PII in text:** emails, phone numbers, URLs with identifiers, `@handles`,
  order/account numbers, long digit runs (card-like), and reviewer-name mentions.
  Implemented with a deterministic regex/rules pass (fast, auditable) as the baseline.
- **Source metadata PII:** already dropped at normalization (§2.2); this stage double-
  checks that excluded fields are absent.
- **Quote anonymization:** when quotes are later selected (§2.6), they come *only* from
  already-scrubbed `text`, so a quote can never reintroduce PII.

**Key decisions:**

- **Deterministic-first, LLM-optional.** The regex/rule pass is the enforced gate.
  An LLM-based NER pass may be layered on for names the regex misses, but the pipeline
  never depends on the LLM for its *guarantee* — it fails closed to the rule set.
- **Scrub-before-embed / scrub-before-LLM.** No unscrubbed text is ever sent to the
  embedding model, the clustering LLM, or the summarizer. This is enforced by ordering:
  scrubbing sits before clustering in the DAG.
- **Fail closed.** If scrubbing errors on a record, that record is quarantined (excluded
  from the note) rather than passed through, and the run log notes the count.
- **Audit trail.** Each run emits counts of redactions by category so privacy behavior is
  observable over time.

### 2.4 Windowing (rolling 8–12 weeks)

**Responsibility:** Select the review set the current run summarizes.

**Inputs:** Persisted `ReviewRecord` rows; the configured window (default 12 weeks, min 8).

**Outputs:** The in-window review set for clustering.

**Key decisions:**

- **Rolling window anchored to run date.** `window_start = run_date - N weeks`. Filter on
  `review_date >= window_start`.
- **Storage is cumulative; the window is a view.** We keep all ingested reviews in the DB
  (cheap) and compute the window at query time. This makes it trivial to widen/narrow the
  window and to compare week-over-week later without re-ingesting.
- **Sparse-data guard.** If in-window volume is below a threshold, the run continues but
  flags "low signal" in the note metadata so readers don't over-interpret 5 reviews.

### 2.5 Theme Clustering (≤ 5 themes)

**Responsibility:** Reduce the in-window reviews to **at most 5 themes**, each with member
reviews and a short label.

**Inputs:** Scrubbed, in-window `ReviewRecord`s.

**Outputs:** ≤5 `Theme` objects: `{label, description, member_review_ids, size, avg_rating}`.

**Two candidate approaches and the tradeoff:**

| Approach | How | Pros | Cons |
|---|---|---|---|
| **A. Embedding + clustering** | Embed each review, cluster (e.g. k-means with k≤5, or HDBSCAN then merge to ≤5), then LLM-label each cluster. | Data-driven; surfaces emergent themes; deterministic given seed. | Cluster labels need a second LLM pass; k selection is fiddly; small-N clustering is noisy. |
| **B. LLM classification vs. taxonomy** | Define a small candidate taxonomy (onboarding, KYC, payments, statements, withdrawals, …). Ask the LLM to assign each review to one theme (or "other"), constrained to ≤5. | Stable, human-readable labels; aligns with the examples in the brief; easy to cap at 5. | Taxonomy may miss novel issues; risk of forcing reviews into preset buckets. |

**Chosen approach: hybrid, taxonomy-anchored with adaptive discovery.**

1. Start from a **seed taxonomy** (config-driven, product-specific).
2. Run an **embedding pass** to detect clusters that don't fit the taxonomy well
   (low similarity to any seed theme) and propose new candidate labels.
3. **Reconcile to ≤5** themes via the LLM, merging near-duplicates. The `≤5` cap is
   enforced programmatically after the LLM proposes labels (truncate/merge by member
   count), so the cap is guaranteed by code, not by prompt compliance.

**Key decisions:**

- **Cap enforced in code.** The 5-theme maximum is a hard post-processing constraint; the
  LLM is *asked* for ≤5 but the orchestrator *guarantees* it.
- **Membership is tracked** (`member_review_ids`) so quote extraction and theme sizing are
  grounded in real reviews, not the model's memory.
- **Stability aid.** Persist the prior week's theme labels and pass them as hints, so
  labels stay comparable week-over-week where the underlying signal is stable (see risks).

### 2.6 Summarization / Weekly Note Generation

**Responsibility:** Produce the ≤250-word, one-page weekly pulse.

**Inputs:** The ≤5 `Theme`s with membership and scrubbed text.

**Outputs:** A structured `WeeklyNote` (title, period, top-3 themes, 3 quotes, 3 actions,
optional metadata) rendered to Markdown/plain text for publishing.

**Required contents (from the brief):** top-3 themes, 3 real user quotes, 3 action ideas.

**Key design considerations:**

- **Top-3-of-5 selection is deterministic, not vibes.** Rank the ≤5 themes by a composite
  score (member count, weighted by recency and by low ratings, since low-star clusters are
  more actionable). Take the top 3. Selection happens in code; the LLM writes prose for the
  chosen 3.
- **Verbatim quote extraction (anti-hallucination).** Quotes are **selected from
  `member_review_ids`**, copied character-for-character from already-scrubbed `text`, and
  validated by substring-matching the quote back against the source record. Any "quote" the
  LLM returns that is not an exact substring of a real scrubbed review is **rejected**.
  This makes fabricated wording structurally impossible in the artifact.
- **Action ideas grounded in themes.** The LLM proposes 3 concrete next steps, each
  explicitly tied to one of the top-3 themes. Prompt forbids generic filler and requires
  each action to reference the theme's evidence.
- **≤250-word constraint.** Enforced twice: prompt instruction *and* a post-generation
  word-count check. If over, the orchestrator requests a tightened rewrite or trims
  deterministically. The cap is guaranteed by the word-count gate, not by trust.
- **No PII by construction.** Because inputs are already scrubbed and quotes are verbatim
  from scrubbed text, the note cannot contain PII.
- **Prompt design.** Structured output (JSON with `themes[]`, `quotes[]`, `actions[]`);
  low temperature; the model receives theme labels + representative scrubbed snippets, not
  the entire corpus, to control token cost and focus.

### 2.7 Google Docs Publishing (via MCP)

**Responsibility:** Write the weekly note into a Google Doc where stakeholders read it.

**Inputs:** Rendered `WeeklyNote` + the target doc identity for this week.

**Outputs:** A Doc ID + shareable URL, recorded in run state.

**Conceptual MCP interaction (no fabricated signatures):**

- The orchestrator calls an MCP **Docs tool** conceptually shaped like *"create a document
  with this title and body"* or *"update the document with this ID to this body"*.
- **Create-vs-update behavior:** run state stores a `doc_id` keyed by ISO week. If a doc for
  the current week already exists, the run **updates** it (overwrite/replace body) rather
  than creating a second doc — this is what makes mid-week re-runs safe.
- **Versioning:** each run appends a small "generated at / run_id" footer so readers can
  tell which run produced the current content; Google Docs' own revision history covers
  finer-grained history.

**Key decisions:**

- **Idempotent publish keyed by week** (see §4).
- **The app never constructs Google API requests** — it only calls the MCP tool with
  title/body/doc-id. Auth is the MCP host's concern (§3).

### 2.8 Gmail Draft Creation (via MCP)

**Responsibility:** Create a **draft** email (never auto-send) to the user/alias containing
or linking to the pulse.

**Inputs:** The Doc URL + a short body (and optionally the note text inline).

**Outputs:** A Gmail draft ID, recorded in run state.

**Conceptual MCP interaction:** call an MCP **Gmail tool** shaped like *"create a draft with
recipient, subject, body"*. Recipient defaults to the configured self/alias address;
subject is `App Review Pulse — <week>`; body links to the Doc and may inline the ≤250-word
note.

**Key decisions:**

- **Draft, not send.** The brief says "draft an email to yourself." The system creates a
  draft only; a human sends it. No send tool is invoked.
- **Idempotent draft keyed by week.** Run state stores `draft_id` per week; a re-run updates
  the existing draft (or recreates only if missing) rather than piling up duplicates.
- **Link-first.** The Doc is the source of truth; the email primarily points at it, so the
  note stays scannable and edits made in Docs remain authoritative.

---

## 3. MCP Integration Architecture

MCP (Model Context Protocol) servers are the **only** way this system touches Google Docs
and Gmail. This is a deliberate architectural choice per the brief's "MCP-first, not manual
Google API calls" constraint.

```mermaid
flowchart LR
    ORCH[Orchestrator / Agent<br/>pipeline runner] -->|MCP tool call:<br/>create/update doc| DOCS[MCP Server:<br/>Google Docs]
    ORCH -->|MCP tool call:<br/>create draft| GMAIL[MCP Server:<br/>Gmail]
    DOCS -->|delegated OAuth| GAPI1[(Google Docs API)]
    GMAIL -->|delegated OAuth| GAPI2[(Gmail API)]
```

**How it fits:**

- The **orchestrator acts as an MCP client**. For publishing and drafting it invokes MCP
  **tools** exposed by the configured Docs and Gmail servers, passing plain arguments
  (title, body, doc id, recipient, subject).
- **Why this replaces bespoke OAuth + REST:** without MCP we'd embed a Google OAuth client
  (consent screen, token refresh, scope management) plus hand-written REST calls for two
  APIs. MCP servers already encapsulate that. We call a tool; the server handles the API.
- **Credential handling is delegated.** OAuth tokens, refresh, and scopes live **in the MCP
  server/host**, not in this app. The app stores **no** Google client secrets or tokens. Its
  only "secret-ish" config is which MCP servers to connect to and the target recipient
  address. This shrinks our security surface substantially.
- **Environment-provided servers.** The exact Docs/Gmail MCP servers depend on the runtime;
  the design targets the *capabilities* ("create/update a document", "create a draft"), not
  specific package names or function signatures. Adapters wrap whichever tools the
  environment exposes, so a server swap is a config change.
- **Graceful degradation.** If an MCP server is unavailable, the run still produces the note
  locally (Markdown file artifact) and records a failed publish/draft step for retry, rather
  than losing the week's work.

---

## 4. Orchestration Model

**Trigger:** A **scheduled weekly job** (e.g. cron / a scheduler entry) is the primary
trigger; a manual "run now" CLI invocation is also supported. Either way a run is created.

**Run identity & idempotency key:** every run is tied to an **ISO week** (`YYYY-Www`). All
externally-visible artifacts (Doc, Gmail draft) are keyed by this week. Re-running the same
week **updates** existing artifacts instead of creating new ones — so a mid-week re-run
never double-posts a Doc or piles up drafts.

**Sequencing (linear DAG with checkpoints):**

```
ingest → normalize+dedup → PII scrub → window → cluster → summarize → publish doc → create draft
```

Each stage writes its result to storage and marks a **checkpoint** in a `runs` table
(`stage`, `status`, `timestamp`, output pointer). This gives:

- **Resumability.** A failed run resumes from the last successful checkpoint (e.g. if the
  Gmail step failed, re-run picks up at "create draft" using the already-published Doc).
- **Idempotency per stage.** Ingest upserts by `review_id`; publish updates the week's Doc
  by stored `doc_id`; draft updates the week's draft by stored `draft_id`.

**Error handling:**

- **Transient errors** (network, MCP timeout): bounded retry with backoff.
- **Partial-source failure** (e.g. no Play export this week): continue with available
  sources; annotate the note and run log.
- **Fail-closed on privacy:** a scrubbing failure quarantines the record, never leaks it.
- **Non-fatal publish failure:** the local Markdown artifact is always written, so the note
  is never lost even if Docs/Gmail are down; those steps are retried on the next run.

**State store:** a single **SQLite** DB (`reviews`, `themes`, `runs`, `artifacts`) plus a
per-run folder of file artifacts (rendered note `.md`, scrub report, cluster dump).

---

## 5. Data Flow — Tracing One Review

```mermaid
sequenceDiagram
    participant Store as App/Play (public export)
    participant Ing as Ingestion adapter
    participant Norm as Normalize+Dedup
    participant Scrub as PII Scrub
    participant Win as Windowing
    participant Clu as Clustering
    participant Sum as Summarizer
    participant Docs as MCP Docs
    participant Gmail as MCP Gmail

    Store->>Ing: raw review {id, rating, title, body, date, user="jsmith"}
    Ing->>Norm: RawReview (source-tagged)
    Norm->>Norm: map to ReviewRecord; DROP username; hash review_id; upsert
    Norm->>Scrub: title/text (raw wording)
    Scrub->>Scrub: redact email/phone/@handle/names → scrubbed text
    Scrub-->>DB: persist scrubbed ReviewRecord (no PII)
    Win->>Clu: review is within last 12 weeks → included
    Clu->>Clu: assigned to theme "withdrawals" (member_review_ids += review_id)
    Sum->>Sum: theme ranks top-3; verbatim quote copied from scrubbed text; substring-validated
    Sum->>Docs: create/update weekly Doc (title, body incl. quote)
    Docs-->>Sum: doc_id + URL
    Sum->>Gmail: create draft (to=self, subject, body links Doc)
    Gmail-->>Sum: draft_id
```

Narrative: a raw review arrives with a reviewer username. Normalization **drops the
username** and mints a stable `review_id`. PII scrubbing redacts any in-text identifiers.
The scrubbed record falls inside the 12-week window, gets clustered into a theme, and if
selected, its **verbatim scrubbed** sentence becomes one of the three quotes — validated as
an exact substring of a real review. The note is published to the week's Doc via MCP, and a
Gmail draft linking that Doc is created via MCP.

---

## 6. Technology Choices

Kept intentionally proportional to a **weekly batch of a few thousand reviews**.

| Concern | Choice | Justification |
|---|---|---|
| Language/runtime | **Python 3.11+** | Strong ecosystem for HTTP, CSV, embeddings, LLM SDKs, and MCP clients; ideal for a data pipeline. |
| Pipeline structure | **Plain functions/classes behind a small CLI** (e.g. Typer) | A linear DAG doesn't need Airflow/Prefect; a CLI + scheduler is enough and far simpler to operate. |
| Scheduling | **GitHub Actions** cron workflow (`.github/workflows/weekly-run.yml`, `0 6 * * 1`) | Weekly cadence; no need for a workflow engine; free tier sufficient; `workflow_dispatch` for manual runs. |
| Storage | **SQLite** (single file) + a per-run artifacts folder | Handles reviews/themes/runs comfortably; zero-ops; easy to inspect and back up. No server DB warranted. |
| HTTP | **httpx / requests** | For the App Store RSS feed and fetching operator-provided export files. |
| Clustering/embeddings | **A hosted embedding model** + scikit-learn (k-means/HDBSCAN) *or* LLM classification | Small-N; no vector DB needed. Vectors held in memory per run. |
| LLM | **A single LLM endpoint** via its SDK, low temperature, structured (JSON) output | Used for labeling, summarizing, action ideas. Verbatim quotes bypass the LLM's wording. |
| Google Docs / Gmail | **MCP servers (environment-provided)** | Per the MCP-first constraint; no bespoke OAuth/REST. |
| Config/secrets | **`.env` / config file**; Google auth lives in the MCP host | App holds only MCP endpoints + recipient address. |
| Testing | **pytest**, with recorded fixtures for RSS/CSV and a fake MCP client | Deterministic tests for scrubbing, dedup, windowing, cap enforcement, quote validation. |

**Explicitly avoided:** Kafka, microservices, Kubernetes, a server-based RDBMS, a vector
database, and a workflow orchestration cluster — none are justified by this workload.

---

## 7. Constraints Traceability

| # | Constraint (from problem statement) | Enforcing component | How it is guaranteed |
|---|---|---|---|
| C1 | **Public review exports only; no scraping behind logins / no ToS violations** | §2.1 Ingestion adapters | Only the Apple public RSS feed and operator-owned/manually-supplied exports are implemented; no login-gated scraping path exists in the code. |
| C2 | **Max 5 themes for clustering** | §2.5 Clustering | LLM asked for ≤5; a **code post-processing step** hard-caps/merges to 5. Guaranteed by code. |
| C3 | **Pulse highlights top 3 themes** | §2.6 Summarizer | Deterministic ranking selects exactly 3 of the ≤5 themes. |
| C4 | **3 real user quotes, no invented wording** | §2.6 Summarizer | Quotes are copied verbatim from scrubbed reviews and **substring-validated**; non-matching quotes rejected. |
| C5 | **3 action ideas grounded in themes** | §2.6 Summarizer | LLM produces exactly 3 actions, each tied to a top-3 theme's evidence. |
| C6 | **Note ≤250 words** | §2.6 Summarizer | Post-generation **word-count gate**; over-length triggers tighten/trim before publish. |
| C7 | **No PII in any artifact** | §2.2 (drops PII fields) + §2.3 (scrub gate) | PII fields dropped at mapping; text scrubbed before persist/embed/LLM; fail-closed quarantine; audit counts. |
| C8 | **MCP-first for Docs & Gmail (no bespoke OAuth+REST)** | §3 MCP integration | Docs/Gmail reached only via MCP tool calls; app holds no Google OAuth client or REST code. |
| C9 | **8–12 week import window** | §2.4 Windowing | Rolling window (default 12, min 8) computed from run date over cumulative storage. |
| C10 | **Email is a draft to self/alias** | §2.8 Gmail | Only a "create draft" tool is invoked; no send path; recipient defaults to configured self/alias. |

---

## 8. Non-Goals / Out of Scope

- **Real-time or streaming processing.** This is a weekly batch; reviews are not processed
  as they arrive.
- **Multi-app / portfolio analytics.** One product per configured run. (Multiple apps =
  multiple configs/runs, not a built-in aggregation feature.)
- **Historical trend dashboards / BI.** No week-over-week charts, no dashboard UI. The
  artifact is a one-page note; the DB retains history but visualization is not built.
- **Sentiment scoring as a deliverable.** Rating is used as signal, but a formal
  sentiment/NPS model is not in scope.
- **Automatic sending of email.** Drafts only; a human sends.
- **Responding to reviewers / reputation management.** Read-only insight, no write-back to
  stores.
- **Full-fidelity historical backfill beyond available exports.** Bounded by what the public
  export mechanisms actually return (esp. App Store RSS's rolling cap).
- **Translation / multilingual normalization as a feature.** Locale is retained; quotes are
  presented as-written. Cross-language theming is best-effort, not guaranteed.
- **A hardened multi-tenant service.** Single-team, single-operator tool.

---

## 9. Open Questions / Risks

| Risk / question | Impact | Mitigation / stance |
|---|---|---|
| **Play Store has no sanctioned public review RSS.** | Play coverage may depend on operator-owned Console exports or manual file drops. | Treated as a first-class case: run proceeds with available sources, gap noted. Primary Play path is the export file, not scraping. |
| **App Store RSS is capped/rolling.** | Full 8–12 weeks may not be retrievable if volume is high; older reviews age out of the feed. | Ingest cumulatively over time (weekly runs accrete history); document the cap; don't claim completeness. |
| **Theme taxonomy drift week-over-week.** | Labels may shift, hurting comparability. | Seed taxonomy + prior-week label hints + adaptive discovery; accept some drift, surface it rather than hide it. |
| **LLM hallucination in quotes.** | Fabricated user wording would violate C4 and erode trust. | **Structurally prevented**: quotes are verbatim-extracted and substring-validated; the LLM never authors quote text. |
| **LLM over-length / cap violations.** | Note could exceed 250 words or >5 themes / >3 of anything. | Code gates enforce every numeric cap after generation; prompts are advisory only. |
| **PII slipping through regex scrubbing.** | Privacy violation (C7). | Deterministic rules as the enforced gate + optional LLM NER; fail-closed quarantine; per-run audit counts; scrub-before-everything ordering. |
| **MCP server availability / auth setup.** | Publish/draft could fail; first-run OAuth in the MCP host needs setup. | Local Markdown artifact always written; failed publish/draft retried next run; auth is the MCP host's responsibility, documented as a setup prerequisite. |
| **Low review volume ("low signal").** | Themes/quotes may over-represent a handful of reviews. | Volume threshold flags "low signal" in note metadata. |
| **Cost of embeddings/LLM per run.** | Minor, but unbounded if corpus grows. | Summarizer receives representative snippets, not full corpus; weekly cadence; small-N. |
```
