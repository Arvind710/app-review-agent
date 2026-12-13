# Demo

[![Watch the demo](demo/poster.jpg)](https://arvind710.github.io/app-review-agent/demo/demo.mp4)

A short guided tour of the dashboard and the weekly pulse. The file is [`demo/demo.mp4`](demo/demo.mp4).

## Re-recording

The video is recorded by a script, so it can be redone after the dashboard changes.

```bash
# 1. Serve the dashboard on the public snapshot
DASHBOARD_DB=data/dashboard_snapshot.db uv run streamlit run dashboard/app.py --server.port 8501

# 2. Record: writes docs/demo/demo.mp4 and docs/demo/poster.jpg
uv run --with playwright==1.49.1 playwright install chromium   # once
uv run --with playwright==1.49.1 python scripts/demo/record_demo.py --week 2026-W48
```

`scripts/demo/record_demo.py` drives Chromium through the dashboard and the public pulse Doc, places each pop-up beside the element it explains, cuts out page loads and encodes the result with ffmpeg. Change the story in `story()`; the pop-up text sits next to the step that shows it.

## Showing it live (5 minutes)

1. **This week** for 23–29 Nov 2026: read the headline, then the top pain point, then "Read these 10 reviews →".
2. **Pick 26 Oct–1 Nov** in the sidebar: the headline says "New this week: exit and sell orders fail…". That is the agent spotting a problem absent from the previous 4 weeks.
3. **Trends**: the themes chart, then "What the numbers say" and its "How these are tested" note.
4. **Problem tracker**: the two problems marked "Needs attention".
5. **The pulse Doc**, then [eval.md](eval.md): themes 79% and pain points 95% right on hand-checked reviews, and where it goes wrong.
