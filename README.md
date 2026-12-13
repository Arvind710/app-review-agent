# App Review Analyst Agent

App Review Analyst Agent is a tool that automates the collection, filtering, clustering, and summarization of app reviews from the Apple App Store and Google Play Store into a concise weekly pulse. It uses an LLM (Groq) to draft a summary and actions, and publishes the result to a Google Doc and Gmail draft via MCP servers.

**Label quality:** on hand-checked reviews, themes are right 79% of the time and pain-point groupings 95%. See [docs/eval.md](docs/eval.md) for the method, the per-theme scores and where it goes wrong.

## Prerequisites

1. **Python 3.12+** and [uv](https://github.com/astral-sh/uv) (or another dependency manager).
2. **Anthropic API access:** run `ant auth login`, or set `ANTHROPIC_API_KEY` (from the [Claude Console](https://platform.claude.com/)). Every LLM step uses Claude Sonnet 5.5; Groq is an option via `llm_provider: groq` in `config.yaml`.
3. **Google Workspace MCP Server:** A deployed instance of the Google Workspace MCP server configured with your Google account. (First-time setup requires you to complete the OAuth flow on the MCP host).

## Setup

1. **Install Dependencies:**
   ```bash
   uv sync
   ```

2. **Configuration (`config.yaml`):**
   This file holds non-sensitive pipeline tuning knobs only (app IDs, window size, filters).
   Update it with your target app identifiers:
   ```yaml
   app_id: "YOUR_APPLE_APP_ID"
   play_package_name: "com.your.app.package"
   ```

3. **Environment Variables (`.env`):**
   Copy the template and fill in your values:
   ```bash
   cp .env.example .env
   ```
   Then edit `.env` with your real credentials:
   ```env
   ANTHROPIC_API_KEY=your_anthropic_api_key_here
   MCP_API_KEY=your_mcp_api_key_here
   DOCS_MCP_ENDPOINT=https://your-mcp-server-url
   GMAIL_MCP_ENDPOINT=https://your-mcp-server-url
   RECIPIENT_EMAIL=your.email@example.com
   GOOGLE_DOC_ID=your_google_doc_id_here
   ```

## How to Run Manually

You can trigger a manual run via the CLI:
```bash
uv run app-review-insights run
```

To run for a specific ISO week:
```bash
uv run app-review-insights run --week 2026-W30
```

To run without side-effects (dry run):
```bash
uv run app-review-insights run --dry-run
```

## How to Widen/Narrow the Analysis Window

The review window is configured in `config.yaml`. By default, it analyzes the trailing 12 weeks to ensure enough data volume.
To change it, modify `window_weeks`:
```yaml
window_weeks: 8  # Minimum recommended is 8
```

## Inspecting a Failed Run

The system outputs a detailed log containing a run summary at the end of each run. It is also stored in the SQLite database as an artifact (`artifact_type: run_summary`).
You can check the run status and checkpoint history using:
```bash
uv run app-review-insights status
```

To retry a specific failed week (it will resume from the last successful stage):
```bash
uv run app-review-insights retry 2026-W30
```
For deeper failure mode resolution, consult the [Runbook](Docs/runbook.md).

## Known Limitations

- **Hinglish (Romanized Hindi) Gap:** The system uses Devanagari script detection to drop Hindi reviews. Reviews written in Hindi but using the Latin alphabet ("Hinglish") are not caught by this filter and may proceed to summarization.
- **App Store RSS Rolling Cap:** The App Store RSS feed only serves a limited number of recent reviews (typically up to 500). In very high-volume weeks, the full 8-12 week window may not be retrievable purely from the live feed. Over time, as runs accumulate data in the local SQLite database, this gap will close.
