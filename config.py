# ─────────────────────────────────────────────────────────────────────────────
#  config.py  –  Customize ad-filtering and link detection rules here
# ─────────────────────────────────────────────────────────────────────────────

# Extra ad/tracker domains to block (added on top of the built-in list)
AD_DOMAINS = [
    # "example-ad-network.com",
]

# Extra URL keywords that mark a link as an ad (matched against path+query)
AD_KEYWORDS = [
    # "track",
    # "affiliate",
]

# File extensions considered downloadable
# (merged with the built-in defaults: .mp4 .mkv .avi .zip .rar …)
FILE_EXTS = [
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".mp3", ".aac", ".flac", ".opus",
]

# Optional: a regex pattern – any link matching this is treated as a download.
# Set to None to disable.
# Example: only grab links whose URL contains "download" or "dl"
# LINK_PATTERN = r"/(download|dl)/"
LINK_PATTERN = None
