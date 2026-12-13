# How good are the agent's labels?

The pulse rests on two kinds of labels the agent produces every week:

- **Themes.** Every review gets one of 9 themes (or Unthemed). The Trends page and the top-3 ranking are built on them.
- **Pain points.** This week's complaints are grouped into specific problems ("Withdrawals stuck for weeks"). The note's actions and quotes come from these groups.

This page measures both against hand-checked reviews.

## Result

| | Checked by a person (50) | All 150 (the person's 50 + Claude's marks on 100) |
|---|---|---|
| Theme right | **79%** (37 of 47 decided, 3 unsure) | **79%** (112 of 142); **82%** weighted by how common each theme is |
| Review belongs to its pain point | **13 of 13** | **95%** (52 of 55 decided) |

**Pain points are reliable. Themes are right about 4 times in 5**, so trend lines are good for direction but not for small differences between themes.

### By theme (all 150, 15 per theme)

| Theme | Right |
|---|---|
| Overall Satisfaction | 100% |
| App Performance | 100% |
| Fees And Charges | 93% |
| User Experience | 87% |
| Customer Support | 79% |
| Investment Experience | 79% |
| Account Statements | 67% |
| Unthemed | 64% |
| Payments & Withdrawals | 60% |
| Trading Features | 60% |

## Where it goes wrong

1. **"The app is broken" filed under the feature that broke.** "Orders are not placed, not even synced with the market" went to Trading Features, and failed payments went to Payments & Withdrawals. The real issue is App Performance (9 cases). This is why Trading Features and Payments look weaker than they are as topics.
2. **Short verdicts pulled into a topic by one word.** "very good stock app, easy to use" went to Trading Features, and "very good for financial support" to Customer Support. Both are Overall Satisfaction (3 cases, plus 4 such verdicts left Unthemed).
3. **Account Statements as a catch-all.** It collected withdrawal, fee, support and app-design complaints (4 cases).

**The cause** is the first labelling pass. It matches each review's words against keyword lists for each theme (TF-IDF similarity), so one strong word decides the theme. Only reviews that match nothing go to Claude.

**The keyword match knows when it's guessing.** Splitting its reviews by how far the best theme beat the runner-up:

| How clearly the best theme won | Right |
|---|---|
| Closest third | 69% |
| Middle third | 79% |
| Clearest third | 89% |

So sending the close calls to Claude is the obvious fix. See "Next" below.

## Method

- **Sample:** 150 reviews from 2026-W42 to W49 (the weeks the current pipeline produced), 15 per theme, drawn with a fixed seed (`scripts/eval_sample.py`). Small themes get the same scrutiny as big ones. Overall accuracy is reweighted by each theme's real share of reviews.
- **The person's check:** 50 of them (5 per theme) were marked by hand in `eval/human_marks_completed.xlsx`. For each review: is the agent's theme what it's mainly about (Yes / No / Unsure, and the right theme if not)? Where the agent put the review under a pain point, does it describe that problem?
- **Claude's check:** Claude Opus 5.5 marked all 150 with the same instructions and theme definitions (`scripts/eval_judge.py`). It's a different model from the pipeline's Claude Sonnet 5.5, so the agent doesn't grade its own labels. Where the person marked a review, the person's mark counts.
- **How far Claude's marks can be trusted:** it agreed with the person on 35 of 50 reviews, or 35 of 43 where neither said Unsure (81%). Claude is the stricter marker. In 6 cases the person accepted a topic theme for short praise ("no 1 app for investment"), where Claude wanted Overall Satisfaction. Treat the 150-review figures as supporting the person's 50, not replacing them.
- **Limits:**
  - One person and one judge model.
  - 5 to 15 reviews per theme, so per-theme figures are rough (±20 points).
  - Pain-point precision only checks that a review belongs to its group, not whether the agent missed a problem.

## Files

- `eval/sample.csv`: the 150 reviews with the agent's labels.
- `eval/human_marks.xlsx`: the blank marking sheet. `eval/human_marks_completed.xlsx`: the person's marks.
- `eval/claude_marks.json`: Claude's marks.
- `eval/results.json`: every score, the main confusions, and each review where Claude and the person disagreed.

Reproduce with `uv run python scripts/eval_sample.py`, then `cd scripts && uv run python eval_judge.py`. Claude's marks are cached; `--remark` asks again.

## Next

Send the keyword pass's close calls (the closest third) to Claude, with the theme definitions above and two rules: a feature that fails is App Performance, and a verdict with no specific topic is Overall Satisfaction. Re-score the same 150 reviews to measure the gain.
