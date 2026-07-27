# Cartoon Scraper & Downloader

A Python CLI tool that scrapes a cartoon website page for download links,
automatically filters out ad/tracker junk, and downloads the real files.

---

## Quick Start

### 1. Install dependencies
```
pip install -r requirements.txt
```

### 2. Run
```
python scraper.py <URL> [options]
```

---

## Examples

```bash
# Download all files from a single episode page
python scraper.py https://example.com/show/episode-1

# Scrape a show index page and follow episode links automatically
python scraper.py https://example.com/show/ --follow --depth 1

# Just list what would be downloaded (no actual download)
python scraper.py https://example.com/show/episode-1 --dry-run

# Save to a custom folder
python scraper.py https://example.com/show/episode-1 -o "D:/Cartoons/ShowName"

# Also try yt-dlp for embedded/streaming video links
python scraper.py https://example.com/show/episode-1 --ytdlp

# Slow things down to avoid being rate-limited (2 seconds between downloads)
python scraper.py https://example.com/show/ --follow --delay 2
```

---

## All Options

| Flag | Default | Description |
|------|---------|-------------|
| `url` | *(required)* | The page URL to scrape |
| `-o / --output` | `./downloads` | Folder to save files into |
| `--follow` | off | Follow same-domain links to find more downloads |
| `--depth N` | `1` | How many levels deep to follow when `--follow` is on |
| `--dry-run` | off | Print links without downloading anything |
| `--ytdlp` | off | Try yt-dlp for embedded/streaming video links |
| `--delay N` | `1.0` | Seconds to wait between each download |

---

## Customization

Edit **`config.py`** to:
- Add extra ad domains/keywords to block
- Add or remove file extensions that count as downloads
- Set a custom URL regex pattern to detect download links

---

## Notes

- Files that already exist in the output folder are skipped automatically.
- Failed downloads are retried up to 3 times.
- If a site uses Google Drive / Mega links use `--ytdlp` flag or download those manually.

## Branches

| Branch | Date | Ahead | Contents |
|---|---|---|---|
| `master` *(default)* | 2026-03-03 | — | Current |
| `New` | 2026-03-03 | +1 | GUI rework — a single commit touching only `gui.py`, +259/−20 |

`New` roughly doubles the GUI code. Same day as `master`'s tip; never merged.

## Related Repositories

| Repo | Relationship |
|---|---|
| [`torrent-extractor`](https://github.com/Namans12/torrent-extractor) | Chrome extension that collects magnet and torrent links while browsing |
| [`videolyzer-dashboard`](https://github.com/Namans12/videolyzer-dashboard) | Video analysis with a `libtorrent` streaming server |
| [`4K-Videolyzer`](https://github.com/Namans12/4K-Videolyzer) | Compares two encodes of the same title to decide which is better quality |
