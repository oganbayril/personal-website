"""Regenerate the project-row thumbnails (<slug>-card.webp + <slug>-card-400.webp) from the LIVE apps,
and for Germany, Typical and Food also the large image on the project page (<slug>.png).

    pip install pillow
    python tools/make-thumbs.py                 all five projects
    python tools/make-thumbs.py eu-energy-transition germany-real-estate-predictor
    python tools/make-thumbs.py --out /some/dir  write the WebPs elsewhere (to compare first)

For each project it opens the live app in headless Edge/Chrome (light theme, 2x pixel
density), puts it in the state listed in PROJECTS below (form filled in, tab clicked,
slider moved...), screenshots it, crops a 16:10 box measured from the page itself and
exports two WebPs: the card width used in the pages' srcset, and a 400x250 copy.

Germany runs by itself every Saturday after the model's retrain (.github/workflows/
update-cv.yml), so no text on the site quotes the price in its screenshots.

The raw screenshot and the crop box go to screenshots-raw/thumbs-<date>/ (git-ignored),
so a crop can be checked against the original.

Card sizes are fixed (the srcset/width/height in index.html and projects.html use them):
if you change WIDTH below, update those attributes too. Text in the cards (chart values)
comes from the live app, so update alt text when it changes.
Streamlit apps on the free tier sleep: the script presses the wake button and waits
(up to 5 minutes).

Browser: set OG_BROWSER to the executable if it is not in a standard location
(same variable as tools/make-og.py). Standard library + Pillow only: the browser is
driven over the DevTools protocol by the small client below.
"""
import argparse
import base64
import datetime
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
IMG = ROOT / "public" / "assets" / "img" / "projects"
RAW = ROOT / "screenshots-raw" / f"thumbs-{datetime.date.today().isoformat()}"
DPR = 2          # capture at 2x, then downscale: sharper text than a 1x capture
RATIO = 16 / 10  # every card is 16:10 (.thumb has aspect-ratio: 16 / 10)

# --- what to capture ---------------------------------------------------------------------
# url, viewport (CSS px), ready (JS that must turn true before setup), setup (JS, may be
# async), done (optional JS that must turn true after setup), crop (JS returning [x, y, w, h] in CSS px), output width,
# WebP quality for the card and for the 400w copy (picked to keep files near 5-20 KB).
# page (optional): the project page's large image: setup (JS), crop (JS), size of the PNG.

LIGHT = "[...document.querySelectorAll('button')].find(e => e.textContent.trim().toLowerCase() === 'light').click()"
RECT = "(s => { const r = document.querySelector(s).getBoundingClientRect(); return {x: r.left, y: r.top, w: r.width, h: r.height, b: r.bottom, r: r.right}; })"
PLOT = f"(() => {{ const p = {RECT}('.js-plotly-plot'); return [p.x, p.b - p.w * 676 / 1200, p.w, p.w * 676 / 1200]; }})()"
PLOTLY_MAP = "document.querySelectorAll('path.choroplethlocation').length > 10"
STREAMLIT = ("document.querySelector('[data-testid=stAppViewContainer]') && "
             "document.querySelectorAll('.js-plotly-plot').length > 0")

PROJECTS = {
    # Main page with an estimate: Berlin, 75 m2, 3 rooms, floor 2, energy class C,
    # Friedrichshain. Crop: from the Quarter field down to the model line.
    "germany-real-estate-predictor": dict(
        url="https://germany-real-estate.oganbayril.com",
        viewport=(600, 1300),
        setup=LIGHT + """;
          (async () => {
            const set = (id, v) => { const e = document.getElementById(id); e.value = v;
              e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true})); };
            const until = async f => { for (let i = 0; i < 50 && !f(); i++) await new Promise(r => setTimeout(r, 200)); };
            const has = (id, v) => [...document.getElementById(id).options].some(o => o.value === v);
            set('city', 'berlin'); set('area', '75'); set('rooms', '3'); set('floor', '2'); set('energy', 'C');
            await until(() => has('district', 'Friedrichshain-Kreuzberg')); set('district', 'Friedrichshain-Kreuzberg');
            await until(() => has('quarter', 'Friedrichshain')); set('quarter', 'Friedrichshain');
            [...document.querySelectorAll('button')].find(e => /estimate/i.test(e.textContent)).click();
          })()""",
        ready="!!document.getElementById('city')",
        done="/€/.test(document.body.innerText.split('Estimate price')[1] || '')",
        crop=f"(() => {{ const q = {RECT}('label[for=quarter]'); return [0, q.y - 18, 600, 375]; }})()",
        width=600, quality=(85, 80),
        # The whole form and result, ending just under the model line. Always 1111 high: if the
        # form grows, the top (theme switch) is cut, never the result.
        page=dict(crop=f"(() => {{ const n = {RECT}('#note'); return [0, Math.max(0, n.b + 13 - 1111), 600, 1111]; }})()",
                  size=(600, 1111)),
    ),
    # Default view (World, tiers, latest year), framed with its toggles, legend and slider:
    # a map-only 16:10 crop either loses the Americas or cuts through the legend.
    "typical-vs-average-income": dict(
        url="https://typical-vs-average-income.oganbayril.com",
        viewport=(1280, 1000),
        ready=PLOTLY_MAP, setup=LIGHT,
        crop=f"""(() => {{ const p = {RECT}('.js-plotly-plot');
                 const b = [...document.querySelectorAll('button')].find(e => e.textContent.trim() === 'World').getBoundingClientRect();
                 return [p.x - 20, b.top - 4, 1140, 1140 / {RATIO}]; }})()""",
        width=640, quality=(75, 80),
        page=dict(setup="document.querySelector('[data-view=europe]').click()", crop=PLOT, size=(1200, 676)),
    ),
    # Default view (World, 2024), framed the same way.
    "food-housing-spending": dict(
        url="https://food-housing-spending-share.oganbayril.com",
        viewport=(1280, 1000),
        ready=PLOTLY_MAP, setup=LIGHT,
        crop=f"""(() => {{ const p = {RECT}('.js-plotly-plot');
                 const b = [...document.querySelectorAll('button')].find(e => e.textContent.trim() === 'World').getBoundingClientRect();
                 return [p.x - 2, b.top - 7, 1104, 1104 / {RATIO}]; }})()""",
        width=780, quality=(65, 75),
        page=dict(crop=PLOT, size=(1200, 676)),
    ),
    # Map of applications TO Turkey with the year slider moved to 2015, the peak; the crop
    # is centred on Turkey and the Middle East.
    "turkey-asylum": dict(
        url="https://turkey-asylum-analysis-97r3muw7kmhy7iycvs4fyn.streamlit.app/~/+/",
        viewport=(1280, 2600), streamlit=True, ready=STREAMLIT,
        click="""(() => { const t = [...document.querySelectorAll('.js-plotly-plot .slider-container text')];
                   const g = y => t.find(e => e.textContent.trim() === y).getBoundingClientRect();
                   const rail = document.querySelector('.js-plotly-plot .slider-rail-rect').getBoundingClientRect();
                   const a = g('2014'), c = g('2016');
                   return [(a.left + a.right + c.left + c.right) / 4, rail.top + rail.height / 2]; })()""",
        check="[...document.querySelectorAll('.js-plotly-plot .slider-container text')].some(e => e.textContent === 'Year=2015')",
        crop=f"(() => {{ const g = {RECT}('.js-plotly-plot .geolayer'); return [g.x + 94, g.y, g.h * {RATIO}, g.h]; }})()",
        width=640, quality=(90, 90),
    ),
    # Streamlit app, tab "5 · Country Archetypes": the Renewable Share and Energy
    # Dependency Rate charts only. Below 1280 px Plotly clips the right chart's title; at
    # 1280 the pair is about 2.5:1, so a 16:10 box is taller than the charts.
    # The rest of the tab (heading, Denmark note, third chart) is made invisible
    # (visibility: hidden, layout unchanged) so that margin shows plain paper, and the
    # charts are centred in it. The two charts themselves are not touched.
    "eu-energy-transition": dict(
        url="https://oganbayril-eu-energy-transition-analysis-dashboardapp-stset4.streamlit.app/~/+/",
        viewport=(1280, 2600), streamlit=True, ready=STREAMLIT,
        setup="[...document.querySelectorAll('[role=tab]')].find(t => t.innerText.includes('Archetypes')).click()",
        crop=f"""(() => {{
                 const panel = [...document.querySelectorAll('[role=tabpanel]')].find(e => e.offsetParent);
                 const plots = [...panel.querySelectorAll('.js-plotly-plot')]
                   .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top || a.getBoundingClientRect().left - b.getBoundingClientRect().left);
                 const keep = plots.slice(0, 2);
                 panel.querySelectorAll('[data-testid=stElementContainer], .element-container')
                   .forEach(e => {{ if (!keep.some(k => e.contains(k))) e.style.visibility = 'hidden'; }});
                 const p = keep.map(e => e.getBoundingClientRect());
                 const x0 = Math.min(p[0].left, p[1].left) - 12, x1 = Math.max(p[0].right, p[1].right) + 12;
                 const y0 = Math.min(p[0].top, p[1].top), y1 = Math.max(p[0].bottom, p[1].bottom);
                 const w = x1 - x0, h = w / {RATIO};
                 return [x0, y0 - (h - (y1 - y0)) / 2, w, h]; }})()""",
        width=800, quality=(70, 75),
    ),
}

# --- minimal DevTools-protocol client (stdlib only) -------------------------------------------

CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "google-chrome", "chromium", "chromium-browser", "microsoft-edge",
]


def find_browser():
    if os.environ.get("OG_BROWSER"):
        return os.environ["OG_BROWSER"]
    for c in CANDIDATES:
        if Path(c).is_file():
            return c
        if shutil.which(c):
            return shutil.which(c)
    sys.exit("make-thumbs: no Edge/Chrome found; set OG_BROWSER to its executable")


class WebSocket:
    def __init__(self, url):
        hostport, path = url[len("ws://"):].split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        if b" 101 " not in buf.split(b"\r\n")[0]:
            raise ConnectionError(buf[:200])
        self.buf = buf.split(b"\r\n\r\n", 1)[1]

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("browser closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text):
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else
                                bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else
                                bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload, op = self._read(n), b1 & 0x0F
            if op == 8:
                raise ConnectionError("browser closed the connection")
            if op in (9, 10):
                continue
            msg += payload
            if b1 & 0x80:
                return msg.decode()


class Browser:
    def __init__(self, profile):
        with socket.socket() as probe:  # any free port, so several runs can work side by side
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.proc = subprocess.Popen(
            [find_browser(), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
             "--no-first-run", "--hide-scrollbars", "--disable-extensions", "--force-color-profile=srgb",
             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        else:
            sys.exit("make-thumbs: the browser did not start")
        self.ws, self.n = WebSocket(page["webSocketDebuggerUrl"]), 0
        self.call("Page.enable")
        self.call("Runtime.enable")

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
        return r["result"].get("value")

    def wait(self, expr, timeout):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.js(expr):
                    return
            except RuntimeError:
                pass
            time.sleep(1)
        raise TimeoutError(f"timed out waiting for: {expr[:80]}")

    def close(self):
        try:
            self.call("Browser.close")
        except Exception:
            pass
        self.proc.wait(timeout=15)


# --- capture and export --------------------------------------------------------------------------

def wake(b, slug, spec):
    """Open a Streamlit app, first waking it if it sleeps. The wake button is on the public
    page only; the bare app (/~/+/, used for the picture) answers 400 until it is awake."""
    b.call("Page.navigate", url=spec["url"].removesuffix("~/+/"))
    b.wait("document.readyState === 'complete' && document.body.innerText.trim()", 60)
    time.sleep(3)
    if b.js("/gone to sleep/.test(document.body.innerText)"):
        print(f"  {slug}: app is asleep, waking it (can take a few minutes)", flush=True)
        b.js("[...document.querySelectorAll('button')].find(e => /back up/i.test(e.textContent)).click()")
        time.sleep(10)
    end = time.time() + 300
    while True:
        b.call("Page.navigate", url=spec["url"])
        try:
            return b.wait(spec["ready"], 30)
        except TimeoutError:
            if time.time() > end:
                raise


def capture(b, slug, spec):
    w, h = spec["viewport"]
    b.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=DPR, mobile=False)
    b.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
    if spec.get("streamlit"):
        wake(b, slug, spec)
    else:
        b.call("Page.navigate", url=spec["url"])
        b.wait("document.readyState === 'complete'", 60)
        time.sleep(2)
        b.wait(spec["ready"], 90)
    time.sleep(5 if spec.get("streamlit") else 2)
    if spec.get("setup"):
        b.js(spec["setup"])
        time.sleep(6)
    if spec.get("done"):
        b.wait(spec["done"], 30)
    if spec.get("click"):
        x, y = b.js(spec["click"])
        for t in ("mousePressed", "mouseReleased"):
            b.call("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        b.call("Input.dispatchMouseEvent", type="mouseMoved", x=2, y=2)  # hide Plotly's hover toolbar
        time.sleep(3)
    if spec.get("check") and not b.js(spec["check"]):
        raise RuntimeError(f"{slug}: the app is not in the expected state ({spec['check'][:60]}...)")
    box = b.js(spec["crop"])  # may also adjust the page (EU): give it a frame to repaint
    time.sleep(1)
    png = base64.b64decode(b.call("Page.captureScreenshot", format="png")["data"])
    return png, box


def capture_page(b, page):
    if page.get("setup"):
        b.js(page["setup"])
        time.sleep(4)
    box = b.js(page["crop"])
    return base64.b64decode(b.call("Page.captureScreenshot", format="png")["data"]), box


def cropped(png, box):
    x, y, w, h = box
    img = Image.open(io.BytesIO(png)).convert("RGB")
    area = tuple(round(v * DPR) for v in (x, y, x + w, y + h))
    if area[0] < 0 or area[1] < 0 or area[2] > img.width or area[3] > img.height:
        raise RuntimeError(f"the crop {area} is outside the {img.size} screenshot: has the app's layout changed?")
    return img.crop(area)


def export_page(slug, page, png, box, out):
    path = out / f"{slug}.png"
    img = cropped(png, box).resize(page["size"], Image.LANCZOS)
    img.quantize(256, dither=Image.Dither.NONE).save(path, optimize=True)
    print(f"  {path.name:48} {img.width}x{img.height}       {path.stat().st_size / 1024:.1f} KB")


def export(slug, spec, png, box, out):
    img = cropped(png, box)
    for width, q, name in ((spec["width"], spec["quality"][0], f"{slug}-card.webp"),
                           (400, spec["quality"][1], f"{slug}-card-400.webp")):
        size = (width, round(width / RATIO))
        path = out / name
        img.resize(size, Image.LANCZOS).save(path, "WEBP", quality=q, method=6)
        print(f"  {name:48} {size[0]}x{size[1]}  q{q}  {path.stat().st_size / 1024:.1f} KB")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("slugs", nargs="*", help=f"default: all ({', '.join(PROJECTS)})")
    ap.add_argument("--out", type=Path, default=IMG, help="where to write the WebPs (default: %(default)s)")
    args = ap.parse_args()
    unknown = set(args.slugs) - set(PROJECTS)
    if unknown:
        sys.exit(f"make-thumbs: unknown project(s): {', '.join(sorted(unknown))}")
    args.out.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)
    for slug in args.slugs or PROJECTS:
        spec = PROJECTS[slug]
        print(f"{slug}: {spec['url']}")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            b = Browser(Path(tmp) / "profile")
            try:
                png, box = capture(b, slug, spec)
                large = capture_page(b, spec["page"]) if spec.get("page") else None
            finally:
                b.close()
        (RAW / f"{slug}.png").write_bytes(png)
        (RAW / f"{slug}.crop.json").write_text(json.dumps({"crop_css_px": box, "dpr": DPR}))
        export(slug, spec, png, box, args.out)
        if large:
            (RAW / f"{slug}-page.png").write_bytes(large[0])
            export_page(slug, spec["page"], *large, args.out)


if __name__ == "__main__":
    main()
