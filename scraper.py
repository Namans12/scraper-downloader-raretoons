#!/usr/bin/env python3
"""
Cartoon Show Scraper & Downloader
Scrapes download links from a given page and downloads them,
automatically filtering out ad/junk links.
"""

import argparse
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from tqdm import tqdm

# ── Load config ──────────────────────────────────────────────────────────────
CONFIG_FILE = Path(__file__).parent / "config.py"
if CONFIG_FILE.exists():
    import importlib.util
    _spec = importlib.util.spec_from_file_location("config", CONFIG_FILE)
    _cfg = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_cfg)
    AD_DOMAINS   = getattr(_cfg, "AD_DOMAINS",   [])
    AD_KEYWORDS  = getattr(_cfg, "AD_KEYWORDS",  [])
    FILE_EXTS    = getattr(_cfg, "FILE_EXTS",    [])
    LINK_PATTERN = getattr(_cfg, "LINK_PATTERN", None)
else:
    AD_DOMAINS = AD_KEYWORDS = FILE_EXTS = []
    LINK_PATTERN = None

# ── Defaults (fallback if config missing) ────────────────────────────────────
_DEFAULT_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".mp3", ".aac", ".flac",
}
_DEFAULT_AD_KEYWORDS = [
    "ad", "ads", "advert", "banner", "popup", "pop-up", "sponsor",
    "promo", "click", "survey", "offer", "prize", "winner",
]
_DEFAULT_AD_DOMAINS = [
    "doubleclick.net", "googlesyndication.com", "adnxs.com",
    "openx.net", "pubmatic.com", "rubiconproject.com",
    "taboola.com", "outbrain.com", "exoclick.com", "trafficjunky.com",
    "juicyads.com", "hilltopads.net", "propellerads.com",
    "adsterra.com", "popcash.net", "popads.net", "clickadu.com",
]

FILE_EXTS   = set(FILE_EXTS)   | _DEFAULT_EXTS
AD_DOMAINS  = list(set(AD_DOMAINS)  | set(_DEFAULT_AD_DOMAINS))
AD_KEYWORDS = list(set(AD_KEYWORDS) | set(_DEFAULT_AD_KEYWORDS))

# ── Helpers ───────────────────────────────────────────────────────────────────

# Can be set to True by the GUI to abort a running scrape
_STOP_FLAG = False

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def is_ad_link(url: str) -> bool:
    """Return True if the URL looks like an ad/junk link."""
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    path   = parsed.path.lower()
    full   = url.lower()

    # block known ad domains
    if any(ad in domain for ad in AD_DOMAINS):
        return True
    # block URLs containing ad keywords
    if any(kw in path or kw in (parsed.query or "") for kw in AD_KEYWORDS):
        return True
    # block javascript: / data: / mailto:
    if parsed.scheme in ("javascript", "data", "mailto", "tel", ""):
        return True
    return False


def is_download_link(url: str) -> bool:
    """Return True if the URL likely points to a downloadable file."""
    path = urlparse(url).path.lower()
    # custom regex pattern from config
    if LINK_PATTERN and re.search(LINK_PATTERN, url, re.IGNORECASE):
        return True
    ext = os.path.splitext(path)[-1]
    return ext in FILE_EXTS


def fetch_page(url: str, session: requests.Session) -> BeautifulSoup | None:
    try:
        resp = session.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "html.parser")
    except requests.RequestException as e:
        print(f"  [ERROR] Could not fetch {url}: {e}")
        return None


def extract_links(soup: BeautifulSoup, base_url: str) -> list[dict]:
    """Extract all href/src links from a page."""
    raw = set()

    # <a href>
    for tag in soup.find_all("a", href=True):
        raw.add(urljoin(base_url, tag["href"].strip()))

    # <source src> / <video src> (sometimes embedded players)
    for tag in soup.find_all(["source", "video", "audio", "iframe"], src=True):
        raw.add(urljoin(base_url, tag["src"].strip()))

    # data-src / data-href attributes (lazy-loaded)
    for tag in soup.find_all(True):
        for attr in ("data-src", "data-href", "data-url", "data-link"):
            val = tag.get(attr, "").strip()
            if val:
                raw.add(urljoin(base_url, val))

    results = []
    for url in raw:
        if is_ad_link(url):
            continue
        link_type = "download" if is_download_link(url) else "page"
        results.append({"url": url, "type": link_type})

    return results


def sanitize_filename(url: str) -> str:
    name = urlparse(url).path.split("/")[-1] or "download"
    # remove awkward characters
    name = re.sub(r'[<>:"/\\|?*]', "_", name)
    return name or "file"


def download_file(url: str, dest_dir: Path, session: requests.Session,
                  retries: int = 3) -> bool:
    filename = sanitize_filename(url)
    dest = dest_dir / filename

    if dest.exists():
        print(f"  [SKIP] Already exists: {filename}")
        return True

    for attempt in range(1, retries + 1):
        try:
            with session.get(url, headers=HEADERS, stream=True, timeout=30) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0))
                with open(dest, "wb") as f, tqdm(
                    desc=f"  {filename}",
                    total=total,
                    unit="B",
                    unit_scale=True,
                    unit_divisor=1024,
                    leave=False,
                ) as bar:
                    for chunk in r.iter_content(chunk_size=1024 * 64):
                        if chunk:
                            f.write(chunk)
                            bar.update(len(chunk))
            print(f"  [OK] {filename}")
            return True
        except requests.RequestException as e:
            print(f"  [RETRY {attempt}/{retries}] {filename}: {e}")
            time.sleep(2 * attempt)
            if dest.exists():
                dest.unlink()

    print(f"  [FAIL] Could not download {url}")
    return False


def try_ytdlp(url: str, dest_dir: Path) -> bool:
    """Try yt-dlp for streaming / embedded video links."""
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        return False

    try:
        ydl_opts = {
            "outtmpl": str(dest_dir / "%(title)s.%(ext)s"),
            "quiet": False,
            "noplaylist": True,
        }
        with __import__("yt_dlp").YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        return True
    except Exception:
        return False


# ── Core logic ────────────────────────────────────────────────────────────────

def scrape_and_download(
    start_url: str,
    output_dir: Path,
    *,
    follow_pages: bool = False,
    max_depth: int = 1,
    dry_run: bool = False,
    use_ytdlp: bool = False,
    delay: float = 1.0,
):
    global _STOP_FLAG
    _STOP_FLAG = False

    session = requests.Session()
    output_dir.mkdir(parents=True, exist_ok=True)

    visited_pages: set[str] = set()
    to_visit: list[tuple[str, int]] = [(start_url, 0)]   # (url, depth)
    all_downloads: list[str] = []

    print(f"\n{'='*60}")
    print(f"  Starting URL : {start_url}")
    print(f"  Output dir   : {output_dir}")
    print(f"  Dry run      : {dry_run}")
    print(f"  Follow pages : {follow_pages} (max depth {max_depth})")
    print(f"{'='*60}\n")

    while to_visit:
        if _STOP_FLAG:
            print("\n[STOPPED] Scrape aborted by user.")
            break

        page_url, depth = to_visit.pop(0)

        if page_url in visited_pages:
            continue
        visited_pages.add(page_url)

        print(f"[PAGE] {page_url}")
        soup = fetch_page(page_url, session)
        if soup is None:
            continue

        links = extract_links(soup, page_url)
        dl_links  = [l for l in links if l["type"] == "download"]
        page_links = [l for l in links if l["type"] == "page"]

        print(f"  Found {len(dl_links)} download link(s), "
              f"{len(page_links)} other page link(s)")

        # ── Download files ───────────────────────────────────────────────
        for link in dl_links:
            url = link["url"]
            all_downloads.append(url)
            if dry_run:
                print(f"  [DRY] {url}")
                continue

            downloaded = download_file(url, output_dir, session)
            if not downloaded and use_ytdlp:
                print(f"  [yt-dlp] Trying yt-dlp for {url}")
                try_ytdlp(url, output_dir)

            time.sleep(delay)

        # ── Follow sub-pages (optional) ──────────────────────────────────
        if follow_pages and depth < max_depth:
            base_domain = urlparse(start_url).netloc
            for link in page_links:
                lurl = link["url"]
                if urlparse(lurl).netloc == base_domain and lurl not in visited_pages:
                    to_visit.append((lurl, depth + 1))

    print(f"\n{'='*60}")
    print(f"  Total download links found : {len(all_downloads)}")
    if dry_run:
        print("  (Dry run – nothing was downloaded)")
    print(f"{'='*60}\n")


# ── CLI entry point ───────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Cartoon site scraper & downloader – skips ads automatically.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Download all files linked from a single episode page
  python scraper.py https://example.com/show/episode-1

  # Scrape the show index page and follow episode sub-pages (depth 1)
  python scraper.py https://example.com/show/ --follow --depth 1

  # Just see what links would be downloaded (no actual download)
  python scraper.py https://example.com/show/episode-1 --dry-run

  # Save to a custom folder
  python scraper.py https://example.com/show/episode-1 -o "D:/Cartoons/ShowName"

  # Try yt-dlp for embedded/streaming video links as well
  python scraper.py https://example.com/show/episode-1 --ytdlp
""",
    )

    parser.add_argument("url",             help="Page URL to scrape")
    parser.add_argument("-o", "--output",  default=r"D:\scrap",
                        help="Output directory (default: D:\\scrap)")
    parser.add_argument("--follow",        action="store_true",
                        help="Follow links on the same domain to find more downloads")
    parser.add_argument("--depth",         type=int, default=1,
                        help="Max depth when --follow is used (default: 1)")
    parser.add_argument("--dry-run",       action="store_true",
                        help="List download links without downloading anything")
    parser.add_argument("--ytdlp",         action="store_true",
                        help="Also attempt yt-dlp for streaming/embedded links")
    parser.add_argument("--delay",         type=float, default=1.0,
                        help="Seconds to wait between downloads (default: 1.0)")

    args = parser.parse_args()

    scrape_and_download(
        start_url  = args.url,
        output_dir = Path(args.output),
        follow_pages = args.follow,
        max_depth  = args.depth,
        dry_run    = args.dry_run,
        use_ytdlp  = args.ytdlp,
        delay      = args.delay,
    )


if __name__ == "__main__":
    main()
