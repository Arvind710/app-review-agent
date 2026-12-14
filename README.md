# App Review Pulse

**Every Monday morning, an AI agent reads the past week's App Store and Play Store reviews of Groww and turns them into a one-page pulse:** whether the week was better or worse than usual, the specific problems users ran into, what to do about each, and what they praised. The pulse is published to a Google Doc and emailed to the team automatically, with nobody running anything. A live dashboard shows how things change over time, and traces every number back to the reviews behind it.

**Live dashboard:** [groww-app-review-analyst-agent.streamlit.app](https://groww-app-review-analyst-agent.streamlit.app) · **Weekly pulse:** [Google Doc](https://docs.google.com/document/d/19_GAxeHcMSgWSvopYUb6wqC1Ni5jALdL_s3N5rPJSQo/edit) · **Label quality:** [evaluation](docs/eval.md)

[![Watch the one-minute demo](docs/demo/poster.jpg)](https://arvind710.github.io/app-review-agent/demo/highlights.mp4)

Want the details? Watch the [full two-minute tour](https://arvind710.github.io/app-review-agent/demo/full-tour.mp4) of every page.

## The problem

A consumer fintech app gets about 200 new store reviews a week. Nobody reads them all. Someone skims a few, a loud complaint gets forwarded, and a recurring problem surfaces weeks late, usually after the rating has already dropped. Three teams want something different from those reviews:

| Team | Question | Where the pulse answers it |
|---|---|---|
| Product | What should we fix first? | Top 3 pain points, each with a count, a quote and a next step |
| Support | What are users saying, and what confuses them? | "What users are saying": what they like, what they ask about |
| Leadership | Are we getting better or worse? | A one-line verdict against the usual week; trends and a problem tracker on the dashboard |

## What you get every Monday

An excerpt from the pulse for 30 Nov – 6 Dec 2026:

> **189 reviews · 3.4★ average · 40% complaints (usually 43%), 60% praise**
> A normal week. Nothing new this week; App Performance is still the most persistent complaint, a top pain point in 7 of the last 8 weeks.
>
> **Top pain points and what to do**
> 1. **Customer support slow, chatbot-only, unhelpful responses** · Customer Support · 8 reviews → Add live human support handoff and ticket status updates to cut chatbot-only dead ends.
> 2. **Withdrawals blocked, delayed or money stuck** · Payments & Withdrawals · 7 reviews → Fix stuck bank-account changes and withdrawals; show pending status and a resolution deadline.
> 3. **High brokerage and hidden charges on trades** · Fees And Charges · 6 reviews → Itemise brokerage, auto square-off and DP charges clearly before trade confirmation.

Every pulse has: a verdict on the week, the top 3 pain points with actions, the top 3 themes with a verbatim quote each, and what users praise and ask about. Every number is computed in code; Claude only writes the words around them.

## The dashboard

| Page | What it's for |
|---|---|
| **This week** | The pulse, with each pain point's reviews one click away |
| **Trends** | Which themes are rising; patterns tested for chance; whether a release changed anything |
| **Problem tracker** | Whether the problems the pulse flagged are going away |
| **Reviews** | Every review behind any number, filterable by week, theme, rating and app version |
| **How it works** | The method, its limits and the demo |

## What it found

From 6,700 reviews over 28 weeks (June to December 2026). Each holds after correcting for the number of tests run:

- **Complaints rise while the market is open.** 46% of reviews posted on weekdays between 9:15 and 15:30 IST are complaints, against 36% at other times, and it's higher in 23 of 27 weeks. The app is judged hardest while people are trading.
- **Trading Features complaints cost the most rating:** without them the average would be 0.18★ higher, more than any other theme.
- **Account Statements and Customer Support complaints move together** week to week: when one rises, so does the other. Worth investigating as one problem: account issues that reach support and stay unresolved.

## How good is it?

Checked against hand-labelled reviews ([method and results](docs/eval.md)):

| | Right |
|---|---|
| Review sorted into the right theme | **79%** (82% weighted by how common each theme is) |
| Review belongs to the pain point it was grouped under | **95%** |

Pain points are reliable. Themes are right about 4 times in 5. The misses come from the keyword pass treating "the app is broken" as the feature that broke and filing short verdicts ("very good app") under a topic. The fix, routing the keyword pass's close calls to Claude, is the next step.

## How it works

```mermaid
flowchart LR
    A[App Store +<br/>Play Store reviews] --> B[Clean and<br/>scrub personal data]
    B --> C[Sort into<br/>9 themes]
    C --> D[Count, compare with<br/>the usual week]
    D --> E[Claude: pain points,<br/>actions, headline]
    E --> F[Google Doc +<br/>email via MCP]
    E --> G[Dashboard]
```

A GitHub Action runs every Monday at 06:00 UTC. Reviews are cleaned and stripped of names and account numbers before anything is stored or sent to an LLM. Themes come from keyword matching, with Claude Sonnet 5.5 labelling what the keywords miss. Code counts each theme and compares it with its own 12-week average; Claude groups the complaints into specific problems and writes the actions. The pulse is published and emailed through a separate [MCP server](https://github.com/Arvind710/google-workspace-mcp-server) that can only write to the one pulse Doc and email the team. It costs about $0.05 to $0.10 a week.

Details: [architecture](docs/architecture.md) · [runbook](docs/runbook.md).

## Key decisions

- **Pain points, not just themes.** "Customer Support" is too broad to act on; "support is chatbot-only and doesn't resolve withdrawals, 8 reviews" isn't.
- **Judged against the usual week, not last week.** Week-to-week swings of 3 to 5 points are noise at this volume, so the verdict only says "worse" beyond about two standard errors.
- **9 themes, not the brief's 5.** A cap of 5 pushed support, fees and performance complaints into catch-all buckets, hiding what the pulse exists to show.
- **Recoverable runs.** Each stage is checkpointed, so a failed Monday resumes instead of duplicating.

## Run it yourself

Requires Python 3.12 and [uv](https://github.com/astral-sh/uv).

```bash
uv sync
cp .env.example .env        # add ANTHROPIC_API_KEY (or run `ant auth login`)

# The dashboard, on the public snapshot (no keys needed)
DASHBOARD_DB=data/dashboard_snapshot.db uv run streamlit run dashboard/app.py

# The pipeline for one week, without publishing
uv run python cli.py run --week 2026-W49 --no-publish
```

Publishing needs the [MCP server](https://github.com/Arvind710/google-workspace-mcp-server) running and its endpoint and key in `.env`. App IDs, the window and the theme cap are in [`config.yaml`](config.yaml). Tests: `uv run pytest` (237 tests); lint: `uv run ruff check .`.

## Repository

| Path | What's there |
|---|---|
| `app_review_insights/` | The pipeline: ingest, clean, theme, summarise, publish |
| `dashboard/` | The Streamlit dashboard |
| `docs/` | [Architecture](docs/architecture.md), [evaluation](docs/eval.md), [runbook](docs/runbook.md), [demo](docs/demo.md); `archive/` holds the original build plans |
| `eval/` | The hand-labelled evaluation sample and results |
| `scripts/` | Backfill, public snapshot, evaluation, demo recording |
| `data/` | The scrubbed public snapshot the dashboard reads |

Built as a milestone project of the NextLeap Product Manager Fellowship. Uses only public store reviews. [MIT licence](LICENSE).
