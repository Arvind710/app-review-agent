"""Build the evaluation sample: is each review's theme right, and does each review
the agent put under a pain point actually describe that problem?

    uv run python scripts/eval_sample.py

Reads the public dashboard snapshot (data/dashboard_snapshot.db), takes the
reviews of 2026-W42..W49 (the weeks the current pipeline produced) and draws a
fixed-seed sample stratified by theme: 15 reviews from each theme, so a small
theme gets as careful a check as a big one (overall accuracy is reweighted by
each theme's real share when scored). Writes:

  eval/sample.csv       all 150 reviews with the agent's labels
  eval/human_marks.xlsx 50 of them (5 per theme) for a person to mark
"""
import csv
import json
import random
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "dashboard_snapshot.db"
OUT = ROOT / "eval"
WEEKS = (("2026-W42", "2026-W49"))
PER_THEME, HUMAN_PER_THEME, SEED = 15, 5, 20261214

THEMES = {
    "Trading Features": "Buying and selling: orders, intraday, F&O, charts, stop-loss, IPOs, exiting positions.",
    "Investment Experience": "Investing for the long term: mutual funds, SIPs, portfolio, returns, gold, bonds.",
    "Fees And Charges": "Brokerage, DP/AMC and other charges, deductions, hidden or high fees.",
    "Customer Support": "Contacting Groww: response time, chatbot, calls, tickets, whether issues get resolved.",
    "App Performance": "Speed and reliability: lag, crashes, freezing, loading, errors, server down.",
    "User Experience": "The interface: design, ease of use, navigation, features being easy to find, language.",
    "Payments & Withdrawals": "Money in and out: adding money, withdrawals, UPI, bank transfers, refunds.",
    "Account Statements": "The account itself: statements and reports, account details, linked or family accounts, "
                          "changes and closure.",
    "Overall Satisfaction": "A general verdict with no specific topic: \"great app\", \"worst app ever\".",
    "Unthemed": "Too vague, mixed or unclear for any theme.",
}


def load(conn):
    lo, hi = WEEKS
    reviews = {r[0]: r for r in conn.execute(
        """SELECT r.review_id, r.iso_week, r.rating, r.text, t.label FROM reviews r
           JOIN v_theme_week t ON t.review_id = r.review_id
           WHERE r.iso_week BETWEEN ? AND ? AND r.text IS NOT NULL AND TRIM(r.text) != ''""", (lo, hi))}
    pains = {}  # review_id -> pain point problem
    for (content,) in conn.execute(
            """SELECT a.content FROM v_canonical_run cr JOIN artifacts a
               ON a.artifact_id = 'pains_' || cr.run_id WHERE cr.iso_week BETWEEN ? AND ?""", (lo, hi)):
        for p in json.loads(content or "[]"):
            for rid in p.get("review_ids", []):
                pains[rid] = p["problem"]
    return reviews, pains


def sample(reviews, pains):
    rng = random.Random(SEED)
    by_theme = defaultdict(list)
    for rid in sorted(reviews):
        by_theme[reviews[rid][4]].append(rid)
    rows = []
    for theme in THEMES:
        ids = by_theme.get(theme, [])
        # Reviews under a pain point first get a fair chance to appear, so the
        # pain-point check has enough rows: half of each theme's draw, if available
        in_pain = [r for r in ids if r in pains]
        pick = rng.sample(in_pain, min(len(in_pain), PER_THEME // 2))
        rest = [r for r in ids if r not in pick]
        pick += rng.sample(rest, min(len(rest), PER_THEME - len(pick)))
        rng.shuffle(pick)
        for i, rid in enumerate(pick):
            _, week, rating, text, label = reviews[rid]
            rows.append({"review_id": rid, "week": week, "stars": rating, "review": text.strip(),
                         "agent_theme": label, "agent_pain_point": pains.get(rid, ""),
                         "for_human": i < HUMAN_PER_THEME})
    rng.shuffle(rows)
    return rows


def write_csv(rows):
    OUT.mkdir(exist_ok=True)
    with open(OUT / "sample.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def write_xlsx(rows):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Mark these"
    head = ["#", "Stars", "Review", "Agent's theme", "Theme right?", "If not, the right theme",
            "Agent's pain point", "Describes this pain point?", "Notes", "review_id"]
    ws.append(head)
    mine = [r for r in rows if r["for_human"]]
    for i, r in enumerate(mine, 1):
        ws.append([i, r["stars"], r["review"], r["agent_theme"], "", "",
                   r["agent_pain_point"] or "(none)", "" if r["agent_pain_point"] else "n/a", "", r["review_id"]])

    yes_no = DataValidation(type="list", formula1='"Yes,No,Unsure"', allow_blank=True)
    themes = DataValidation(type="list", formula1=f"'How to mark'!$A$12:$A${11 + len(THEMES) + 1}",
                            allow_blank=True)
    pain = DataValidation(type="list", formula1='"Yes,No,Unsure,n/a"', allow_blank=True)
    for dv in (yes_no, themes, pain):
        ws.add_data_validation(dv)
    n = len(mine) + 1
    yes_no.add(f"E2:E{n}")
    themes.add(f"F2:F{n}")
    pain.add(f"H2:H{n}")

    widths = [4, 6, 70, 20, 12, 22, 32, 14, 24, 12]
    for col, wdt in zip("ABCDEFGHIJ", widths):
        ws.column_dimensions[col].width = wdt
    fill = PatternFill("solid", fgColor="FFF4CC")
    for row in ws.iter_rows(min_row=1, max_row=n):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        if row[0].row > 1:
            for idx in (4, 5, 7, 8):
                row[idx].fill = fill
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.freeze_panes = "C2"
    ws.column_dimensions["J"].hidden = True

    guide = wb.create_sheet("How to mark")
    lines = [
        "How to mark (about 30-40 minutes)",
        "",
        "Fill the yellow columns on the first sheet. Judge each review on its own words.",
        "Theme right?  Yes if the agent's theme is what the review is mainly about. No if another theme fits",
        "   clearly better (then pick it in the next column). Unsure if it's genuinely a toss-up.",
        "Describes this pain point?  Only where the agent put the review under a pain point: Yes if the",
        "   review describes that specific problem, No if it doesn't.",
        "A review can touch several topics: judge the main one. Reviews in Hindi or Hinglish count too.",
        "Notes are optional; use them for anything odd.",
        "",
        "Themes",
    ]
    for line in lines:
        guide.append([line])
    for theme, desc in THEMES.items():
        guide.append([theme, desc])
    guide.append(["No theme fits", "None of the themes describes it."])
    guide.column_dimensions["A"].width = 26
    guide.column_dimensions["B"].width = 100
    guide["A1"].font = Font(bold=True, size=13)
    guide["A11"].font = Font(bold=True)
    wb.save(OUT / "human_marks.xlsx")


def main():
    conn = sqlite3.connect(DB)
    reviews, pains = load(conn)
    rows = sample(reviews, pains)
    write_csv(rows)
    write_xlsx(rows)
    mine = [r for r in rows if r["for_human"]]
    print(f"{len(rows)} reviews sampled ({len(mine)} for a person), "
          f"{sum(bool(r['agent_pain_point']) for r in rows)} under a pain point "
          f"({sum(bool(r['agent_pain_point']) for r in mine)} in the person's 50)")


if __name__ == "__main__":
    main()
