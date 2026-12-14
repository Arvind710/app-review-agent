# Demo

Two cuts, recorded by the same script:

- **[Highlights](https://arvind710.github.io/app-review-agent/demo/highlights.mp4)** (59 s): the README thumbnail. What it is and who it helps, the weekly pulse in its Google Doc, then a click through to the dashboard: pain points, the reviews behind a count, a new problem, trends (complaints and rating, themes, a tested pattern, versions) and the problem tracker.
- **[Full tour](https://arvind710.github.io/app-review-agent/demo/full-tour.mp4)** (2:24): every page, for someone who will use the dashboard.

[![Watch the highlights](demo/poster.jpg)](https://arvind710.github.io/app-review-agent/demo/highlights.mp4)

## The full tour

What the project is and why it matters, then a walk through the dashboard with a cursor and numbered pop-ups. The file is [`demo/full-tour.mp4`](demo/full-tour.mp4).

| Part | Where | What the pop-ups explain |
|---|---|---|
| What it is, why it matters | Opening cards | The weekly pulse; about 200 reviews a week; how it was checked |
| How was this week? | This week: headline and numbers | The verdict is against the last 12 weeks; the grey "usually" note; the ⓘ tooltips |
| What to fix | Top 3 pain points | A specific problem, counted, with a verbatim quote and a next step |
| Can I trust it? | Read these reviews → Reviews | Exactly the reviews behind a count; filters for browsing everything |
| What's new | Week picker → 26 Oct–1 Nov | A problem absent from the previous 4 weeks leads the pulse; what users praise and ask about |
| Over time | Trends | Complaints against their usual level; which themes moved; shares not counts; picks stay when switching views |
| Patterns | What the numbers say | Market hours; which complaints cost the most stars; only results that pass a significance test |
| Releases | App versions | Each version in real use compared on complaints |
| Follow-up | Problem tracker | Flagged problems against the 4 weeks before they were flagged; "needs attention" |
| Delivery | The pulse Doc | Added every Monday and emailed, linking back to the dashboard |

## Re-recording

The videos are recorded by a script, so it can be redone after the dashboard changes.

```bash
# 1. Serve the dashboard on the public snapshot
DASHBOARD_DB=data/dashboard_snapshot.db uv run streamlit run dashboard/app.py --server.port 8501

# 2. Record: docs/demo/highlights.mp4 (+ poster.jpg) and docs/demo/full-tour.mp4
uv run --with playwright==1.49.1 playwright install chromium   # once
uv run --with playwright==1.49.1 --with numpy python scripts/demo/record_demo.py --cut highlights
uv run --with playwright==1.49.1 --with numpy python scripts/demo/record_demo.py --cut full
```

`scripts/demo/record_demo.py` drives Chromium through the dashboard and the public pulse Doc, places each pop-up beside the element it explains, covers each page load with a marker colour and cuts those frames, then encodes the result with ffmpeg. Change the stories in `story_highlights()` and `story_full()`; the pop-up text sits next to the step that shows it.

## Showing it live (5 minutes)

1. **This week** for 23–29 Nov 2026: read the headline, then the top pain point, then "Read these 10 reviews →".
2. **Pick 26 Oct–1 Nov** in the sidebar: the headline says "New this week: exit and sell orders fail…". That is the agent spotting a problem absent from the previous 4 weeks.
3. **Trends**: the themes chart, then "What the numbers say" and its "How these are tested" note.
4. **Problem tracker**: the two problems marked "Needs attention".
5. **The pulse Doc**, then [eval.md](eval.md): themes 79% and pain points 95% right on hand-checked reviews, and where it goes wrong.
