"""Record the one-minute demo: the pulse Doc, then a guided walk through the
dashboard, driven by a browser, with a visible cursor and numbered pop-ups.

    # 1. Serve the dashboard on the public snapshot
    DASHBOARD_DB=data/dashboard_snapshot.db uv run streamlit run dashboard/app.py --server.port 8501
    # 2. Record (writes docs/demo/demo.mp4 and docs/demo/poster.jpg)
    uv run --with playwright==1.49.1 --with numpy python scripts/demo/record_demo.py

Needs ffmpeg and a Playwright Chromium (`uv run --with playwright==1.49.1 playwright install chromium`).
"""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "demo"
DOC_URL = "https://docs.google.com/document/d/19_GAxeHcMSgWSvopYUb6wqC1Ni5jALdL_s3N5rPJSQo/edit"
W, H = 1440, 900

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
    #demo-card .s {font-size:16px;color:#787774;margin-top:26px}
    #demo-cursor {position:fixed;z-index:2147483647;width:20px;height:20px;margin:-10px 0 0 -10px;border-radius:50%;
      background:rgba(30,30,30,.78);border:2px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,.35);pointer-events:none;
      transition:left .7s cubic-bezier(.4,0,.2,1),top .7s cubic-bezier(.4,0,.2,1),transform .15s ease}
    #demo-cursor.down {transform:scale(.75)}
    .demo-ripple {position:fixed;z-index:2147483646;width:44px;height:44px;margin:-22px 0 0 -22px;border-radius:50%;
      border:2px solid #2383E2;pointer-events:none;animation:demoRipple .6s ease-out forwards}
    @keyframes demoRipple {from {transform:scale(.3);opacity:1} to {transform:scale(1.4);opacity:0}}`;
  const install = () => {
    if (!document.head || document.getElementById('demo-style')) return;
    const s = document.createElement('style'); s.id = 'demo-style'; s.textContent = css;
    document.head.appendChild(s);
  };
  document.addEventListener('DOMContentLoaded', install); install();
  // Page loads are covered by a solid marker colour, and those frames are cut
  // afterwards. window.name survives navigation, so a new page starts covered.
  const cover = () => { if (!document.documentElement) { setTimeout(cover, 0); return; }
    if (document.getElementById('demo-cut')) return;
    const c = document.createElement('div'); c.id = 'demo-cut';
    c.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:#FF00FF;pointer-events:none';
    document.documentElement.appendChild(c); };
  if (window.name === 'demo-cut') cover();
  window.demoCutOn = () => { window.name = 'demo-cut'; cover(); };
  window.demoFade = (from, to, ms) => { let f = document.getElementById('demo-fade');
    if (!f) { f = document.createElement('div'); f.id = 'demo-fade'; document.documentElement.appendChild(f); }
    f.style.cssText = 'position:fixed;inset:0;z-index:2147483646;background:#fff;pointer-events:none;opacity:' + from;
    f.offsetHeight; f.style.transition = 'opacity ' + ms + 'ms ease'; f.style.opacity = to; };
  window.demoCutOff = () => { window.name = ''; const c = document.getElementById('demo-cut'); if (c) c.remove(); };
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
  window.demoCursor = (x, y, instant) => { install(); const c = el('demo-cursor');
    if (instant) { c.style.transition = 'none'; }
    c.style.left = x + 'px'; c.style.top = y + 'px';
    if (instant) { c.offsetHeight; c.style.transition = ''; } };
  window.demoClick = (x, y) => { const c = el('demo-cursor'); c.classList.add('down');
    const r = document.createElement('div'); r.className = 'demo-ripple'; r.style.left = x + 'px'; r.style.top = y + 'px';
    document.body.appendChild(r); setTimeout(() => { c.classList.remove('down'); r.remove(); }, 600); };
  window.demoCardOff = () => { const c = document.getElementById('demo-card'); if (c) c.classList.remove('on'); };
})();
"""


class Demo:
    def __init__(self, page):
        self.page = page
        self.step = 0
        self.total = 0
        self.xy = (W // 2, H // 2)

    def cut(self):
        """Cover the screen (and any page that loads next) until resume(); those frames are cut."""
        self.page.evaluate("demoCutOn()")

    def resume(self):
        self.page.evaluate("demoCutOff()")
        self.wait(0.1)

    def wait(self, s):
        self.page.wait_for_timeout(int(s * 1000))

    def place_cursor(self):
        """Put the visible cursor back after a full page load."""
        self.page.evaluate("([x, y]) => demoCursor(x, y, true)", list(self.xy))

    def move(self, locator, dx=0.5, dy=0.5):
        locator.scroll_into_view_if_needed()
        b = locator.bounding_box()
        x, y = b["x"] + b["width"] * dx, b["y"] + b["height"] * dy
        self.page.evaluate("([x, y]) => demoCursor(x, y)", [x, y])
        self.page.mouse.move(x, y, steps=12)
        self.xy = (x, y)
        self.wait(0.5)
        return x, y

    def click(self, locator, dx=0.5, dy=0.5):
        x, y = self.move(locator, dx, dy)
        self.page.evaluate("([x, y]) => demoClick(x, y)", [x, y])
        self.wait(0.15)
        self.page.mouse.click(x, y)

    def scroll_to(self, locator, block="start"):
        locator.evaluate(f"e => e.scrollIntoView({{behavior: 'smooth', block: '{block}'}})")
        self.wait(0.65)

    def show(self, locator, kicker, title, body, hold, box=None):
        self.step += 1
        box = box or locator.bounding_box()
        self.page.evaluate("([b, s, k, t, d]) => demoShow(b, s, k, t, d)", [box, self.step, kicker, title, body])
        self.wait(hold)
        self.page.evaluate("demoHide()")
        self.wait(0.35)

    def ready(self, text):
        self.page.get_by_text(text, exact=False).first.wait_for(timeout=60_000)
        self.page.evaluate("demoTotal = %d" % self.total)
        self.wait(1.2)


def card(page, lines, small):
    page.evaluate("([l, s]) => demoCard('📊 App Review Pulse', l, s)", [lines, small])


def story(d: Demo, base: str, week: str):
    """Under a minute: what it is, the weekly pulse, and what the dashboard answers."""
    d.total = 9
    p = d.page
    side = p.locator("[data-testid='stSidebar']")
    main = p.locator("[data-testid='stMain']")

    def go(page_name, wait_for):
        d.click(side.get_by_text(page_name, exact=True))
        d.cut()
        wait_for.wait_for(timeout=30_000)
        d.wait(1.2)
        d.resume()

    # ── What it is (title card over the pulse Doc)
    p.evaluate("window.name = 'demo-cut'")
    p.goto(DOC_URL)
    p.wait_for_timeout(6000)
    p.evaluate("demoTotal = %d" % d.total)
    d.place_cursor()
    card(p, ["What users say about Groww, every week, in one page.",
             "Every Monday an AI agent reads the week's App Store and Play Store reviews, groups them into themes, "
             "and emails a one-page pulse: what users care about, what they said, and what to do next.",
             "A live dashboard goes deeper: trends over time, problem tracking and every review."],
         "For product teams deciding what to fix, support teams shaping what to say, "
         "and leaders checking the app's health.")
    d.wait(0.8)
    d.resume()
    d.wait(6.8)
    p.evaluate("demoCardOff()")
    d.wait(0.6)

    # ── The weekly pulse
    page_box = p.locator(".kix-page-paginated").first.bounding_box() or {"x": 360, "y": 160, "width": 680}
    box = {"x": page_box["x"], "y": max(page_box["y"], 110), "width": page_box["width"], "height": 380}
    d.step += 1
    p.evaluate("([b, s, k, t, d]) => demoShow(b, s, k, t, d)",
               [box, d.step, "Weekly pulse", "The weekly pulse",
                "Emailed every Monday, automatically, and kept in this Doc."])
    d.wait(2.8)
    p.evaluate("demoHide()")

    # ── Into the dashboard: click the Doc's own link, fade through white
    link = doc_link_point(p)
    d.page.evaluate("([x, y]) => demoCursor(x, y)", list(link))
    p.mouse.move(*link, steps=12)
    d.wait(0.5)
    p.evaluate("([x, y]) => demoClick(x, y)", list(link))
    d.wait(0.3)
    p.evaluate("demoFade(0, 1, 350)")
    d.wait(0.35)
    d.cut()
    p.goto(f"{base}/?week={week}")
    d.ready("Top 3 pain points")
    section = main.get_by_text("Top 3 pain points", exact=True).first
    section.evaluate("e => e.scrollIntoView({block: 'start'})")
    p.evaluate("demoFade(1, 1, 0)")
    d.wait(0.6)
    d.resume()
    p.evaluate("demoFade(1, 0, 400)")
    d.wait(0.3)
    d.place_cursor()
    first = main.locator("[data-testid='stVerticalBlock']").filter(has_text="Next step:").filter(
        has_text="1. Brokerage").last
    d.move(first, 0.3, 0.2)
    d.show(first, "Dashboard · This week", "Top pain points",
           "Specific problems, each counted from real reviews, with a quote and a next step.", 2.9)

    d.click(main.get_by_role("button", name="Read these").first)
    d.cut()
    p.get_by_role("heading", name="Reviews", exact=True).wait_for(timeout=30_000)
    d.wait(1.0)
    d.resume()
    d.show(main.locator("[data-testid='stMarkdownContainer']").filter(has_text="reviews behind").first,
           "Dashboard · Reviews", "Every number opens its reviews",
           "Exactly the 10 reviews behind that count, word for word. Every review is here for anyone to read.", 3.0)

    d.click(side.locator("[data-testid='stSelectbox']"))
    d.wait(0.4)
    d.click(p.get_by_role("option", name="26 Oct – 1 Nov 2026"))
    d.wait(1.0)
    go("This week", main.get_by_text("Top 3 pain points", exact=True).first)
    headline = main.locator("h3").first
    d.move(headline, 0.15)
    d.show(headline, "Dashboard · This week", "New problems surface the week they appear",
           "Failing exit orders, absent from the previous 4 weeks, lead the pulse.", 2.9)

    # ── Trends
    go("Trends", main.get_by_role("heading", name="Themes over time"))
    charts = main.locator("[data-testid='stPlotlyChart']")
    d.move(charts.first, 0.5, 0.4)
    d.show(charts.first, "Dashboard · Trends", "Complaints and average rating",
           "Week by week since June, against their usual level.", 2.3, box=_union(charts.nth(0), charts.nth(1)))

    themes = main.get_by_role("heading", name="Themes over time")
    d.scroll_to(themes)
    chart = themes.locator("xpath=following::*[@data-testid='stPlotlyChart'][1]")
    d.move(chart, 0.6, 0.4)
    d.show(chart, "Dashboard · Trends", "Themes compared",
           "Which themes rose, fell or spiked, and the top 3 of every week.", 2.3)

    numbers = main.get_by_role("heading", name="What the numbers say")
    d.scroll_to(numbers)
    market = main.get_by_text("Complaints are higher while", exact=False).first.locator(
        "xpath=ancestor::*[@data-testid='stMarkdownContainer'][1]")
    d.move(market, 0.3)
    d.show(market, "Dashboard · Trends", "Patterns, tested for chance",
           "Complaints run 46% during market hours against 36% otherwise.", 2.6)

    versions = main.get_by_role("heading", name="App versions")
    d.scroll_to(versions)
    verdict = versions.locator("xpath=following::h3[1]")
    d.move(verdict, 0.2)
    d.show(verdict, "Dashboard · Trends", "Versions",
           "Each release compared on complaints, to see whether a release caused a problem.", 2.4)

    # ── Problem tracker
    go("Problem tracker", main.get_by_text("the pulse flagged", exact=False).first)
    head = main.get_by_text("the pulse flagged", exact=False).first
    d.move(head, 0.2)
    d.show(head, "Dashboard · Problem tracker", "Improving, worse or unchanged?",
           "Each flagged problem tracked against the weeks before it was flagged.", 2.8,
           box=_union(head, main.get_by_text("Needs attention:", exact=False).first))

    card(p, ["Themes right 79% and pain points 95% of the time on hand-checked reviews.",
             "github.com/Arvind710/app-review-agent"],
         "Live dashboard: groww-app-review-analyst-agent.streamlit.app")
    d.wait(2.7)


def doc_link_point(page):
    """Where the Doc's "Open the dashboard" link is drawn. Docs paints text on a canvas,
    so look for the link blue in the top of the page."""
    import io
    from PIL import Image
    box = page.locator(".kix-page-paginated").first.bounding_box()
    clip = {"x": box["x"], "y": max(box["y"], 0), "width": box["width"], "height": 260}
    img = Image.open(io.BytesIO(page.screenshot(clip=clip))).convert("RGB")
    xs, ys = [], []
    px = img.load()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b = px[x, y]
            if b > 170 and r < 90 and 60 < g < 130:
                xs.append(x)
                ys.append(y)
    if not xs:
        return box["x"] + box["width"] * 0.42, clip["y"] + 118
    return clip["x"] + (min(xs) + max(xs)) / 2, clip["y"] + sorted(ys)[len(ys) // 2]


def _union(a, b):
    x, y = a.bounding_box(), b.bounding_box()
    left, top = min(x["x"], y["x"]), min(x["y"], y["y"])
    right = max(x["x"] + x["width"], y["x"] + y["width"])
    bottom = max(x["y"] + x["height"], y["y"] + y["height"])
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}


def cut_marker_frames(src: Path, dst: Path, fps: int = 30):
    """Drop every frame covered by the magenta page-load marker, then encode."""
    import numpy as np
    cfr = src.with_suffix(".cfr.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", f"fps={fps},format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-an", str(cfr)], check=True)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(cfr), "-vf", "scale=16:10", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 10, 16, 3).astype(int)
    magenta = ((frames[..., 0] > 170) & (frames[..., 1] < 140) & (frames[..., 2] > 170)).mean(axis=(1, 2)) > 0.3
    # Frames still tinted by the cover as it clears (pink cast over the whole frame)
    tint = ((frames[..., 0] + frames[..., 2]) / 2 - frames[..., 1]).mean(axis=(1, 2)) > 6
    magenta = magenta | tint
    # The recording opens covered; anything before the first cover ends is a page still loading
    first = int(np.argmax(magenta)) if magenta.any() else 0
    magenta[:first] = True
    # Blended frames either side of a cover (the encoder smears colour across a cut)
    magenta = magenta | np.roll(magenta, 1) | np.roll(magenta, -1)
    keep, run_start = [], None
    for i, bad in enumerate(list(magenta) + [True]):
        if not bad and run_start is None:
            run_start = i
        elif bad and run_start is not None:
            keep.append((run_start, i - 1))
            run_start = None
    expr = "+".join(f"between(n,{a},{b})" for a, b in keep)
    print(f"{len(frames)} frames, {int(magenta.sum())} cut, {len(keep)} parts")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(cfr),
                    "-vf", f"select='{expr}',setpts=N/FRAME_RATE/TB,format=yuv420p",
                    "-c:v", "libx264", "-preset", "slow", "-crf", "22", "-movflags", "+faststart", "-an",
                    str(dst)], check=True)
    cfr.unlink()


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
    label = f"Watch the demo  ·  {int(seconds) // 60}:{int(seconds) % 60:02d}"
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
    ap.add_argument("--poster-at", type=float, default=16.0, help="Second of the video used for the thumbnail")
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
        d = Demo(page)
        story(d, args.base, args.week)
        video = page.video.path()
        ctx.close()
        browser.close()
    mp4 = OUT / "demo.mp4"
    cut_marker_frames(Path(video), mp4)
    make_poster(mp4, at=args.poster_at)
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"wrote {mp4}")


if __name__ == "__main__":
    main()
