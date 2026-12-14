# Runbook

> Running the agent, and what to do when a week fails. How it works is in [architecture.md](architecture.md).

## The schedule

| Workflow | When | What it does |
|---|---|---|
| `weekly-run.yml` | Mondays hourly 06:17–11:17 UTC, or by hand (Actions → Weekly App Review Pulse → Run workflow) | Runs the pipeline for the week that just ended, publishes the Doc entry and Gmail draft, commits the refreshed dashboard snapshot. Stops at once if the week was already delivered; tick **force** when running by hand to regenerate a delivered week (its Doc entry is replaced in place) |
| `ci.yml` | Every push | Lint (ruff) and all tests |
| `keep-awake.yml` | Every 8 hours | Opens the public dashboard so Streamlit doesn't put it to sleep |

GitHub emails the repository owner when a scheduled run fails.

**Secrets** (Settings → Secrets and variables → Actions): `ANTHROPIC_API_KEY`, `MCP_API_KEY`, `GOOGLE_TOKEN_JSON` (the MCP server's Google OAuth token), `GOOGLE_DOC_ID`, `RECIPIENT_EMAIL`. `GROQ_API_KEY` only if `llm_provider: groq`.

## Commands

```bash
uv run python cli.py run                          # the last complete week
uv run python cli.py run --week 2026-W49          # a specific week
uv run python cli.py run --week 2026-W49 --no-publish   # everything except the Doc and the email
uv run python cli.py run --dry-run                # walk the stages without fetching, LLM calls or publishing
uv run python cli.py retry 2026-W49               # resume a failed week from its failed stage
uv run python cli.py status                       # the last runs and the stage each reached
```

Fill or redo past weeks: `uv run python scripts/backfill.py --from 2026-W42 --to 2026-W49` (add `--redo-before <date>` to re-run weeks produced before a change).

## When a week fails

Every stage saves a checkpoint, and publishing can't post a week twice, so the fix is nearly always: correct the cause, then **re-run the workflow** (or `retry <week>`). It resumes where it stopped.

| Symptom (in the run log) | Cause | Fix |
|---|---|---|
| `MCP server did not start` | The server's dependencies or its token failed | Read the "MCP server log" step. If Google says `invalid_grant`, the OAuth token expired or was revoked: re-authorise locally with the MCP server's setup script and update `GOOGLE_TOKEN_JSON`. |
| `Anthropic API: not authenticated` | Key missing or revoked | Replace `ANTHROPIC_API_KEY` |
| `... budget exceeded ... Deferring to next run` | The daily token guard (`LLM_MAX_TPD`, default 2M) was reached | Nothing breaks: the stage is marked deferred and labels already paid for are kept. Re-run after 00:00 UTC, or raise the limit. |
| `Request declined` or `Response cut off` | Claude refused or hit its length limit on one call | Re-run; the step falls back where it can (pain points fall back to theme-level actions). If it repeats, look at the reviews of that week. |
| A theme shows as a spike in a nearly empty week | The Play Store collection for that week was incomplete | Weeks with under 50 Play Store reviews are left out of baselines automatically. Backfill the week once the store pages are reachable. |
| The Doc entry is missing but the run says done | The Doc ID or allowlist doesn't match | Check `GOOGLE_DOC_ID` matches the server's allowlist, then re-run: the publisher replaces or inserts the week's entry. |

## Checking a run

- **Doc:** the week's entry sits at the top of the pulse Doc, in the current format.
- **Email:** a draft titled with the week, addressed to `RECIPIENT_EMAIL`, waiting in Drafts. Nothing is sent.
- **Dashboard:** after the snapshot commit, Streamlit redeploys within a few minutes; the new week appears in the week picker.

## Dashboard locally

```bash
DASHBOARD_DB=data/dashboard_snapshot.db uv run streamlit run dashboard/app.py
```
