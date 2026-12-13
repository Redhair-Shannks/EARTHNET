"""
Record a captioned walkthrough of PrithviNet: an MP4 video and a short GIF for the README.

Start the demo first, with the seeded demo accounts (demo\\setup.ps1 -Seed, then demo\\start.ps1), then:

    pip install playwright imageio-ffmpeg
    python -m playwright install ffmpeg       # the small ffmpeg Playwright records with
    python demo/record_demo.py                # drives Microsoft Edge, so no browser download
    python demo/record_demo.py --documents    # also uploads the sample PDF and asks about it

--documents needs GEMINI_API_KEY set (embeddings and answers come from Gemini). By default it is
turned on when backend/.env has a key. Output: docs/media/prithvinet-demo.mp4 and .gif.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PDF = ROOT / "demo" / "sample-documents" / "raipur-steel-consent-to-operate.pdf"
OUT_DIR = ROOT / "docs" / "media"
SIZE = {"width": 1280, "height": 720}

ACCOUNTS = {
    "officer": ("officer.chhattisgarh@prithvinet.gov.in", "Officer@1234"),
    "industry": ("manager@steelcorp.com", "Industry@1234"),
    "citizen": ("amit.kumar@gmail.com", "Citizen@1234"),
    "admin": ("admin@prithvinet.gov.in", "Admin@1234"),
}

# A caption bar and a visible cursor, since recorded video shows neither.
OVERLAY = """
(() => {
  if (window.__demoOverlay) return;
  window.__demoOverlay = true;
  const add = () => {
    const style = document.createElement('style');
    style.textContent = `
      #demo-caption { position: fixed; left: 50%; bottom: 26px; transform: translateX(-50%);
        z-index: 2147483647; background: rgba(15, 23, 42, .9); color: #fff; padding: 10px 20px;
        font: 600 19px/1.35 system-ui, 'Segoe UI', sans-serif; border-radius: 12px; max-width: 84%;
        text-align: center; box-shadow: 0 8px 28px rgba(0,0,0,.35); pointer-events: none; }
      #demo-caption:empty { display: none; }
      #demo-caption small { display: block; font-weight: 400; font-size: 15px; opacity: .85; margin-top: 3px; }
      #demo-cursor { position: fixed; left: -50px; top: -50px; width: 20px; height: 20px;
        border-radius: 50%; z-index: 2147483647; pointer-events: none; transform: translate(-50%, -50%);
        background: rgba(250, 204, 21, .5); border: 2px solid rgba(202, 138, 4, .95); }
      #demo-cursor.down { background: rgba(234, 88, 12, .75); }`;
    document.head.appendChild(style);
    const caption = document.createElement('div'); caption.id = 'demo-caption';
    const cursor = document.createElement('div'); cursor.id = 'demo-cursor';
    document.body.append(caption, cursor);
    const saved = sessionStorage.getItem('demo-cursor');
    if (saved) { const [x, y] = JSON.parse(saved); cursor.style.left = x + 'px'; cursor.style.top = y + 'px'; }
    addEventListener('mousemove', e => {
      cursor.style.left = e.clientX + 'px'; cursor.style.top = e.clientY + 'px';
      sessionStorage.setItem('demo-cursor', JSON.stringify([e.clientX, e.clientY]));
    }, true);
    addEventListener('mousedown', () => cursor.classList.add('down'), true);
    addEventListener('mouseup', () => cursor.classList.remove('down'), true);
  };
  if (document.body) add(); else addEventListener('DOMContentLoaded', add);
})();
"""


class Demo:
    def __init__(self, page, base_url):
        self.page = page
        self.base = base_url.rstrip("/")
        self.mouse = (SIZE["width"] / 2, SIZE["height"] / 2)

    def caption(self, title, detail=""):
        self.page.evaluate(
            """([t, d]) => { const c = document.getElementById('demo-caption'); if (!c) return;
                 c.textContent = t; if (d) { const s = document.createElement('small'); s.textContent = d; c.appendChild(s); } }""",
            [title, detail],
        )

    def pause(self, seconds):
        self.page.wait_for_timeout(int(seconds * 1000))

    def settle(self, extra=1.0):
        try:
            self.page.wait_for_load_state("networkidle", timeout=8000)
        except PlaywrightTimeout:
            pass
        self.pause(extra)

    def goto(self, path, extra=1.0):
        self.page.goto(self.base + path)
        self.settle(extra)

    def nav(self, path, extra=1.2):
        """Move inside the app by clicking its sidebar link. A full page load would sign the user
        out: the app clears the stored login on every fresh load, by design."""
        self.caption("")  # so the last page's caption never sits on top of the next page
        link = self.page.locator(f'a[href="{path}"]').first
        if link.count() and link.is_visible():
            self.click(link)
        else:
            self.page.evaluate("p => { history.pushState({}, '', p); dispatchEvent(new PopStateEvent('popstate')); }", path)
        self.page.wait_for_url("**" + path, timeout=10000)
        self.settle(extra)

    def move_to(self, locator):
        box = locator.bounding_box()
        if not box:
            return
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.mouse.move(x, y, steps=18)
        self.mouse = (x, y)
        self.pause(0.2)

    def click(self, locator):
        locator.scroll_into_view_if_needed()
        self.move_to(locator)
        locator.click()

    def type_into(self, locator, text, delay=45):
        self.click(locator)
        locator.press_sequentially(text, delay=delay)

    def scroll(self, pixels, steps=12):
        for _ in range(steps):
            self.page.mouse.wheel(0, pixels / steps)
            self.page.wait_for_timeout(45)
        self.pause(0.6)

    def login(self, role, title, detail):
        email, password = ACCOUNTS[role]
        self.goto("/login", 0.3)
        self.page.evaluate("localStorage.removeItem('token'); localStorage.removeItem('user')")
        self.goto("/login", 0.5)
        self.caption(title, detail)
        self.type_into(self.page.locator("input[type=email]"), email, delay=28)
        self.type_into(self.page.locator("input[type=password]"), password, delay=40)
        self.click(self.page.locator("button[type=submit]"))
        self.page.wait_for_url(lambda url: "/login" not in url, timeout=20000)
        self.settle(1.5)

    def scene(self, name, run):
        """A broken page should not end the whole recording: log it and move on."""
        try:
            run()
        except Exception as exc:  # noqa: BLE001
            print(f"  ! scene '{name}' skipped: {exc}".splitlines()[0], file=sys.stderr)


def documents_flow(demo):
    page = demo.page
    demo.nav("/industry/documents", 1.0)
    demo.caption("Upload a permit, report, scan or phone photo",
                 "PDF, Word, JPG, PNG, TIFF or HEIC; scans are read with OCR (English and Hindi)")
    page.locator("input[type=file]").first.set_input_files(str(SAMPLE_PDF))
    demo.pause(1.2)
    demo.click(page.get_by_role("button", name="Upload"))
    demo.caption("Processing: extract text, split into chunks, embed and index",
                 "The same file uploaded twice is recognised and not stored again")
    deadline = time.time() + 180
    while time.time() < deadline:
        page.wait_for_timeout(2500)   # the page refreshes the status itself every 3 s
        row = page.locator("table tbody tr").first.inner_text().lower()
        if "ready" in row or "failed" in row:
            break
    demo.pause(2.0)

    demo.nav("/industry/chatbot", 1.0)
    demo.caption("Ask in plain language", "Answers come only from this industry's own documents")
    box = page.locator("textarea, input[type=text]").last
    demo.type_into(box, "What is the SO2 limit for the sinter plant stack?", delay=38)
    page.keyboard.press("Enter")
    page.wait_for_function("document.body.innerText.includes('[S1]') || /not found/i.test(document.body.innerText)",
                           timeout=90000)
    demo.settle(1.0)
    demo.caption("Every answer cites its source [S1]: file, page and the exact passage",
                 "Hybrid search (meaning + keywords), reranked, then answered by Gemini")
    demo.scroll(300)
    demo.pause(3.5)

    demo.type_into(box, "What is the night-time noise limit at the boundary?", delay=38)
    page.keyboard.press("Enter")
    page.wait_for_timeout(1500)
    page.wait_for_function("(document.body.innerText.match(/not found/gi) || []).length >= 1", timeout=90000)
    demo.settle(1.0)
    demo.caption("If the documents do not say, it says so instead of guessing", "“Not found in your documents”")
    demo.scroll(400)
    demo.pause(3.5)


def record(base_url, with_documents, headed, channel):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=channel or None, headless=not headed)
        video_dir = Path(tempfile.mkdtemp(prefix="prithvinet-video-"))
        context = browser.new_context(viewport=SIZE, record_video_dir=str(video_dir), record_video_size=SIZE,
                                      device_scale_factor=1)
        context.add_init_script(OVERLAY)
        page = context.new_page()
        demo = Demo(page, base_url)

        demo.goto("/login", 0.5)
        demo.caption("PrithviNet: AI-powered environmental monitoring",
                     "One platform for state boards, regional officers, industries and citizens")
        demo.pause(3.0)

        demo.login("officer", "Regional officer", "Signs in to watch every industry in the region")
        demo.caption("Live overview of the region", "Compliance, alerts and the latest readings at a glance")
        demo.pause(2.5)
        demo.scroll(450)
        demo.pause(1.5)
        demo.scene("officer map", lambda: (demo.nav("/officer/map", 3.0),
                                           demo.caption("Monitoring stations and industries on the map"), demo.pause(3.0)))
        demo.scene("officer industries", lambda: (demo.nav("/officer/industries", 1.5),
                                                  demo.caption("Industries with compliance scores and violations"),
                                                  demo.pause(3.0)))
        demo.login("industry", "Industry", "A plant manager signs in")
        demo.caption("The industry's own dashboard", "Submit monitoring reports, see warnings and compliance")
        demo.pause(3.0)
        demo.scene("industry compliance", lambda: (demo.nav("/industry/compliance", 1.5),
                                                   demo.caption("Compliance score and history"), demo.pause(3.0)))
        if with_documents:
            demo.scene("documents", lambda: documents_flow(demo))
        else:
            demo.scene("documents page", lambda: (
                demo.nav("/industry/documents", 1.0),
                demo.caption("Document assistant: upload permits, reports, scans and photos",
                             "Then ask questions and get answers with page citations"),
                page.locator("input[type=file]").first.set_input_files(str(SAMPLE_PDF)),
                demo.pause(3.5)))

        demo.login("citizen", "Citizen", "Anyone can check the air where they live")
        demo.caption("Air quality, nearby industries and complaints", "Citizens can file a pollution complaint")
        demo.pause(3.0)
        demo.scene("citizen forecast", lambda: (demo.nav("/citizen/forecast", 2.0),
                                                demo.caption("Air-quality forecast for the coming days"),
                                                demo.pause(3.0)))
        demo.scene("citizen map", lambda: (demo.nav("/citizen/map", 3.0),
                                           demo.caption("Industries and stations near the citizen"), demo.pause(2.5)))

        demo.login("admin", "State administrator", "Oversees every region")
        demo.caption("Every region at a glance")
        demo.pause(3.0)
        demo.caption("PrithviNet", "github.com/Redhair-Shannks/EARTHNET")
        demo.pause(3.0)

        video = page.video
        context.close()
        browser.close()
        return Path(video.path()), video_dir


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        found = shutil.which("ffmpeg")
        if not found:
            sys.exit("ffmpeg not found: pip install imageio-ffmpeg")
        return found


def convert(webm, out_dir, gif_speed, gif_width, gif_fps):
    out_dir.mkdir(parents=True, exist_ok=True)
    ff = ffmpeg_exe()
    mp4 = out_dir / "prithvinet-demo.mp4"
    gif = out_dir / "prithvinet-demo.gif"
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(webm), "-c:v", "libx264", "-preset", "slow",
                    "-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(mp4)], check=True)
    palette = Path(tempfile.mkdtemp()) / "palette.png"
    filters = f"setpts=PTS/{gif_speed},fps={gif_fps},scale={gif_width}:-1:flags=lanczos"
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(webm), "-vf",
                    f"{filters},palettegen=max_colors=128:stats_mode=diff", str(palette)], check=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(webm), "-i", str(palette), "-lavfi",
                    f"{filters}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
                    "-loop", "0", str(gif)], check=True)
    return mp4, gif


def has_gemini_key():
    if os.getenv("GEMINI_API_KEY"):
        return True
    env = ROOT / "backend" / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("GEMINI_API_KEY") and line.split("=", 1)[-1].strip().strip("'\""):
                return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:5000")
    parser.add_argument("--documents", action=argparse.BooleanOptionalAction, default=None,
                        help="upload the sample PDF and ask about it (default: on when a Gemini key is set)")
    parser.add_argument("--headed", action="store_true", help="show the browser while recording")
    parser.add_argument("--channel", default="msedge", help="installed browser to drive: msedge, chrome, or '' for Playwright's")
    parser.add_argument("--out", default=str(OUT_DIR))
    parser.add_argument("--gif-speed", type=float, default=2.5)
    parser.add_argument("--gif-width", type=int, default=720)
    parser.add_argument("--gif-fps", type=int, default=6)
    args = parser.parse_args()

    with_documents = has_gemini_key() if args.documents is None else args.documents
    print(f"Recording {args.url} ({'with' if with_documents else 'without'} the document Q&A part) ...")
    webm, tmp = record(args.url, with_documents, args.headed, args.channel)
    mp4, gif = convert(webm, Path(args.out), args.gif_speed, args.gif_width, args.gif_fps)
    shutil.rmtree(tmp, ignore_errors=True)
    for f in (mp4, gif):
        print(f"  {f.relative_to(ROOT) if f.is_relative_to(ROOT) else f}  {f.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
