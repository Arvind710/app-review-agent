# Product decisions

> **Summary.** What problem this agent solves, how the reference build approached it, and where this build departs from the brief and why. How it works is in [architecture.md](architecture.md); how good its labels are is in [eval.md](eval.md).

## 1. The problem

Product, support and leadership teams at a consumer fintech app (Groww) get thousands of App Store and Play Store reviews a quarter. Nobody reads them all. Someone skims a few, a loud complaint gets forwarded, and recurring problems surface late, usually only after the rating drops.

The brief, set as a milestone of the NextLeap Product Manager Fellowship:

- Pull 8–12 weeks of public reviews from both stores.
- Group them into at most 5 themes.
- Write a weekly one-page note (≤250 words) with the top 3 themes, 3 verbatim user quotes and 3 action ideas.
- Publish the note to Google Docs and create a Gmail draft, **through MCP servers**, not hand-written Google API code.
- Include no personal data.

| Reader | What they need from the pulse |
|---|---|
| Product / Growth | Which problems to fix first, backed by real signals |
| Support | What users are saying, so messaging matches |
| Leadership | A one-page health check without reading raw reviews |

## 2. The reference approach

The course's reference build covered the same ground in a fixed sequence:
1. Generate the spec: problem statement → architecture → phased implementation plan → edge cases.
2. Download reviews: App Store RSS plus the public Play Store listing.
3. Filter out reviews under 8 words, with emoji, or in Hindi.
4. Cluster the reviews into themes, then summarise with Groq (`llama-3.3-70b-versatile`) within the free-tier limits.
5. Build an MCP server with two tools (send email, append to Doc) and deploy it on Railway.
6. As stretch goals, add a GitHub Actions schedule and a dashboard.

## 3. What this build does differently, and why

| Decision | Brief / reference | This build | Why |
|---|---|---|---|
| **Top themes = most talked about, with the mood shown** | Top 3 = what users talk about most | Top 3 = most reviews this week. Each shows its praise (4–5★) and complaints (1–3★). The theme with the most complaints ("biggest pain") and any spike always make the list. Generic "great app" / "worst app" reviews ("Overall Satisfaction") count toward the week's mood line, not as a theme. | The first build ranked by complaints only, which served Product but hid what users like and what they ask about, which Support needs for messaging. Volume with mood follows the brief and still keeps the week's biggest problem in view. The note also gained a one-line mood summary (Leadership) and a "What users are saying" section (Support), and is held to the brief's 250 words. |
| **Top 3 pain points, each with its action** | Three action ideas grounded in the themes | An LLM groups this week's complaints into specific problems ("Market price stops refreshing after the update"); code keeps groups of 3+ reviews, gives each review to one problem, takes the theme from its reviews and picks a verbatim quote. Each of the 3 actions answers one pain point. The dashboard links each count to exactly its reviews. | A theme is too broad to act on, and an action written from a theme's 5 clearest complaints can rest on very few reviews. A counted, checkable problem makes the action's basis visible. |
| **Overall level judged against the usual, not last week** | — | "Complaints are at their usual level" is written by code: this week's complaint share against the share over the previous 12 complete weeks, called above or below only beyond ~2 standard errors (about 7 points at 175 reviews). | Week-to-week moves of 3–5 points are mostly noise at this volume; a reader should never be told the mood changed when it didn't. |
| **One week of counts, judged against a 12-week baseline** | Analyse the last 8–12 weeks of reviews | Themes are still clustered over the 12-week window, so their names stay stable week to week. The pulse counts and ranks only the reported week's reviews, and compares each theme with its own average week. It's flagged as a spike at ≥1.5× that average and ≥10 complaints. A spiking theme always makes the top 3. A week only counts toward a baseline if its Play Store collection is complete (≥50 Play Store reviews). | Counted over 12 weeks, each new week is about 1/12 of the data. A sudden problem appears diluted and weeks late, and the note barely changes from Monday to Monday. The note's "114 complaints" also didn't match any week on the dashboard. The coverage rule came from testing: weeks where only the App Store feed reached back held 1–27 reviews instead of ~190, which made every theme look like a spike. An LLM that still described a rise the numbers didn't support is caught by a check and regenerated once. |
| **Up to 9 themes** | At most 5 | Up to 9, with the pulse still showing the top 3 | Matching each review to a theme surfaced about 9 real themes. A cap of 5 forced support, fees and performance complaints into catch-all buckets, hiding exactly what the pulse is meant to show. Kept deliberately (2026-12): the brief is a direction, not a spec, and 9 named product areas read better than 5 catch-alls. |
| **Quotes chosen for readability** | 3 verbatim quotes | Still verbatim, and checked against the source text. One per top theme, in that theme's main mood (a praise quote for a mostly-praised theme). Preferred: plain English, 12–45 words, no shouting, text-speak or redaction markers. | The longest review is rarely the clearest; a stakeholder should understand a quote without context. |
| **Drafts only, never send** | MCP server with a send-email tool | The send tool exists but is not registered. The server exposes draft and Docs tools only. | A leaked API key should not be able to send email as the account owner. A person reviews and sends. |
| **Hardened MCP server** | Deployed server | Bearer auth on every route, document and recipient allowlists, Streamable HTTP | The server holds a Google OAuth token. Anyone who reaches it can act as that account. |
| **Recoverable runs** | One-shot script | Checkpoint per stage, retry from the failed stage, publishing that can't post the same week twice, a daily token budget that defers rather than crashes | Weekly unattended runs fail in different places: rate limits, store feeds, the MCP host. A failed Monday run should resume, not duplicate. |
| **PII scrubbing** | No PII in artifacts | Names, account numbers, digit runs and handles are scrubbed before storage and before the LLM sees the text. Each run's scrub counts are recorded. | 2026-W50 scrubbed 132 names, 86 account numbers, 28 digit runs and 2 handles. |
| **Dashboard** | Optional | 5 pages, one question each: This week, Trends (with tested patterns and app versions), Problem tracker, Reviews, How it works. Read-only in public. | A one-page note answers "what this week". The dashboard answers "since when", "which release", "show me the reviews" and "are the problems we flagged going away". |

## 4. What broke, and what changed (2026-12)

The weekly Action failed 23 times in a row (July to December). Two causes were stacked:
1. **The MCP SDK released a new major version.** An unpinned `pip install` pulled `mcp` 2.x, which renamed the client function the publisher imports.
2. **Groq retired `llama-3.3-70b-versatile`.** This was hidden behind the first failure: every LLM call returned 404.

**Fixes:**
- CI installs exactly what `uv.lock` pins (`uv sync --frozen`), and a test asserts it.
- `mcp` is pinned below 2.
- The model comes from config (it had been hardcoded) and is now `openai/gpt-oss-120b`, with budget limits set to that model's free tier.
- A CI workflow runs the full test suite on every push.

**Later (2026-12-13): moved from Groq to Claude Sonnet 5.5.** Groq's free plan (8K tokens a minute, 200K a day) made the 27-week backfill take days, and its paid Developer tier was closed to new upgrades. Every LLM step now calls Claude Sonnet 5.5 (`llm_provider: anthropic`), with schema-constrained structured outputs, so malformed JSON can't happen. Groq stays available as `llm_provider: groq`. Each review's LLM label is cached per model, so switching models never mixes labels. Cost: about $1–3 for the backfill, then cents per week.

**Lesson:** a scheduled job with no alerting fails silently. Tests now run on every push, a failed Monday run emails the repository owner, and a missing week is visible as a gap in the dashboard's week picker.

**Tested patterns on Trends (2026-12-13).** The Trends page shows patterns across all comparable weeks only when they are beyond chance: complaint share in Indian market hours against other times (chi-square), the rating each theme's complaints cost (descriptive), themes whose complaints move together week to week (rank correlation of changes), and steady long-term change per theme (Kendall's trend test). Every theme or pair is tested, so p-values are Holm-corrected; "early signals" that pass only before correction are labelled as such. On the first 27 weeks: complaints are 46% of reviews in market hours against 36% otherwise (higher in 23 of 27 weeks); Trading Features complaints cost the most rating (0.18★); Account Statements and Customer Support complaints move together; no theme has a steady trend yet.

