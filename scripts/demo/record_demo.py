"""Record the under-a-minute product demo: the dashboard, driven by a browser,
with numbered pop-ups explaining each feature from a PM's point of view.

    # 1. Serve the dashboard on the public snapshot
    DASHBOARD_DB=data/dashboard_snapshot.db uv run streamlit run dashboard/app.py --server.port 8501
    # 2. Record (writes docs/demo/demo.mp4 and docs/demo/poster.jpg)
    uv run --with playwright==1.49.1 python scripts/demo/record_demo.py --week 2026-W48

Needs ffmpeg and a Playwright Chromium (`uv run --with playwright==1.49.1 playwright install chromium`).
"""
import argparse
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "demo"
DOC_URL = "https://docs.google.com/document/d/19_GAxeHcMSgWSvopYUb6wqC1Ni5jALdL_s3N5rPJSQo/edit"
W, H = 1440, 900
TOTAL = 8

# Injected into every page: hides Streamlit's chrome and defines the pop-up helpers.
HELPERS = """
(() => {
  const css = `
    [data-testid="stToolbar"],[data-testid="stStatusWidget"],[data-testid="stDecoration"],
    [data-testid="stHeader"] {visibility:hidden!important}
    #demo-ring {position:fixed;z-index:2147483645;border:2.5px solid #2383E2;border-radius:10px;
      box-shadow:0 0 0 6px rgba(35,131,226,.15);pointer-events:none;transition:all .35s ease;opacity:0}
    #demo-pop {position:fixed;z-index:2147483646;width:380px;background:#fff;border-radius:12px;
      box-shadow:0 12px 40px rgba(15,15,15,.18),0 0 0 1px rgba(15,15,15,.06);padding:16px 18px;
      font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;
      opacity:0;transform:translateY(6px);transition:opacity .3s ease,transform .3s ease;pointer-events:none}
    #demo-pop.on,#demo-ring.on {opacity:1;transform:none}
    #demo-pop .k {font-size:12px;color:#787774;letter-spacing:.02em;margin-bottom:6px}
    #demo-pop .t {font-size:17px;font-weight:650;color:#37352F;line-height:1.3;margin-bottom:6px}
    #demo-pop .b {font-size:14px;color:#55534E;line-height:1.45}
    #demo-card {position:fixed;inset:0;z-index:2147483647;background:#fff;display:flex;flex-direction:column;
      align-items:center;justify-content:center;text-align:center;opacity:0;transition:opacity .5s ease;
      font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;color:#37352F;pointer-events:none}
    #demo-card.on {opacity:1}
    #demo-card h1 {font-size:44px;font-weight:700;margin:0 0 14px}
    #demo-card p {font-size:20px;color:#55534E;margin:6px 0;max-width:900px;line-height:1.45}
    #demo-card .s {font-size:16px;color:#787774;margin-top:26px}`;
  const install = () => {
    if (!document.head || document.getElementById('demo-style')) return;
    const s = document.createElement('style'); s.id = 'demo-style'; s.textContent = css;
    document.head.appendChild(s);
  };
  document.addEventListener('DOMContentLoaded', install); install();
  const mk = (tag, cls, text) => { const n = document.createElement(tag);
    if (cls) n.className = cls; n.textContent = text; return n; };
  const el = (id) => document.getElementById(id) || (() => {
    const d = document.createElement('div'); d.id = id; document.body.appendChild(d); return d; })();
  window.demoShow = (box, step, kicker, title, body) => {
    install();
    const ring = el('demo-ring'), pop = el('demo-pop'), pad = 8;
    Object.assign(ring.style, {left: (box.x - pad) + 'px', top: (box.y - pad) + 'px',
      width: (box.width + 2 * pad) + 'px', height: (box.height + 2 * pad) + 'px'});
    pop.replaceChildren(mk('div', 'k', `${step} / ${window.demoTotal} · ${kicker}`),
                        mk('div', 't', title), mk('div', 'b', body));
    pop.classList.remove('on'); ring.classList.add('on');
    const pw = 380, ph = pop.offsetHeight || 150, vw = innerWidth, vh = innerHeight;
    let left = box.x + box.width + 24, top = box.y;               // right of the target
    if (left + pw > vw - 16) { left = Math.min(Math.max(16, box.x), vw - pw - 16);  // else below / above
      top = box.y + box.height + 24 > vh - ph - 16 ? box.y - ph - 24 : box.y + box.height + 24; }
    pop.style.left = left + 'px'; pop.style.top = Math.max(16, Math.min(top, vh - ph - 16)) + 'px';
    requestAnimationFrame(() => pop.classList.add('on'));
  };
  window.demoHide = () => ['demo-ring', 'demo-pop'].forEach(i => {
    const d = document.getElementById(i); if (d) d.classList.remove('on'); });
  window.demoCard = (title, lines, small) => { install(); const c = el('demo-card');
    c.replaceChildren(mk('h1', '', title), ...lines.map(l => mk('p', '', l)), mk('div', 's', small));
    // Host pages (Google Docs) restyle plain elements: pin the card's look inline
    c.style.setProperty('background', '#ffffff', 'important');
    c.style.setProperty('backdrop-filter', 'none', 'important');
    requestAnimationFrame(() => c.classList.add('on')); };
  window.demoCardOff = () => { const c = document.getElementById('demo-card'); if (c) c.classList.remove('on'); };
})();
"""


class Demo:
    def __init__(self, page):
        self.page = page
        self.marks = []

    def mark(self, label):
        self.marks.append((label, time.monotonic()))

    def cut(self):
        """Start a stretch (page loads) that is left out of the video."""
        self.mark("cut")

    def resume(self):
        self.mark("resume")

    def wait(self, s):
        self.page.wait_for_timeout(int(s * 1000))

    def scroll_to(self, locator, block="center"):
        locator.evaluate(f"e => e.scrollIntoView({{behavior: 'smooth', block: '{block}'}})")
        self.wait(1.0)

    def show(self, locator, step, kicker, title, body, hold):
        box = locator.bounding_box()
        self.page.evaluate("([b, s, k, t, d]) => demoShow(b, s, k, t, d)", [box, step, kicker, title, body])
        self.wait(hold)
        self.page.evaluate("demoHide()")
        self.wait(0.35)

    def ready(self, text):
        self.page.get_by_text(text, exact=False).first.wait_for(timeout=60_000)
        self.page.evaluate("demoTotal = %d" % TOTAL)
        self.wait(1.2)


def card(page, lines, small):
    page.evaluate("([l, s]) => demoCard('📊 App Review Pulse', l, s)", [lines, small])


def story(d: Demo, base: str, week: str):
    p = d.page
    p.goto(f"{base}/?week={week}")
    d.ready("Top 3 pain points")

    # Title card: the video starts once it is fully shown, so its first frame
    # (what a visitor sees before pressing play) is the card, not a loading page
    card(p, ["Every Monday, an AI agent reads a week of Groww's App Store and Play Store reviews "
             "and tells the product team what changed, what hurts, and what to do next."],
         "A one-minute tour · built by a PM, for PMs")
    d.wait(1.2)
    d.mark("start")
    d.wait(3.4)
    p.evaluate("demoCardOff()")
    d.wait(0.6)

    d.show(p.locator("[data-testid='stSidebar']").get_by_text("App Review Pulse").first.locator("xpath=.."),
           1, "Start of the week", "One page, ready before stand-up",
           "~200 new reviews a week, read so the team doesn't have to. Pick any past week to compare.", 4.0)

    headline = p.locator("[data-testid='stMain'] h3").first
    d.show(headline, 2, "The verdict", "Is this week worse than usual?",
           "Judged against the last 12 weeks, not last week's noise. Here: a normal week, "
           "but payment complaints spiked.", 5.0)

    section = p.get_by_text("Top 3 pain points", exact=True).first
    d.scroll_to(section, "start")
    first = p.locator("[data-testid='stMain'] [data-testid='stVerticalBlockBorderWrapper'], "
                      "[data-testid='stMain'] [data-testid='stVerticalBlock'] > div").filter(
        has_text="Next step:").first
    d.show(first, 3, "What to fix", "Specific problems, not vague themes",
           "Complaints grouped into problems, counted, with a real quote and a next step.", 4.6)

    btn = p.get_by_role("button", name="Read these").first
    d.show(btn, 4, "The evidence", "Every number opens its reviews",
           "One click to the exact reviews behind a claim. Names and account numbers are scrubbed.", 3.4)
    btn.click()
    d.cut()
    p.get_by_role("heading", name="Reviews", exact=True).wait_for(timeout=30_000)
    d.wait(0.8)
    d.resume()
    d.wait(2.2)

    # Trends
    p.locator("[data-testid='stSidebar']").get_by_text("Trends", exact=True).click()
    d.cut()
    themes = p.get_by_role("heading", name="Themes over time")
    themes.wait_for(timeout=30_000)
    d.wait(1.5)
    themes.evaluate("e => e.scrollIntoView({block: 'start'})")
    d.wait(1.0)
    d.resume()
    chart = themes.locator("xpath=following::*[@data-testid='stPlotlyChart'][1]")
    d.show(chart, 5, "What's moving", "Which themes are rising?",
           "Opens on the themes that rose, fell or spiked the most, as a share of reviews.", 4.4)

    numbers = p.get_by_role("heading", name="What the numbers say")
    d.scroll_to(numbers, "start")
    finding = p.get_by_text("Complaints are higher while", exact=False).first.locator(
        "xpath=ancestor::*[@data-testid='stMarkdownContainer'][1]")
    d.show(finding, 6, "Patterns, tested", "Complaints peak in market hours",
           "46% of reviews in trading hours are complaints, against 36% otherwise. "
           "Only patterns that pass a significance test are shown.", 5.0)

    # Problem tracker
    p.locator("[data-testid='stSidebar']").get_by_text("Problem tracker", exact=True).click()
    d.cut()
    head = p.get_by_text("the pulse flagged", exact=False).first
    head.wait_for(timeout=30_000)
    d.wait(1.0)
    d.resume()
    d.show(head, 7, "Did it work?", "Are the problems we flagged going away?",
           "Each flagged problem, tracked since it was first flagged: improving, unchanged or getting worse.", 4.6)

    # The Doc
    d.cut()
    p.goto(DOC_URL)
    p.wait_for_timeout(6000)
    d.resume()
    p.evaluate("demoTotal = %d" % TOTAL)
    page_box = p.locator(".kix-page-paginated").first.bounding_box() or {"x": 360, "y": 160, "width": 680}
    box = {"x": page_box["x"], "y": max(page_box["y"], 110), "width": page_box["width"], "height": 380}
    p.evaluate("([b, s, k, t, d]) => demoShow(b, s, k, t, d)",
               [box, 8, "Delivered", "Lands where the team already works",
                "The same pulse goes to a Google Doc and a Gmail draft through an MCP server. "
                "Drafts only: a person reviews and sends."])
    d.wait(4.6)
    p.evaluate("demoHide()")

    card(p, ["Themes right 79% and pain points 95% of the time on hand-checked reviews.",
             "Runs itself every Monday, for a few cents a week."],
         "github.com/Arvind710/app-review-agent")
    d.wait(4.0)
    d.mark("end")


def make_poster(mp4: Path, at: float):
    """README thumbnail: a frame from the tour with a play button and its length."""
    from PIL import Image, ImageDraw, ImageFont
    frame = OUT / "_frame.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at}", "-i", str(mp4), "-frames:v", "1",
                    str(frame)], check=True)
    seconds = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                    "csv=p=0", str(mp4)], capture_output=True, text=True, check=True).stdout)
    img = Image.open(frame).convert("RGBA")
    shade = Image.new("RGBA", img.size, (15, 15, 15, 70))
    img = Image.alpha_composite(img, shade)
    d = ImageDraw.Draw(img)
    cx, cy, r = img.width // 2, img.height // 2, 62
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, 240))
    d.polygon([(cx - 20, cy - 30), (cx - 20, cy + 30), (cx + 32, cy)], fill=(35, 131, 226, 255))
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 30)
    except OSError:
        font = ImageFont.load_default()
    label = f"Watch the {round(seconds)}-second demo"
    w = d.textlength(label, font=font)
    pad = 16
    box = [cx - w / 2 - pad, cy + r + 24, cx + w / 2 + pad, cy + r + 24 + 30 + 2 * pad - 6]
    d.rounded_rectangle(box, radius=10, fill=(255, 255, 255, 240))
    d.text((cx - w / 2, cy + r + 24 + pad - 3), label, font=font, fill=(55, 53, 47, 255))
    img.convert("RGB").resize((img.width * 2 // 3, img.height * 2 // 3), Image.LANCZOS).save(
        OUT / "poster.jpg", quality=88)
    frame.unlink()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default="2026-W48")
    ap.add_argument("--base", default="http://localhost:8501")
    ap.add_argument("--poster-at", type=float, default=13.0, help="Second of the video used for the thumbnail")
    ap.add_argument("--poster-only", action="store_true", help="Only remake the thumbnail from docs/demo/demo.mp4")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.poster_only:
        make_poster(OUT / "demo.mp4", at=args.poster_at)
        return
    tmp = Path(tempfile.mkdtemp())
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=1,
                                  record_video_dir=str(tmp), record_video_size={"width": W, "height": H},
                                  locale="en-GB")
        ctx.add_init_script(HELPERS)
        page = ctx.new_page()
        t0 = time.monotonic()
        d = Demo(page)
        story(d, args.base, args.week)
        video = page.video.path()
        ctx.close()
        browser.close()
    # Keep start..end, minus every cut..resume stretch (page loads)
    marks = [(label, at - t0) for label, at in d.marks]
    keep, open_at = [], None
    for label, at in marks:
        if label in ("start", "resume"):
            open_at = at
        elif label == "cut" and open_at is not None:
            keep.append((open_at, at))
            open_at = None
        elif label == "end" and open_at is not None:
            # Run to the end of the file: on heavy pages the recorder lags the
            # wall clock by a few seconds, so trimming at "end" cut the last card.
            keep.append((open_at, 10_000))
    print(f"{len(keep)} parts")
    expr = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in keep)
    mp4 = OUT / "demo.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video,
                    "-vf", f"select='{expr}',setpts=N/FRAME_RATE/TB,fps=30,format=yuv420p",
                    "-c:v", "libx264", "-preset", "slow", "-crf", "22",
                    "-movflags", "+faststart", "-an", str(mp4)], check=True)
    make_poster(mp4, at=args.poster_at)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"wrote {mp4} and poster.jpg")


if __name__ == "__main__":
    main()
