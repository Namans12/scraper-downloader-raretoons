#!/usr/bin/env python3
"""
AnimetoonHindi Scraper  —  Playwright edition
==============================================
Uses a real headless Chromium browser to navigate the full
codedew.com JS-locked ad-step chain and extract actual CDN download URLs.

Chain:
  show page → multiquality page → quality zipper → ad_step 1/2
            → ziptron.php → liptron.php → swift.multiquality.click
            → groovy.monster CDN (actual file)

Quality preference: 720p HD → 1080p FHD → 480p SD
"""

import os
import re
import sys
import time
import threading
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import requests

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    _PW_OK = True
except ImportError:
    _PW_OK = False

# ── Constants ──────────────────────────────────────────────────────────────────
DEFAULT_OUTPUT = Path(r"D:\scrap")
# Priority order for quality selection (checked against button label text)
QUALITY_PREF   = ["hd", "720p", "fhd", "1080p", "sd", "480p", "360p", "original"]
# Human-readable quality labels used in filenames
QUALITY_LABEL  = {
    "hd":       "720P HD",
    "720p":     "720P HD",
    "fhd":      "1080P FHD",
    "1080p":    "1080P FHD",
    "sd":       "360P SD",
    "480p":     "480P SD",
    "360p":     "360P SD",
    "original": "Original",
    "direct":   "direct",
}
AD_STEP_WAIT = 6_000   # ms to wait on ad-step scanning pages
PAGE_TIMEOUT = 45_000  # ms navigation timeout

BLOCKED_DOMAINS = [
    "googlesyndication.com", "doubleclick.net", "adnxs.com",
    "exoclick.com", "propellerads.com", "popads.net", "popcash.net",
    "adsterra.com", "trafficjunky.com", "juicyads.com",
]

DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
}

_STOP_FLAG = False


# ── Helpers ────────────────────────────────────────────────────────────────────

def quality_rank(label: str) -> int:
    lo = label.lower()
    for i, q in enumerate(QUALITY_PREF):
        if q in lo:
            return i
    return len(QUALITY_PREF)


def sanitize(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip() or "file"


def _ep_id(name: str, ep_num: int) -> str:
    """Return a compact episode identifier like 'S01E010' or 'E010 – title'."""
    # Try to extract S##E### or E### patterns already in the name
    m = re.search(r'(S\d+E\d+)', name, re.I)
    if m:
        return m.group(1).upper()
    m = re.search(r'E(\d+)', name, re.I)
    if m:
        return f"E{int(m.group(1)):03d}"
    # Fall back to sequential number with truncated title
    short = name.strip()[:40]
    return f"E{ep_num:03d} – {short}"


# ── Downloader ─────────────────────────────────────────────────────────────────

_CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB write chunks — keeps RAM usage flat


def download_file_playwright(
    ctx,
    url:      str,
    dest_dir: Path,
    filename: str,
    referer:  str = "",
    retries:  int = 3,
) -> bool:
    """
    Streams the file to disk in 8 MB chunks using the `requests` library,
    with cookies extracted from the Playwright browser context.
    Avoids loading the entire file into RAM (fixes OOM on large files).
    """
    dest = dest_dir / filename
    if dest.exists() and dest.stat().st_size > 1024:
        print(f"  [SKIP] Already exists: {filename}")
        return True

    # Extract cookies from the live Playwright context so Cloudflare passes
    try:
        pw_cookies = ctx.cookies()
        jar = requests.cookies.RequestsCookieJar()
        for c in pw_cookies:
            jar.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
    except Exception:
        jar = None

    headers: dict = {
        "User-Agent": DOWNLOAD_HEADERS["User-Agent"],
        "Accept":     "*/*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer:
        headers["Referer"] = referer

    for attempt in range(1, retries + 1):
        tmp = dest.with_suffix(".part")
        try:
            resp = requests.get(
                url, headers=headers, cookies=jar,
                stream=True, timeout=(15, 600),
            )
            if resp.ok:
                cl = int(resp.headers.get("content-length", 0))
                total_mb = cl / 1024 / 1024
                if total_mb > 0:
                    print(f"  Downloading {filename} ({total_mb:.1f} MB)…", flush=True)
                else:
                    print(f"  Downloading {filename}…", flush=True)

                written = 0
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_content(_CHUNK_SIZE):
                        if chunk:
                            fh.write(chunk)
                            written += len(chunk)

                if written > 1024:
                    tmp.replace(dest)
                    print(f"  [OK] {filename} ({written/1024/1024:.1f} MB)")
                    return True
                tmp.unlink(missing_ok=True)
                print(f"  [WARN] Downloaded only {written} B, retrying…")
            else:
                print(f"  [RETRY {attempt}/{retries}] HTTP {resp.status_code}")
        except Exception as e:
            errmsg = str(e)
            # Only print first line — avoids the huge Playwright call-log spam
            print(f"  [RETRY {attempt}/{retries}] {errmsg.splitlines()[0]}")
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        time.sleep(3 * attempt)
        if attempt < retries and dest.exists():
            dest.unlink(missing_ok=True)

    print(f"  [FAIL] {url[:80]}")
    return False


# ── Playwright chain resolver ──────────────────────────────────────────────────

class CodedewResolver:
    """
    Navigates the full codedew.com chain using a single shared Playwright page.
    resolve(zipper_url) -> (quality_label, cdn_url, swift_referer, ep_title) or None
    """

    def __init__(self, page):
        self.page = page

    # ── public API ────────────────────────────────────────────────────────────

    def resolve(
        self,
        zipper_url: str,
        referer:    str = "",
        _sb_resolver: "StreambetaResolver | None" = None,
    ) -> "tuple[str,str,str,str] | None":
        page     = self.page
        ep_title = ""

        ref = referer or "https://store.animetoonhindi.com/"

        # STEP 1 — navigate to multiquality/streambeta page
        try:
            page.goto(
                zipper_url,
                wait_until="domcontentloaded",
                timeout=PAGE_TIMEOUT,
                referer=ref,
            )
        except Exception as e:
            print(f"  [ERR step1] {e}")
            return None
        mq_url = page.url
        print(f"  [MQ] {mq_url}")

        # ── Streambeta redirect detection ─────────────────────────────────────
        # Some zipper URLs resolve to codedew.com/streambeta/ instead of
        # multiquality.  Detect that and hand off immediately.
        if "streambeta" in mq_url:
            print(f"  [STREAMBETA-REDIRECT] detected — switching resolver")
            sb = _sb_resolver or StreambetaResolver(page)
            return sb.resolve_loaded(mq_url, referer=ref)

        # STEP 2 — pick best quality zipper link on multiquality page
        quality_links = self._extract_quality_links()
        if not quality_links:
            print("  [WARN] no quality links on multiquality page")
            return None
        quality_links.sort(key=lambda qh: quality_rank(qh[0]))
        q_prelabel, q_url = quality_links[0]
        print(f"  [QUALITY LINKS] options: {[q for q,_ in quality_links]}  → chose '{q_prelabel}'")

        # STEP 3 — ad_step 1 (scanning / timer page)
        try:
            page.goto(
                q_url,
                wait_until="domcontentloaded",
                timeout=PAGE_TIMEOUT,
                referer=mq_url,
            )
        except Exception as e:
            print(f"  [ERR step3] {e}")
            return None
        page.wait_for_timeout(AD_STEP_WAIT)
        step3_url = page.url

        # STEP 4 — ad_step 2 continuation
        step2_el = page.query_selector("a[href*='ad_step=2']")
        if step2_el:
            step2_url = step2_el.get_attribute("href") or ""
            if step2_url and not step2_url.startswith("http"):
                step2_url = "https://codedew.com" + step2_url
            if step2_url:
                try:
                    page.goto(
                        step2_url,
                        wait_until="domcontentloaded",
                        timeout=PAGE_TIMEOUT,
                        referer=step3_url,
                    )
                except Exception as e:
                    print(f"  [ERR step4] {e}")
        else:
            print("  [INFO] no ad_step=2 link — retrying step 3")
            try:
                page.goto(
                    q_url,
                    wait_until="domcontentloaded",
                    timeout=PAGE_TIMEOUT,
                    referer=mq_url,
                )
            except Exception:
                pass
            page.wait_for_timeout(AD_STEP_WAIT)

        page.wait_for_timeout(2000)
        step4_url = page.url

        # STEP 5 — ziptron link
        ziptron_el = (
            page.query_selector("a[href*='ziptron']") or
            page.query_selector("a[href*='codedew.com/cdn']")
        )
        if not ziptron_el:
            print("  [WARN] no ziptron link found")
            return None
        ziptron_url = ziptron_el.get_attribute("href") or ""
        if not ziptron_url.startswith("http"):
            ziptron_url = "https://codedew.com" + ziptron_url

        try:
            page.goto(
                ziptron_url,
                wait_until="domcontentloaded",
                timeout=PAGE_TIMEOUT,
                referer=step4_url,
            )
        except Exception as e:
            print(f"  [ERR step5] {e}")
            return None

        page.wait_for_timeout(3000)
        # If ziptron auto-submits to liptron via form, help it along
        if "liptron" not in page.url:
            try:
                page.evaluate("const f = document.getElementById('landing'); if(f) f.submit();")
                page.wait_for_timeout(4000)
            except Exception:
                pass
        liptron_url = page.url
        print(f"  [LIPTRON] {liptron_url}")

        # STEP 6 — (title extracted from swift page later)

        # STEP 7 — find swift.multiquality.click iframe
        iframe_src = None
        iframe_el  = page.query_selector("iframe[src*='multiquality']")
        if iframe_el:
            iframe_src = iframe_el.get_attribute("src")
        if not iframe_src:
            html = page.content()
            m = re.search(
                r'<iframe[^>]+src=["\']([^"\']*multiquality[^"\']*)["\']'
                r'|https?://swift\.multiquality\.click/[^\s"\'<>]+',
                html, re.I,
            )
            if m:
                iframe_src = m.group(1) or m.group(0)

        if not iframe_src:
            print("  [WARN] swift.multiquality iframe not found")
            return None
        print(f"  [SWIFT] {iframe_src}")

        # STEP 8 — navigate to swift.multiquality.click
        # A PWTimeout here only means the load *event* stalled — the DOM is often
        # already fully populated, so we warn and keep going rather than abort.
        try:
            page.goto(
                iframe_src,
                wait_until="domcontentloaded",
                timeout=90_000,   # extended to 90 s
                referer=liptron_url,
            )
        except PWTimeout:
            print("  [WARN step8] swift page load timed out — trying with partial DOM")
        except Exception as e:
            print(f"  [ERR step8] {str(e).splitlines()[0]}")
            return None
        page.wait_for_timeout(3000)

        # Extract episode title from swift page <title> tag
        # e.g. "Download Kiteretsu E001 [RareToonsIndia] | RareAnimesIndia"
        try:
            raw = (page.title() or "").strip()
            raw = re.sub(r"(?i)^Download\s*[:\-]?\s*", "", raw)
            raw = re.sub(r"\s*[|].*$", "", raw).strip()
            if raw and len(raw) > 2:
                ep_title = raw
                print(f"  [TITLE] {ep_title}")
        except Exception:
            pass

        # STEP 9 — pick best quality button by label text → href
        pick = self._pick_quality_button()
        if pick:
            q_label, dl_url = pick
            return (q_label, dl_url, iframe_src, ep_title)

        print("  [WARN] no download URL found on swift page")
        return None

    # ── private helpers ───────────────────────────────────────────────────────

    def _extract_quality_links(self) -> "list[tuple[str,str]]":
        """Collect (label, zipper_url) pairs from the multiquality page."""
        results = []
        for link in self.page.query_selector_all("a[href*='zipper']"):
            href = link.get_attribute("href") or ""
            if not href.startswith("http"):
                href = "https://codedew.com" + href

            text = (link.inner_text() or "").strip()
            try:
                parent = (link.evaluate(
                    "el => el.closest('tr,div,li,article')?.innerText || ''"
                ) or "").strip()
            except Exception:
                parent = ""
            combined = (text + " " + parent).lower()

            if "fhd" in combined or "1080" in combined:
                label = "fhd"
            elif "sd" in combined or "480" in combined or "360" in combined:
                label = "sd"
            else:
                label = "hd"
            results.append((label, href))
        return results

    def _pick_quality_button(self) -> "tuple[str,str] | None":
        """
        On swift.multiquality.click each download button is a <a href> with an
        inner <div class="text-lg font-weight-bold">720P HD</div> label.
        We read ONLY the button's own label div — not the whole container —
        to correctly map each groovy URL to its quality tier.

        Returns (quality_label, cdn_url) for the best available quality or None.
        """
        try:
            link_data = self.page.evaluate("""
            () => {
                const out = [];
                document.querySelectorAll('a[href]').forEach(a => {
                    const href = (a.href || '').trim();
                    if (!href.startsWith('http')) return;
                    // Read the bold quality label div INSIDE the button itself
                    const labelEl = a.querySelector('[class*="font-weight-bold"], .text-lg')
                                 || a.querySelector('div');
                    const label = labelEl
                        ? (labelEl.innerText || '').trim()
                        : (a.innerText || '').split('\\n')[0].trim();
                    out.push({ href, label });
                });
                return out;
            }
            """)
        except Exception as e:
            print(f"  [WARN] JS eval error: {e}")
            return None

        qual_map: dict[str, str] = {}
        for item in (link_data or []):
            href = item.get("href", "")
            lab  = item.get("label", "").lower()
            if "groovy.monster" not in href and "/download/" not in href:
                continue
            print(f"    [BTN] label={repr(item.get('label',''))[:30]}  url=...{href[-30:]}")
            if "fhd" in lab or "1080" in lab:
                qual_map.setdefault("fhd", href)
            elif "hd" in lab or "720" in lab:
                qual_map.setdefault("hd",  href)
            elif "sd" in lab or "360" in lab or "480" in lab:
                qual_map.setdefault("sd",  href)
            else:
                # Single-quality episodes labelled "Original" or similar
                qual_map.setdefault("original", href)

        print(f"  [QUALITY MAP] found: {list(qual_map.keys())}")
        for q in QUALITY_PREF:
            if q in qual_map:
                print(f"  [PICK] '{q}'")
                return (q, qual_map[q])

        return None


# ── StreambetaResolver ────────────────────────────────────────────────────────

class StreambetaResolver:
    """
    Navigates the codedew.com/streambeta/ chain used by rareanimes.app.

    Two entry points:
      resolve()        — page is NOT yet loaded (navigates first)
      resolve_loaded() — page is ALREADY on a streambeta URL (called by
                         CodedewResolver when zipper redirects to streambeta)

    Chain:
        streambeta page  →  click V1 quality tab
                         →  click Download button (href="javascript:void(0)")
                         →  intercept XHR/fetch to groovy.monster CDN URL
    """

    _CDN_PATTERNS = ("groovy.monster", "cdn.download", "/dl/", "/get/")
    _MEDIA_RE     = re.compile(r'\.(mp4|mkv|m3u8|webm)(\?|$)', re.I)

    def __init__(self, page):
        self.page = page

    # ── public entry points ───────────────────────────────────────────────────

    def resolve(self, url: str, referer: str = "") -> "tuple[str,str,str,str] | None":
        """Navigate TO a streambeta URL then resolve."""
        page = self.page
        ref  = referer or "https://rareanimes.app/"
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=90_000, referer=ref)
        except PWTimeout:
            print("  [WARN sb-nav] load timed out — continuing")
        except Exception as e:
            print(f"  [ERR sb-nav] {str(e).splitlines()[0]}")
            return None
        print(f"  [STREAMBETA] {page.url}")
        page.wait_for_timeout(2000)
        return self.resolve_loaded(page.url, referer=ref)

    def resolve_loaded(
        self, current_url: str, referer: str = ""
    ) -> "tuple[str,str,str,str] | None":
        """
        Page is ALREADY on streambeta.  Extract CDN URL by:
          1. Clicking the best quality tab (V1 / V2 / V3)
          2. Clicking the Download button
          3. Intercepting the outgoing network request to the CDN
        """
        page     = self.page
        ep_title = self._get_title()
        page.wait_for_timeout(1500)

        # ── set up network interception BEFORE any clicks ──────────────────
        captured: list[str] = []

        def _on_request(req):
            u = req.url
            if self._is_cdn(u):
                captured.append(u)

        def _on_response(resp):
            try:
                u = resp.url
                # Follow redirects: if a 3xx points to a CDN, capture destination
                if resp.status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("location", "")
                    if loc and self._is_cdn(loc):
                        captured.append(loc)
            except Exception:
                pass

        page.on("request",  _on_request)
        page.on("response", _on_response)

        try:
            result = self._click_and_capture(page, current_url, captured, ep_title)
        finally:
            try:
                page.remove_listener("request",  _on_request)
                page.remove_listener("response", _on_response)
            except Exception:
                pass

        return result

    # ── internal helpers ──────────────────────────────────────────────────────

    def _click_and_capture(
        self,
        page,
        origin_url: str,
        captured:   list,
        ep_title:   str,
    ) -> "tuple[str,str,str,str] | None":

        # ── Step A: click best quality version tab ──────────────────────
        version_clicked = self._click_version_tab(page)

        # ── Step B: check DOM for direct CDN link first (fast path) ─────────
        dom_cdn = self._find_cdn_link(page)
        if dom_cdn:
            print(f"  [SB-PICK] (dom) {dom_cdn[:80]}")
            return ("hd", dom_cdn, origin_url, ep_title)

        # ── Step C: click Download button ────────────────────────────
        # Buttons with javascript:void(0) trigger fetch/XHR; we intercept them.
        dl_el = self._find_download_btn(page)
        if dl_el:
            try:
                dl_el.click()
                print("  [SB] clicked Download button")
            except Exception as e:
                print(f"  [WARN sb-click] {str(e).splitlines()[0]}")

        # Wait up to 12 s for an intercepted CDN request
        for _ in range(12):
            if captured:
                break
            page.wait_for_timeout(1000)

        if captured:
            cdn = captured[0]
            print(f"  [SB-PICK] (request) {cdn[:80]}")
            return ("hd", cdn, origin_url, ep_title)

        # ── Step D: page may have navigated — check URL ──────────────────
        if self._is_cdn(page.url):
            print(f"  [SB-PICK] (nav) {page.url[:80]}")
            return ("hd", page.url, origin_url, ep_title)

        # ── Step E: re-scan DOM on final page ─────────────────────────
        cdn2 = self._find_cdn_link(page)
        if cdn2:
            print(f"  [SB-PICK] (dom2) {cdn2[:80]}")
            return ("hd", cdn2, origin_url, ep_title)

        print("  [WARN] StreambetaResolver: no CDN URL found")
        return None

    def _get_title(self) -> str:
        try:
            raw = (self.page.title() or "").strip()
            raw = re.sub(r"(?i)^Download\s*[:\-]?\s*", "", raw)
            raw = re.sub(r"\s*[|].*$", "", raw).strip()
            if raw and len(raw) > 2:
                print(f"  [TITLE] {raw}")
                return raw
        except Exception:
            pass
        return ""

    def _is_cdn(self, url: str) -> bool:
        if not url or not url.startswith("http"):
            return False
        lo = url.lower()
        return any(p in lo for p in self._CDN_PATTERNS) or bool(self._MEDIA_RE.search(lo))

    @staticmethod
    def _click_version_tab(page) -> bool:
        """Try to click the V1 (best quality) tab. Returns True if clicked."""
        selectors = [
            # data attribute variants
            "[data-id='v1']",  "[data-version='v1']",  "[data-tab='v1']",
            "[data-id='1']",   "[data-version='1']",
            # text variants
            "a:has-text('V1')",  "button:has-text('V1')",
            "a:has-text('V 1')", "button:has-text('V 1')",
            # li/tab variants
            "li a:has-text('V1')",
            # class-based (common streambeta theme)
            ".nav-link:has-text('V1')", ".tab-link:has-text('V1')",
        ]
        for sel in selectors:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    el.click()
                    page.wait_for_timeout(2000)
                    print(f"  [SB-VERSION] clicked V1 ({sel})")
                    return True
            except Exception:
                continue
        print("  [SB-VERSION] no V1 tab found — proceeding without clicking")
        return False

    @staticmethod
    def _find_download_btn(page):
        """Return the best Download button element, or None."""
        selectors = [
            "a.btn:has-text('Download')",
            "button.btn:has-text('Download')",
            "a:has-text('Download Now')",
            "a:has-text('Download')",
            "button:has-text('Download')",
            ".download-btn",  ".dl-btn",
            "[id*='download']",
        ]
        for sel in selectors:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    return el
            except Exception:
                continue
        return None

    @staticmethod
    def _find_cdn_link(page) -> "str | None":
        """Scan current page DOM for a direct CDN/media link (not javascript:void)."""
        try:
            urls = page.evaluate("""
            () => {
                const CDN = ['groovy.monster', 'cdn.download', '/dl/', '/get/'];
                const MEDIA = /\\.(mp4|mkv|m3u8|webm)(\\?|$)/i;
                const out = [];
                document.querySelectorAll('a[href]').forEach(a => {
                    const h = (a.href || '').trim();
                    if (!h.startsWith('http')) return;
                    if (CDN.some(c => h.includes(c)) || MEDIA.test(h)) out.push(h);
                });
                document.querySelectorAll('source[src], video[src]').forEach(s => {
                    const h = (s.src || s.getAttribute('src') || '').trim();
                    if (h.startsWith('http')) out.push(h);
                });
                return out;
            }
            """)
            return urls[0] if urls else None
        except Exception:
            return None


# ── Parallel worker ───────────────────────────────────────────────────────────

def _worker_thread(
    episodes_chunk: "list[tuple[int, dict]]",
    output_dir:     Path,
    dry_run:        bool,
    headless:       bool,
    print_lock:     threading.Lock,
    tick_cb=None,
    worker_id:      int = 0,
) -> "list[tuple]":
    """
    Runs in its own thread with its own Playwright+Chromium instance.
    Each chunk is processed sequentially within the worker.
    Returns list of ('ok'|'fail'|'skip', ep_index, id_str, fname|None).
    """
    W = f"W{worker_id}" if worker_id else "W?"
    results: list[tuple] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=headless,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            ctx = browser.new_context(
                user_agent=DOWNLOAD_HEADERS["User-Agent"],
                viewport={"width": 1280, "height": 720},
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
                accept_downloads=True,
            )
            ctx.route("**/*", lambda route: (
                route.abort()
                if any(b in route.request.url for b in BLOCKED_DOMAINS)
                else route.continue_()
            ))
            page         = ctx.new_page()
            resolver     = CodedewResolver(page)
            sb_resolver  = StreambetaResolver(page)

            for i, ep in episodes_chunk:
                if _STOP_FLAG:
                    break
                name     = ep["name"]
                url      = ep["url"]
                show_url = ep.get("show_url", "")

                with print_lock:
                    print(f"\n[EP {i:03d}][{W}] {name}")
                    print(f"         {url[:90]}")

                ext_lower = os.path.splitext(urlparse(url).path)[-1].lower()
                is_direct = (
                    "groovy.monster" in url or
                    ext_lower in {".mp4", ".mkv", ".avi", ".webm"}
                )

                if is_direct:
                    result: "tuple | None" = ("direct", url, "", "")
                elif "codedew.com/zipper" in url or "codedew.com/cdn" in url:
                    result = resolver.resolve(url, referer=show_url, _sb_resolver=sb_resolver)
                elif "codedew.com/streambeta" in url:
                    result = sb_resolver.resolve(url, referer=show_url)
                else:
                    with print_lock:
                        print(f"  [SKIP] Unrecognised link type: {url[:80]}")
                    results.append(("skip", i, name, None))
                    if tick_cb: tick_cb()
                    continue

                if not result:
                    with print_lock:
                        print(f"  [FAIL] Could not resolve: {name}")
                    results.append(("fail", i, _ep_id(name, i), None))
                    if tick_cb: tick_cb()
                    continue

                q_label, dl_url, dl_referer, ep_title = result
                q_display = QUALITY_LABEL.get(q_label, q_label.upper())
                base_name = ep_title if ep_title else name
                ext       = os.path.splitext(urlparse(dl_url).path)[-1] or ".mp4"
                fname     = sanitize(f"{base_name}_{q_display}{ext}")

                with print_lock:
                    print(f"  → [{q_display}] {dl_url[:90]}")

                if dry_run:
                    with print_lock:
                        print(f"  [DRY RUN] would save as: {fname}")
                    results.append(("skip", i, name, fname))
                else:
                    ok = download_file_playwright(
                        ctx, dl_url, output_dir, fname, dl_referer
                    )
                    if ok:
                        results.append(("ok", i, name, fname))
                    else:
                        results.append(("fail", i, _ep_id(ep_title or name, i), fname))

                if tick_cb: tick_cb()

            browser.close()
    except Exception as exc:
        with print_lock:
            print(f"[ERR worker] {exc}")

    return results


# ── Show-page scraper ──────────────────────────────────────────────────────────

def get_episode_links(show_url: str) -> list[dict]:
    """Scrape the show page for episode download links using plain requests.

    Supports:
      - store.animetoonhindi.com  (codedew.com/zipper links)
      - rareanimes.app            (codedew.com/streambeta links)
    """
    from bs4 import BeautifulSoup
    from urllib.parse import urlparse as _up

    host = _up(show_url).netloc.lower().lstrip("www.")
    HEADERS = {
        "User-Agent": DOWNLOAD_HEADERS["User-Agent"],
        "Referer":    show_url,
    }
    try:
        r = requests.get(show_url, headers=HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"  [ERR] Could not fetch show page: {e}")
        return []

    soup    = BeautifulSoup(r.text, "lxml")
    results = []
    seen    = set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not ("codedew.com" in href or "groovy.monster" in href):
            continue
        if any(s in href for s in ["twitter", "instagram", "facebook"]):
            continue
        if href in seen:
            continue
        seen.add(href)
        title = a.get_text(strip=True) or f"Episode_{len(results)+1:03d}"
        results.append({"name": title, "url": href, "show_url": show_url})

    print(f"  Found {len(results)} episode link(s)")
    return results


# ── Master orchestrator ────────────────────────────────────────────────────────

def scrape_and_download(
    show_url:   str,
    output_dir: Path,
    *,
    dry_run:     bool       = False,
    delay:       float      = 2.0,
    ep_start:    int        = 1,
    ep_end:      "int|None" = None,
    headless:    bool       = True,
    workers:     int        = 3,
    on_progress: "callable|None" = None,
):
    global _STOP_FLAG
    _STOP_FLAG = False

    if not _PW_OK:
        print("[ERROR] Playwright not installed.")
        print("  Run: pip install playwright && playwright install chromium")
        return

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*65}")
    print(f"  Show URL   : {show_url}")
    print(f"  Output dir : {output_dir}")
    print(f"  Quality    : 720P HD  →  1080P FHD  →  SD fallback")
    print(f"  Workers    : {workers} parallel browser(s)")
    print(f"  Dry run    : {dry_run}")
    print(f"{'='*65}\n")

    episodes = get_episode_links(show_url)
    if not episodes:
        print("[WARN] No episode links found.")
        return

    total    = len(episodes)
    ep_end_i = min(ep_end, total) if ep_end else total
    episodes = episodes[ep_start - 1: ep_end_i]
    print(f"  Processing episodes {ep_start}–{ep_end_i} of {total}\n")

    # Distribute episodes round-robin across workers so all start immediately
    n_workers = min(workers, len(episodes))
    n_eps = len(episodes)
    chunks: "list[list[tuple[int,dict]]]" = [[] for _ in range(n_workers)]
    for j, (i, ep) in enumerate(zip(range(ep_start, ep_end_i + 1), episodes)):
        chunks[j % n_workers].append((i, ep))

    # Notify GUI of total so it can size the bar
    if on_progress:
        on_progress(0, n_eps)

    # Thread-safe episode completion counter
    _done     = [0]
    _done_lck = threading.Lock()

    def _tick():
        with _done_lck:
            _done[0] += 1
            done = _done[0]
        if on_progress:
            on_progress(done, n_eps)

    print_lock  = threading.Lock()
    all_results: list[tuple] = []

    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        futures = [
            pool.submit(_worker_thread, chunk, output_dir, dry_run, headless, print_lock, _tick, wid + 1)
            for wid, chunk in enumerate(chunks) if chunk
        ]
        for f in as_completed(futures):
            try:
                all_results.extend(f.result())
            except Exception as exc:
                print(f"[ERR] Worker raised: {exc}")

    # Sort by episode index for clean summary
    all_results.sort(key=lambda r: r[1])

    ok_count      = sum(1 for r in all_results if r[0] == "ok")
    fail_count    = sum(1 for r in all_results if r[0] == "fail")
    skip_count    = sum(1 for r in all_results if r[0] == "skip")
    failed_episodes = [r[2] for r in all_results if r[0] == "fail"]

    print(f"\n{'='*65}")
    print(f"  Downloaded successfully : {ok_count}")
    print(f"  Failed                  : {fail_count}")
    if dry_run or skip_count:
        print(f"  Skipped                 : {skip_count}")
    if failed_episodes:
        print(f"\n  Failed episodes:")
        for ep_id in failed_episodes:
            print(f"    - {ep_id}")
    print(f"{'='*65}\n")


# ── CLI entrypoint ─────────────────────────────────────────────────────────────

def main():
    import argparse

    p = argparse.ArgumentParser(
        description="AnimetoonHindi Playwright scraper — downloads HD episodes",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python animetoon_scraper.py https://store.animetoonhindi.com/archives/5768
  python animetoon_scraper.py URL --eps 1-10 --output D:\\scrap
  python animetoon_scraper.py URL --dry-run
  python animetoon_scraper.py URL --visible       # show browser (debug)
""",
    )
    p.add_argument("url")
    p.add_argument("-o", "--output",  default=str(DEFAULT_OUTPUT))
    p.add_argument("--dry-run",       action="store_true",
                   help="List files that would be downloaded without downloading")
    p.add_argument("--eps",           default=None,
                   help="Episode range, e.g. 1-10 or just 5")
    p.add_argument("--delay",         type=float,  default=2.0,
                   help="Seconds to wait between episodes per worker (default 2)")
    p.add_argument("--workers",        type=int,    default=3,
                   help="Number of parallel browser workers (default 3, max recommended 5)")
    p.add_argument("--visible",       action="store_true",
                   help="Show browser window (useful for debugging)")
    args = p.parse_args()

    ep_start, ep_end = 1, None
    if args.eps:
        m = re.match(r"(\d+)(?:\s*[-\u2013]\s*(\d+))?", args.eps)
        if m:
            ep_start = int(m.group(1))
            ep_end   = int(m.group(2)) if m.group(2) else ep_start

    scrape_and_download(
        show_url   = args.url,
        output_dir = Path(args.output),
        dry_run    = args.dry_run,
        delay      = args.delay,
        ep_start   = ep_start,
        ep_end     = ep_end,
        headless   = not args.visible,
        workers    = args.workers,
    )


if __name__ == "__main__":
    main()
