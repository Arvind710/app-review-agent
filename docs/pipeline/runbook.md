# Runbook & Common Failure Modes

This document outlines common operational scenarios and failure modes for the App Review Analyst Agent, and how to recover from them.

## 1. MCP Server Auth Not Set Up Yet

**Symptom:** The pipeline fails at the `publish_doc` or `publish_email` stage. The logs indicate an unauthorized error or failure to interact with the Google Workspace MCP server.

**Root Cause:** The Google Workspace MCP server requires OAuth 2.0 authorization before it can perform actions on behalf of the user. If this is a fresh deployment, or the token has expired, the MCP server will reject requests.

**Resolution:**
1. Navigate to your MCP server host logs (e.g., in Railway).
2. Look for the OAuth authorization URL printed during startup or when a request fails.
3. Open the URL in your browser and authorize the application with the configured Google Account.
4. Once authorized, resume the pipeline by running:
   ```bash
   uv run app-review-insights retry [ISO-WEEK]
   ```
   *(e.g., `uv run app-review-insights retry 2026-W30`)*

## 2. LLM Budget Exhausted Mid-Run

**Symptom:** The pipeline pauses at the `cluster` or `summarize` stage. Logs show `Groq budget exceeded during cluster` (or `summarize`) `. Deferring to next run.` (The message keeps its old name; it applies to whichever LLM is configured.)

**Root Cause:** The LLM budget guard has determined that the daily limit (Tokens Per Day or Requests Per Day) has been exhausted.

**Resolution:**
1. This is an expected and handled scenario. The pipeline explicitly marks the stage as `deferred` rather than crashing.
2. LLM labels already paid for are saved, so nothing is redone. The pipeline will automatically pick up from the deferred stage upon the next scheduled run or manual trigger.
3. The day limit is a spending guard for Claude (`LLM_MAX_TPD`, default 2M tokens) and the plan limit for Groq. To go on sooner, raise it or wait for 00:00 UTC, then re-run the pipeline.

## 3. Play Export Missing

**Symptom:** The generated Weekly Note contains an annotation: `*Note: Play Store data was unavailable for this run.*` Logs show `Play Store fetch failed... Missing Play Store export.`

**Root Cause:** The Play Store ingestion relies on CSV exports. If no export file is found or if the configured Google Play Console export path is invalid/empty, the system skips it.

**Resolution:**
1. This is a non-fatal error (graceful degradation). The pipeline continues using only App Store data.
2. To fix this for the *next* run, provide the Play Store CSV export in the expected location as per your environment setup.
3. If you require a complete report for the current week, supply the CSV export and manually reset the run state in the SQLite DB (or delete the run's checkpoints in `runs` table), then trigger the run again.

## 4. Low-Signal Week

**Symptom:** The final generated note contains "No reviews available" or indicates "Low review volume" without detailed themes.

**Root Cause:** The number of reviews matching the configured window (`window_weeks`) is below the threshold needed to generate meaningful insights.

**Resolution:**
1. Consider widening the review window to capture more data. Edit your `config.yaml` and increase the `window_weeks` (e.g., from 8 to 12).
2. After updating the configuration, you can rerun the pipeline. Note that since this run was marked as completed (`done`), you will need to start a new run ID or clear the checkpoint state for this week to regenerate the report with the wider window.

## 5. Dashboard Operations

### Dashboard Migrations (Apply & Verify)
The dashboard uses an idempotent migration system. It automatically applies pending migrations sequentially on every `postrun` invocation.
- **Apply**: Migrations run automatically during `python -m dashboard.postrun`.
- **Verify**: The migrations are recorded in the `schema_migrations` table. If the database schema gets out of sync or corrupted, you can often fix it by restoring from a backup (see Backup & Recovery).

### Postrun Invocation & Self-Heal
The `dashboard.postrun` module is the bridge between the pipeline and the dashboard.
- It is designed to be fully idempotent and self-healing.
- If you notice missing data, stale lineage, or un-applied rules on the dashboard, manually trigger the postrun:
  ```bash
  python -m dashboard.postrun
  ```
- It automatically detects the latest completed canonical run and re-computes views, lineage, and rules.

### Weekly Ambiguous Lineage Review
The dashboard handles theme lineage automatically, but near-matches (e.g., 85%-95% similarity) are flagged as "ambiguous".
- **Action Required**: Once a week, operators should navigate to the **Pipeline Health** (Ops) page in the dashboard.
- **Process**: Review the "Ambiguous Lineage Queue". Use the manual re-link control to confirm or correct these mappings. This should take less than 1 minute and ensures trend continuity.

### Backup & Recovery Note
The dashboard is a read-heavy projection of the pipeline's core data, but it does hold state for `actions` and `recommendations` (rules).
- **Rebuildable Objects**: All views (`v_*`) and lineage history (`theme_lineage`) can be safely destroyed and perfectly rebuilt from scratch by running `python -m dashboard.postrun`.
- **Precious State**: Only the `actions` tracker and rule dismissals (`recommendations`) are precious. Back up the SQLite DB file (`app_review_insights.db`) before running manual destructive SQL on these tables.
