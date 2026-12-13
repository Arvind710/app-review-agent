"""Have Claude mark the 150 sampled reviews the same way a person did, then
score the agent and how far Claude's marks agree with the person's.

    uv run python scripts/eval_judge.py            # marks (cached) + scores
    uv run python scripts/eval_judge.py --remark   # ask Claude again

Claude gets the same instructions and theme definitions as the person's sheet,
sees the agent's theme and pain point, and answers the same two questions.
Its marks are cached in eval/claude_marks.json; the scores go to eval/results.json.
The judge is Claude Opus 5.5, a different model from the pipeline's Sonnet,
so the agent isn't grading its own labels.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import List, Literal, Optional

import anthropic
from dotenv import load_dotenv
from pydantic import BaseModel

from eval_sample import THEMES

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "eval"
MODEL = "claude-opus-5-5"
BATCH = 10

SYSTEM = """You check the work of an agent that sorts app reviews of Groww (an Indian stock trading and investing
app) into themes and groups complaints into specific problems. For each review you answer two questions:

1. theme_right: is the agent's theme what the review is MAINLY about? "Yes"; "No" if another theme clearly fits
   better (then give it as right_theme, or "No theme fits"); "Unsure" if it is genuinely a toss-up or you can't
   read the review. A review can touch several topics: judge the main one.
2. pain_point_right: only where the agent put the review under a pain point: "Yes" if the review describes that
   specific problem, "No" if not. Use "n/a" when there is no pain point.

Reviews in Hindi, Hinglish or other Indian languages count. Themes:
""" + "\n".join(f"- {t}: {d}" for t, d in THEMES.items()) + "\n- No theme fits: None of the themes describes it."


class Mark(BaseModel):
    n: int
    theme_right: Literal["Yes", "No", "Unsure"]
    right_theme: Optional[str]
    pain_point_right: Literal["Yes", "No", "Unsure", "n/a"]


class Marks(BaseModel):
    marks: List[Mark]


def ask(client, rows):
    items = "\n\n".join(
        f"[{i}] {r['stars']}★ review: {r['review']}\nAgent's theme: {r['agent_theme']}\n"
        f"Agent's pain point: {r['agent_pain_point'] or '(none)'}" for i, r in enumerate(rows))
    resp = client.beta.messages.parse(
        model=MODEL, max_tokens=8000, system=SYSTEM,
        messages=[{"role": "user", "content": f"Mark each review; n is its number in brackets.\n\n{items}"}],
        output_format=Marks, output_config={"effort": "medium"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    if resp.stop_reason != "end_turn" or resp.parsed_output is None:
        raise RuntimeError(f"Unexpected stop: {resp.stop_reason}")
    by_n = {m.n: m for m in resp.parsed_output.marks}
    if sorted(by_n) != list(range(len(rows))):
        raise RuntimeError("Claude skipped or repeated a review")
    return [by_n[i].model_dump() for i in range(len(rows))], resp.usage


def claude_marks(rows, remark):
    path = EVAL / "claude_marks.json"
    if path.exists() and not remark:
        return json.loads(path.read_text())
    load_dotenv(ROOT / ".env")
    client = anthropic.Anthropic(max_retries=5)
    out, tokens = {}, 0
    for s in range(0, len(rows), BATCH):
        chunk = rows[s:s + BATCH]
        marks, usage = ask(client, chunk)
        tokens += usage.input_tokens + usage.output_tokens
        for r, m in zip(chunk, marks):
            out[r["review_id"]] = m
        print(f"marked {min(s + BATCH, len(rows))}/{len(rows)}")
    print(f"{tokens} tokens")
    path.write_text(json.dumps(out, indent=1))
    return out


def human_marks():
    from openpyxl import load_workbook
    files = sorted(EVAL.glob("[Hh]uman_marks*.xlsx"))
    out = {}
    for f in files:  # a later file overrides an earlier one
        ws = load_workbook(f, data_only=True)["Mark these"]
        for r in ws.iter_rows(min_row=2, values_only=True):
            if r[9] and r[4]:
                out[r[9]] = {"theme_right": r[4], "right_theme": r[5],
                             "pain_point_right": r[7] if r[6] != "(none)" else "n/a"}
    return out


def share(marks, key="theme_right"):
    c = Counter(m[key] for m in marks)
    decided = c["Yes"] + c["No"]
    return {"yes": c["Yes"], "no": c["No"], "unsure": c["Unsure"],
            "accuracy": round(c["Yes"] / decided, 3) if decided else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--remark", action="store_true")
    args = ap.parse_args()
    rows = list(csv.DictReader(open(EVAL / "sample.csv")))
    claude = claude_marks(rows, args.remark)
    human = human_marks()

    # 1. Does Claude agree with the person?
    both = [rid for rid in human if rid in claude]
    agree = sum(human[r]["theme_right"] == claude[r]["theme_right"] for r in both)
    decided = [r for r in both if "Unsure" not in (human[r]["theme_right"], claude[r]["theme_right"])]
    agree_decided = sum(human[r]["theme_right"] == claude[r]["theme_right"] for r in decided)
    disagreements = [{"review": next(x["review"] for x in rows if x["review_id"] == r)[:160],
                      "agent_theme": next(x["agent_theme"] for x in rows if x["review_id"] == r),
                      "person": human[r]["theme_right"], "claude": claude[r]["theme_right"],
                      "claude_theme": claude[r]["right_theme"]}
                     for r in both if human[r]["theme_right"] != claude[r]["theme_right"]]

    # 2. Score the agent: the person's mark where there is one, else Claude's
    final = {r["review_id"]: human.get(r["review_id"]) or claude[r["review_id"]] for r in rows}
    by_theme = defaultdict(list)
    for r in rows:
        by_theme[r["agent_theme"]].append(final[r["review_id"]])
    per_theme = {t: share(m) for t, m in by_theme.items()}

    # Overall accuracy weighted by each theme's real share of W42-W49 reviews
    import sqlite3
    conn = sqlite3.connect(ROOT / "data" / "dashboard_snapshot.db")
    sizes = dict(conn.execute(
        """SELECT t.label, COUNT(*) FROM v_theme_week t JOIN reviews r ON r.review_id = t.review_id
           WHERE r.iso_week BETWEEN '2026-W42' AND '2026-W49' GROUP BY 1"""))
    total = sum(sizes.get(t, 0) for t in per_theme)
    weighted = sum(per_theme[t]["accuracy"] * sizes.get(t, 0) for t in per_theme
                   if per_theme[t]["accuracy"] is not None) / total

    pain = [final[r["review_id"]] for r in rows if r["agent_pain_point"]]
    confusions = Counter((r["agent_theme"], final[r["review_id"]]["right_theme"]) for r in rows
                         if final[r["review_id"]]["theme_right"] == "No")
    results = {
        "sample": len(rows), "marked_by_person": len(both),
        "judge_agreement": {"all": f"{agree}/{len(both)}",
                            "where_both_decided": f"{agree_decided}/{len(decided)}"},
        "theme_accuracy_weighted": round(weighted, 3),
        "theme_accuracy_unweighted": share(list(final.values())),
        "theme_accuracy_by_theme": dict(sorted(per_theme.items(), key=lambda kv: kv[1]["accuracy"] or 0)),
        "pain_point_precision": share(pain, "pain_point_right"),
        "top_confusions": [{"agent": a, "should_be": b, "n": n} for (a, b), n in confusions.most_common(8)],
        "judge_disagreements": disagreements,
    }
    (EVAL / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in results.items() if k != "judge_disagreements"}, indent=1))
    print(f"{len(disagreements)} disagreements with the person (in eval/results.json)")


if __name__ == "__main__":
    main()
