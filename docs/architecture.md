# Architecture

> How the agent turns a week of store reviews into a pulse, and how the dashboard reads it.

## The weekly run

A GitHub Action runs every Monday morning and reports the week that just ended (Monday to Sunday). It is scheduled hourly from 06:17 to 11:17 UTC (11:47 to 16:47 IST), because GitHub can delay or drop a scheduled run and never retries one. The first run that gets through delivers the pulse; it records the week as delivered, so the later runs stop at their first step. Exactly one pulse and one email go out per week.

```mermaid
flowchart LR
    A[App Store RSS<br/>Play Store listing] --> B[1 Ingest<br/>normalise · dedupe · filter<br/>scrub personal data]
    B --> C[2 Window<br/>last 12 weeks]
    C --> D[3 Theme<br/>keyword match, then Claude<br/>for what doesn't match]
    D --> E[4 Summarise<br/>numbers in code<br/>pain points + note by Claude]
    E --> F[5 Google Doc<br/>via MCP]
    F --> G[6 Email<br/>via MCP]
    E --> H[(SQLite)]
    H --> I[Public snapshot<br/>→ Streamlit dashboard]
```

| Stage | What happens | Code |
|---|---|---|
| 1 Ingest | Pulls new reviews from the App Store RSS feed (India and US storefronts) and the public Play Store listing. Normalises them to one record, drops duplicates, emoji-only and very short reviews and Devanagari-script text, and scrubs names, account numbers, long digit runs and handles **before anything is stored or sent to an LLM**. | `ingest/`, `normalize/`, `pii/` |
| 2 Window | Selects the last 12 complete weeks, so theme names are learned from enough text to stay stable week to week. | `window/` |
| 3 Theme | Each review is matched to one of 9 themes by TF-IDF similarity to keyword-enriched theme descriptions. Reviews that match nothing go to Claude, one label each (cached, so a review is never paid for twice). What's still unlabelled is clustered to catch a new theme. | `cluster/` |
| 4 Summarise | **Code** counts this week's reviews per theme, compares each theme with its own 12-week average (a spike is ≥1.5× and ≥10 complaints), decides whether the week is better or worse than usual (beyond ~2 standard errors), and picks what's new against the previous 4 weeks. **Claude** groups this week's complaints into specific pain points, writes one action per pain point and the one-line headline. Code then checks every quote is verbatim and the note stays near one page. | `summarize/` |
| 5 Publish Doc | Replaces this week's entry in the pulse Google Doc, or adds it at the top. | `publish/docs_mcp.py` |
| 6 Email | Emails the pulse to the team, linking to the Doc and the dashboard. In this public deployment the email is created as a Gmail draft and sent by hand, so a leaked key can never send mail as the account. | `publish/gmail_mcp.py` |

Each stage saves a checkpoint. A failed run resumes from the failed stage; publishing is idempotent, so a re-run updates the week's Doc entry and draft rather than adding another.

### LLM use

Every LLM call goes through one interface (`llm/`), using Claude Sonnet 5.5 with schema-constrained structured outputs, so replies always parse. Claude does what needs reading comprehension: labelling reviews the keywords miss, grouping complaints into problems, writing actions and the headline. **Every number in the note is computed in code**, and a check regenerates the note once if it claims a change the numbers don't support. A daily token budget defers a stage rather than failing it. Groq is still supported (`llm_provider: groq`).

Cost: about $0.05 to $0.10 a week.

### MCP and Google access

Publishing goes through a separate MCP server, [google-workspace-mcp-server](https://github.com/Arvind710/google-workspace-mcp-server). The Action starts it on the runner for the length of the job and calls it over localhost with a bearer key; it is never reachable from the internet. Its Google OAuth scopes are `drive.file` (only Docs the app itself created) and `gmail.compose` (drafts). Allowlists pin it to the one pulse Doc and the one recipient, and its send-email tool is not registered.

### State

- `app_review_insights.db` (SQLite) holds reviews, theme assignments, runs, checkpoints, artifacts and delivery records. In the Action it persists between weeks in the Actions cache and is never committed.
- After each run, `scripts/make_snapshot.py` writes `data/dashboard_snapshot.db`: the same data minus delivery records, the recipient address and the Doc ID, checked to contain no email addresses. That snapshot is committed and is what the public dashboard reads.

## The dashboard

A Streamlit app (`dashboard/`), deployed on Streamlit Community Cloud from `main`. It reads the snapshot through SQL views (`dashboard/views.sql`) and is read-only in public. Every page shows the week chosen in the sidebar.

| Page | Question it answers |
|---|---|
| This week | Is this week normal? What are the top pain points and what do we do? What are users saying? |
| Trends | Is it getting better or worse, which themes are moving, which patterns are beyond chance, did a release cause it? |
| Problem tracker | Are the problems the pulse flagged going away? |
| Reviews | Show me the reviews behind any number. |
| How it works | How the pulse is made, and its limits. |

Statistics on Trends (`dashboard/insights.py`): chi-square for complaint share in market hours, Kendall's tau for steady trends, Spearman correlation of week-to-week changes for themes that move together, all Holm-corrected for the number of tests.

A second workflow visits the app every 8 hours so Streamlit doesn't put it to sleep.

## Repository layout

| Path | What's there |
|---|---|
| `app_review_insights/` | The pipeline: one package per stage, plus `llm/`, `storage/` and `orchestrate/` (stages, checkpoints, retries) |
| `cli.py` | `run`, `retry` and `status` commands |
| `dashboard/` | Streamlit app: `app.py`, one module per page in `app_pages/`, data access in `pulse_data.py`, statistics in `insights.py` |
| `scripts/` | Backfill, public snapshot, keep-awake, MCP check, evaluation, demo recording |
| `eval/` | The labelled evaluation sample and its results |
| `data/dashboard_snapshot.db` | The scrubbed public snapshot the dashboard reads |
| `tests/`, `dashboard/tests/` | 237 tests (pytest) |
| `.github/workflows/` | `weekly-run.yml` (the Monday run), `ci.yml` (lint and tests on every push), `keep-awake.yml` |
| `docs/` | This page, evaluation, runbook, demo; `archive/` holds the original build plans |
