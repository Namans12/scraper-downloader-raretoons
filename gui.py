#!/usr/bin/env python3
"""
Cartoon Scraper – GUI
Auto-detects AnimetoonHindi URLs and uses the dedicated scraper
with 720p/1080p quality selection and episode-range support.
"""

import importlib
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import *
from tkinter import filedialog, scrolledtext, ttk

# ── Path setup ────────────────────────────────────────────────────────────────
_here = Path(__file__).parent
_venv_site = _here / ".venv" / "Lib" / "site-packages"
if _venv_site.exists() and str(_venv_site) not in sys.path:
    sys.path.insert(0, str(_venv_site))
sys.path.insert(0, str(_here))

try:
    import requests       # noqa: F401
    from bs4 import BeautifulSoup  # noqa: F401
    from tqdm import tqdm          # noqa: F401
    _DEPS_OK = True
except ImportError:
    _DEPS_OK = False

import scraper           as _sc
import animetoon_scraper as _atsc

# ── Theme ─────────────────────────────────────────────────────────────────────
BG      = "#1e1e2e"
SURFACE = "#2a2a3d"
ACCENT  = "#7c6bff"
ACCENT2 = "#56cfb2"
YELLOW  = "#f9e2af"
FG      = "#cdd6f4"
FG_DIM  = "#888ba8"
RED     = "#f38ba8"
GREEN   = "#a6e3a1"
FONT    = ("Segoe UI", 10)
FONT_B  = ("Segoe UI", 10, "bold")
MONO    = ("Consolas", 9)

ANIMETOON_HOSTS = {"store.animetoonhindi.com", "rareanimes.app"}
YOUTUBE_HOSTS   = {"youtube.com", "youtu.be", "www.youtube.com", "music.youtube.com"}

# Resolution → yt-dlp format string
YT_FORMATS = {
    "Best (auto)":   "bestvideo+bestaudio/best",
    "4K  (2160p)":   "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
    "1440p":         "bestvideo[height<=1440]+bestaudio/best[height<=1440]",
    "1080p":         "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
    "720p":          "bestvideo[height<=720]+bestaudio/best[height<=720]",
    "480p":          "bestvideo[height<=480]+bestaudio/best[height<=480]",
    "360p":          "bestvideo[height<=360]+bestaudio/best[height<=360]",
    "Audio only":    "bestaudio/best",
}


def is_animetoon(url: str) -> bool:
    return any(h in url.lower() for h in ANIMETOON_HOSTS)


def is_youtube(url: str) -> bool:
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc.lower().lstrip("www.") in YOUTUBE_HOSTS
    except Exception:
        return False


# ── GUI ───────────────────────────────────────────────────────────────────────
class ScraperGUI:
    def __init__(self, root: Tk):
        self.root = root
        self.root.title("Cartoon Scraper & Downloader")
        self.root.configure(bg=BG)
        self.root.resizable(True, True)
        self.root.minsize(700, 580)

        self._running  = False
        self._thread: threading.Thread | None = None
        self._yt_proc:  subprocess.Popen | None = None

        self._build_ui()
        self._center_window(800, 680)

    # ── Build layout ──────────────────────────────────────────────────────────
    def _build_ui(self):
        r = self.root

        # top accent strip
        Frame(r, bg=ACCENT, height=4).pack(fill=X)

        # title
        Label(r, text="  Cartoon Scraper & Downloader",
              bg=BG, fg=FG, font=("Segoe UI", 13, "bold"), anchor=W, pady=8
              ).pack(fill=X, padx=10)

        # mode badge
        self.mode_var = StringVar(value="⚙  General mode")
        self.mode_label = Label(r, textvariable=self.mode_var,
                                bg=BG, fg=FG_DIM,
                                font=("Segoe UI", 9), anchor=W)
        self.mode_label.pack(fill=X, padx=14)

        Frame(r, bg=SURFACE, height=1).pack(fill=X, padx=12, pady=(6, 0))

        # ── URL row ───────────────────────────────────────────────────────────
        row1 = Frame(r, bg=BG)
        row1.pack(fill=X, padx=12, pady=(10, 4))
        Label(row1, text="Page URL", bg=BG, fg=FG_DIM, font=FONT,
              width=11, anchor=W).pack(side=LEFT)
        self.url_var = StringVar()
        self.url_var.trace_add("write", self._on_url_change)
        url_e = Entry(row1, textvariable=self.url_var,
                      bg=SURFACE, fg=FG, insertbackground=FG,
                      relief=FLAT, font=FONT, bd=0)
        url_e.pack(side=LEFT, fill=X, expand=True, ipady=5)
        url_e.bind("<Return>", lambda e: self._start())

        # ── Save-to row ───────────────────────────────────────────────────────
        row2 = Frame(r, bg=BG)
        row2.pack(fill=X, padx=12, pady=4)
        Label(row2, text="Save to", bg=BG, fg=FG_DIM, font=FONT,
              width=11, anchor=W).pack(side=LEFT)
        self.out_var = StringVar(value=r"D:\scrap")
        Entry(row2, textvariable=self.out_var,
              bg=SURFACE, fg=FG, insertbackground=FG,
              relief=FLAT, font=FONT, bd=0
              ).pack(side=LEFT, fill=X, expand=True, ipady=5, padx=(0, 6))
        Button(row2, text="Browse", command=self._browse,
               bg=SURFACE, fg=FG, activebackground=ACCENT,
               activeforeground="white", relief=FLAT,
               font=FONT, padx=10, cursor="hand2").pack(side=LEFT)

        Frame(r, bg=SURFACE, height=1).pack(fill=X, padx=12, pady=8)

        # ── AnimetoonHindi panel (shown only for that site) ───────────────────
        self.at_frame = Frame(r, bg=BG)
        Label(self.at_frame, text="Quality", bg=BG, fg=FG_DIM,
              font=FONT, width=11, anchor=W).pack(side=LEFT)
        Label(self.at_frame, text="720p HD  →  1080p FHD fallback",
              bg=BG, fg=YELLOW, font=FONT_B).pack(side=LEFT, padx=(0, 24))
        Label(self.at_frame, text="Episodes", bg=BG, fg=FG_DIM,
              font=FONT).pack(side=LEFT)
        self.eps_var = StringVar(value="all")
        Entry(self.at_frame, textvariable=self.eps_var,
              bg=SURFACE, fg=FG, insertbackground=FG,
              relief=FLAT, font=FONT, bd=0, width=10
              ).pack(side=LEFT, ipady=4, padx=(6, 6))
        Label(self.at_frame, text="all  or  1-10  or  5",
              bg=BG, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=LEFT, padx=(0, 16))
        self.headless_var = BooleanVar(value=True)
        Checkbutton(self.at_frame, text="Headless browser", variable=self.headless_var,
                    bg=BG, fg=FG, selectcolor=ACCENT,
                    activebackground=BG, activeforeground=FG,
                    font=FONT, cursor="hand2").pack(side=LEFT)

        # ── YouTube panel (shown only for youtube.com / youtu.be) ─────────────
        self.yt_frame = Frame(r, bg=BG)

        Label(self.yt_frame, text="Resolution", bg=BG, fg=FG_DIM,
              font=FONT, width=11, anchor=W).pack(side=LEFT)
        self.yt_res_var = StringVar(value="720p")
        res_cb = ttk.Combobox(
            self.yt_frame, textvariable=self.yt_res_var,
            values=list(YT_FORMATS.keys()),
            state="readonly", width=16, font=FONT,
        )
        res_cb.pack(side=LEFT, padx=(0, 22))

        self.yt_audio_var = BooleanVar(value=False)
        Checkbutton(self.yt_frame, text="Audio only (MP3)",
                    variable=self.yt_audio_var,
                    bg=BG, fg=FG, selectcolor=ACCENT,
                    activebackground=BG, activeforeground=FG,
                    font=FONT, cursor="hand2",
                    command=self._yt_audio_toggle).pack(side=LEFT, padx=(0, 20))

        self.yt_playlist_var = BooleanVar(value=True)
        Checkbutton(self.yt_frame, text="Treat as playlist",
                    variable=self.yt_playlist_var,
                    bg=BG, fg=FG, selectcolor=ACCENT,
                    activebackground=BG, activeforeground=FG,
                    font=FONT, cursor="hand2").pack(side=LEFT)

        # Style combobox to match dark theme
        style2 = ttk.Style()
        style2.theme_use("default")
        style2.configure("TCombobox",
                         fieldbackground=SURFACE, background=SURFACE,
                         foreground=FG, selectbackground=ACCENT,
                         selectforeground="white", arrowcolor=FG)

        # shared dry-run + delay row (used by animetoon panel)
        self.at_opts = Frame(r, bg=BG)
        self.dryrun_var  = BooleanVar(value=False)
        self.delay_var   = DoubleVar(value=1.5)
        self.workers_var = IntVar(value=3)

        def _chk(parent, text, var, tip=""):
            f = Frame(parent, bg=BG)
            Checkbutton(f, text=text, variable=var,
                        bg=BG, fg=FG, selectcolor=ACCENT,
                        activebackground=BG, activeforeground=FG,
                        font=FONT, cursor="hand2").pack(side=LEFT)
            if tip:
                Label(f, text=f"({tip})", bg=BG, fg=FG_DIM,
                      font=("Segoe UI", 8)).pack(side=LEFT, padx=(0, 4))
            return f

        _chk(self.at_opts, "Dry run", self.dryrun_var).pack(side=LEFT, padx=(0, 18))
        Label(self.at_opts, text="Delay (s)", bg=BG, fg=FG_DIM, font=FONT
              ).pack(side=LEFT)
        Spinbox(self.at_opts, from_=0, to=10, increment=0.5,
                textvariable=self.delay_var, width=4,
                bg=SURFACE, fg=FG, buttonbackground=SURFACE,
                relief=FLAT, font=FONT, format="%.1f").pack(side=LEFT, padx=(4, 18))
        Label(self.at_opts, text="Workers", bg=BG, fg=FG_DIM, font=FONT
              ).pack(side=LEFT)
        Spinbox(self.at_opts, from_=1, to=5, textvariable=self.workers_var,
                width=2, bg=SURFACE, fg=FG, buttonbackground=SURFACE,
                relief=FLAT, font=FONT).pack(side=LEFT, padx=(4, 0))
        Label(self.at_opts, text="(parallel browsers)",
              bg=BG, fg=FG_DIM, font=("Segoe UI", 8)).pack(side=LEFT, padx=(4, 0))

        # ── General options row ───────────────────────────────────────────────
        self.gen_frame = Frame(r, bg=BG)
        self.gen_frame.pack(fill=X, padx=12, pady=(0, 4))

        self.follow_var = BooleanVar(value=False)
        self.ytdlp_var  = BooleanVar(value=False)
        self.depth_var  = IntVar(value=1)

        _chk(self.gen_frame, "Follow sub-pages", self.follow_var,
             "crawl episode list").pack(side=LEFT, padx=(0, 14))
        _chk(self.gen_frame, "Dry run", self.dryrun_var,
             "no download").pack(side=LEFT, padx=(0, 14))
        _chk(self.gen_frame, "yt-dlp fallback", self.ytdlp_var,
             "streaming links").pack(side=LEFT, padx=(0, 18))
        Label(self.gen_frame, text="Depth", bg=BG, fg=FG_DIM, font=FONT
              ).pack(side=LEFT)
        Spinbox(self.gen_frame, from_=1, to=5, textvariable=self.depth_var,
                width=3, bg=SURFACE, fg=FG, buttonbackground=SURFACE,
                relief=FLAT, font=FONT).pack(side=LEFT, padx=(4, 14))
        Label(self.gen_frame, text="Delay (s)", bg=BG, fg=FG_DIM, font=FONT
              ).pack(side=LEFT)
        Spinbox(self.gen_frame, from_=0, to=10, increment=0.5,
                textvariable=self.delay_var, width=4,
                bg=SURFACE, fg=FG, buttonbackground=SURFACE,
                relief=FLAT, font=FONT, format="%.1f").pack(side=LEFT, padx=(4, 0))

        Frame(r, bg=SURFACE, height=1).pack(fill=X, padx=12, pady=6)

        # ── Buttons ───────────────────────────────────────────────────────────
        btn_row = Frame(r, bg=BG)
        btn_row.pack(fill=X, padx=12, pady=(0, 8))

        self.start_btn = Button(btn_row, text="▶  Start Download",
                                command=self._start,
                                bg=ACCENT, fg="white",
                                activebackground="#6457d4",
                                activeforeground="white",
                                relief=FLAT, font=FONT_B,
                                padx=18, pady=6, cursor="hand2")
        self.start_btn.pack(side=LEFT)

        self.stop_btn = Button(btn_row, text="⏹  Stop",
                               command=self._stop,
                               bg=SURFACE, fg=RED,
                               activebackground=RED, activeforeground="white",
                               relief=FLAT, font=FONT_B,
                               padx=18, pady=6, cursor="hand2",
                               state=DISABLED)
        self.stop_btn.pack(side=LEFT, padx=8)

        Button(btn_row, text="🗑  Clear log", command=self._clear_log,
               bg=SURFACE, fg=FG_DIM, activebackground=SURFACE,
               activeforeground=FG, relief=FLAT, font=FONT,
               padx=12, pady=6, cursor="hand2").pack(side=LEFT)

        Button(btn_row, text="📂  Open folder", command=self._open_folder,
               bg=SURFACE, fg=FG_DIM, activebackground=SURFACE,
               activeforeground=FG, relief=FLAT, font=FONT,
               padx=12, pady=6, cursor="hand2").pack(side=RIGHT)

        # ── Progress bar ──────────────────────────────────────────────────────
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TProgressbar", troughcolor=SURFACE,
                        background=ACCENT, thickness=6)
        self.progress = ttk.Progressbar(r, mode="determinate", maximum=100)
        self.progress.pack(fill=X, padx=12, pady=(0, 4))

        # ── Log ───────────────────────────────────────────────────────────────
        self.log = scrolledtext.ScrolledText(
            r, bg=SURFACE, fg=FG, font=MONO, relief=FLAT, bd=0,
            wrap=WORD, insertbackground=FG, state=DISABLED,
        )
        self.log.pack(fill=BOTH, expand=True, padx=12, pady=(0, 10))
        self.log.tag_config("ok",   foreground=GREEN)
        self.log.tag_config("err",  foreground=RED)
        self.log.tag_config("info", foreground=ACCENT2)
        self.log.tag_config("dim",  foreground=FG_DIM)
        self.log.tag_config("ep",   foreground=YELLOW)

        # ── Status bar ────────────────────────────────────────────────────────
        self.status_var = StringVar(value="Ready")
        Label(r, textvariable=self.status_var, bg=BG, fg=FG_DIM,
              font=("Segoe UI", 8), anchor=W).pack(fill=X, padx=14, pady=(0, 4))

        if not _DEPS_OK:
            self._log("⚠  Dependencies missing – run: pip install -r requirements.txt\n", "err")

    # ── YouTube helpers ────────────────────────────────────────────────────────
    def _yt_audio_toggle(self):
        """When Audio only is ticked, force resolution selector to Audio only."""
        if self.yt_audio_var.get():
            self.yt_res_var.set("Audio only")
        else:
            if self.yt_res_var.get() == "Audio only":
                self.yt_res_var.set("720p")

    # ── URL auto-detect ───────────────────────────────────────────────────────
    def _on_url_change(self, *_):
        url = self.url_var.get()
        if is_youtube(url):
            self.mode_var.set("▶  YouTube mode  ·  yt-dlp downloader")
            self.mode_label.configure(fg=RED)
            self.at_frame.pack_forget()
            self.at_opts.pack_forget()
            self.gen_frame.pack_forget()
            self.yt_frame.pack(fill=X, padx=12, pady=(0, 4))
            # auto-tick playlist checkbox if URL looks like a playlist
            self.yt_playlist_var.set("list=" in url or "/playlist" in url)
        elif is_animetoon(url):
            self.mode_var.set("🎌  AnimetoonHindi mode  ·  720p HD preferred, 1080p FHD fallback")
            self.mode_label.configure(fg=YELLOW)
            self.yt_frame.pack_forget()
            self.gen_frame.pack_forget()
            self.at_frame.pack(fill=X, padx=12, pady=(0, 4))
            self.at_opts.pack(fill=X, padx=12, pady=(0, 4))
        else:
            self.mode_var.set("⚙  General mode")
            self.mode_label.configure(fg=FG_DIM)
            self.at_frame.pack_forget()
            self.at_opts.pack_forget()
            self.yt_frame.pack_forget()
            self.gen_frame.pack(fill=X, padx=12, pady=(0, 4))

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _center_window(self, w, h):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.out_var.get())
        if d:
            self.out_var.set(d)

    def _open_folder(self):
        p = Path(self.out_var.get())
        p.mkdir(parents=True, exist_ok=True)
        os.startfile(str(p))

    def _clear_log(self):
        self.log.configure(state=NORMAL)
        self.log.delete("1.0", END)
        self.log.configure(state=DISABLED)

    def _log(self, msg: str, tag: str = ""):
        self.log.configure(state=NORMAL)
        self.log.insert(END, msg, tag)
        self.log.see(END)
        self.log.configure(state=DISABLED)

    def _set_status(self, msg: str):
        self.status_var.set(msg)

    def _make_writer(self, default_tag: str):
        gui = self

        class _W:
            def __init__(self):
                self._buf = ""

            @staticmethod
            def _tag_for(lo: str) -> str:
                if "[ok]"     in lo or "✅" in lo:                          return "ok"
                if "[ep "     in lo or "][w" in lo:                         return "ep"
                if "[fail]"   in lo or "[error]" in lo or "[err " in lo:   return "err"
                if "[retry"   in lo or "[warn]"  in lo:                     return "err"
                if "[skip]"   in lo or "[dry run]" in lo:                   return "dim"
                if "[title]"  in lo:                                        return "ep"
                if "→ ["      in lo or "downloading" in lo:                 return "info"
                if "[pick]"   in lo or "→ selected" in lo or "available" in lo: return "info"
                if "[mq]"     in lo or "[liptron]" in lo or "[swift]" in lo: return "dim"
                if "[quality" in lo or "[btn]" in lo:                       return "dim"
                if "====" in lo or "────" in lo:                            return "dim"
                if "[download]" in lo:                                      return "info"
                if "[youtube]" in lo or "[info]" in lo:                    return "dim"
                if "warning:" in lo:                                        return "err"
                if "error:" in lo:                                          return "err"
                return ""

            def write(self, msg: str):
                self._buf += msg
                while "\n" in self._buf:
                    line, self._buf = self._buf.split("\n", 1)
                    if not line:
                        gui.root.after(0, gui._log, "\n", "dim")
                        continue
                    tag = default_tag or _W._tag_for(line.lower())
                    gui.root.after(0, gui._log, line + "\n", tag)

            def flush(self):
                if self._buf.strip():
                    tag = default_tag or _W._tag_for(self._buf.lower())
                    gui.root.after(0, gui._log, self._buf + "\n", tag)
                self._buf = ""

        return _W()

    # ── Start / Stop ──────────────────────────────────────────────────────────
    def _start(self):
        url = self.url_var.get().strip()
        if not url:
            self._log("⚠  Please enter a URL.\n", "err")
            return
        if self._running:
            return

        self._running = True
        self.start_btn.configure(state=DISABLED)
        self.stop_btn.configure(state=NORMAL)
        self.progress["value"] = 0
        self.progress["maximum"] = 100
        self._set_status("Running…")

        self._old_out = sys.stdout
        self._old_err = sys.stderr
        sys.stdout = self._make_writer("")
        sys.stderr = self._make_writer("err")

        self._log(f"\n{'─'*65}\n", "dim")
        self._log(f"  URL    : {url}\n", "info")
        self._log(f"  Output : {self.out_var.get()}\n", "info")
        if is_youtube(url):
            res = self.yt_res_var.get()
            self._log(f"  Mode   : YouTube  ({res})\n", "info")
            self._log(f"  Playlist: {'yes' if self.yt_playlist_var.get() else 'no — single video'}\n", "info")
        elif is_animetoon(url):
            self._log(f"  Mode   : AnimetoonHindi  (720p HD → 1080p FHD)\n", "info")
            self._log(f"  Eps    : {self.eps_var.get()}\n", "info")
            self._log(f"  Workers: {self.workers_var.get()}\n", "info")
        self._log(f"{'─'*65}\n\n", "dim")

        self._thread = threading.Thread(target=self._worker, args=(url,), daemon=True)
        self._thread.start()

    def _worker(self, url: str):
        try:
            if is_youtube(url):
                self._run_youtube(url)
            elif is_animetoon(url):
                self._run_animetoon(url)
            else:
                self._run_general(url)
            self.root.after(0, self._log, "\n✅  Done!\n", "ok")
            self.root.after(0, self._set_status, "Done")
        except Exception as exc:
            import traceback
            tb = traceback.format_exc()
            self.root.after(0, self._log, f"\n❌  {exc}\n{tb}\n", "err")
            self.root.after(0, self._set_status, f"Error: {exc}")
        finally:
            sys.stdout = self._old_out
            sys.stderr = self._old_err
            self.root.after(0, self._finish)

    def _run_youtube(self, url: str):
        """Download a YouTube video or playlist via yt-dlp subprocess."""
        res_label = self.yt_res_var.get()
        is_audio  = self.yt_audio_var.get() or res_label == "Audio only"
        fmt       = YT_FORMATS.get(res_label, YT_FORMATS["720p"])
        out_dir   = Path(self.out_var.get()) / "youtube"
        out_dir.mkdir(parents=True, exist_ok=True)
        archive   = str(out_dir / "yt-archive.txt")

        # yt-dlp lives inside our venv
        python = str(Path(sys.executable))
        # If gui.py is launched via pythonw the venv python is alongside
        venv_py = Path(_here / ".venv" / "Scripts" / "python.exe")
        if venv_py.exists():
            python = str(venv_py)

        # Filename template: numbered for playlists, plain for single videos
        is_playlist = self.yt_playlist_var.get()
        tmpl = (
            str(out_dir / "%(playlist_index)03d - %(title)s.%(ext)s")
            if is_playlist else
            str(out_dir / "%(title)s.%(ext)s")
        )

        cmd = [python, "-m", "yt_dlp", "--no-mtime"]
        cmd += ["--js-runtimes", "node"]
        cmd += ["--download-archive", archive]
        cmd += ["-o", tmpl]

        if is_playlist:
            cmd.append("--yes-playlist")
        else:
            cmd.append("--no-playlist")

        if is_audio:
            cmd += ["-f", "bestaudio/best",
                    "--extract-audio", "--audio-format", "mp3",
                    "--audio-quality", "0"]
        else:
            cmd += ["-f", fmt, "--merge-output-format", "mp4"]

        cmd.append(url)

        self.root.after(0, self._log,
            f"  Command: yt-dlp -f \"{fmt}\" ...\n", "dim")

        # ── Run subprocess, stream output line-by-line ────────────────────────
        _pct_re     = re.compile(r'\[(download)\]\s+([\d.]+)%')
        _item_re    = re.compile(r'Downloading item (\d+) of (\d+)')
        _dest_re    = re.compile(r'\[download\] Destination: (.+)')
        _already_re = re.compile(r'\[download\] (.+) has already been downloaded')

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            self._yt_proc = proc

            total_items = 0
            for raw_line in proc.stdout:
                line = raw_line.rstrip()
                if not line:
                    continue

                # ── progress bar update ───────────────────────────────────────
                m_item = _item_re.search(line)
                if m_item:
                    cur, total_items = int(m_item.group(1)), int(m_item.group(2))
                    def _upd_item(c=cur, t=total_items):
                        self.progress["maximum"] = t
                        self.progress["value"]   = max(0, c - 1)
                        self._set_status(f"Video {c} / {t}")
                    self.root.after(0, _upd_item)

                m_pct = _pct_re.search(line)
                if m_pct and total_items <= 1:
                    pct = float(m_pct.group(2))
                    def _upd_pct(p=pct):
                        self.progress["maximum"] = 100
                        self.progress["value"]   = p
                        self._set_status(f"Downloading … {p:.1f}%")
                    self.root.after(0, _upd_pct)

                # ── colour-tag the line and push to log ───────────────────────
                lo = line.lower()
                if "error" in lo:
                    tag = "err"
                elif "warning" in lo:
                    tag = "err"
                elif "[download]" in lo and "%" in lo:
                    tag = "info"
                elif _dest_re.search(line) or _already_re.search(line):
                    tag = "ok"
                elif "[info]" in lo:
                    tag = "dim"
                elif "[youtube]" in lo or "[youtube:tab]" in lo:
                    tag = "dim"
                else:
                    tag = ""

                self.root.after(0, self._log, line + "\n", tag)

            proc.wait()
            self._yt_proc = None

            if proc.returncode not in (0, None):
                self.root.after(0, self._log,
                    f"\n  yt-dlp exited with code {proc.returncode}\n", "err")

            # Fill bar to 100% when done
            def _done():
                self.progress["maximum"] = 100
                self.progress["value"]   = 100
            self.root.after(0, _done)

        except FileNotFoundError:
            self.root.after(0, self._log,
                "\n  [ERR] yt-dlp not found. Run: pip install yt-dlp\n", "err")

    def _run_animetoon(self, url: str):
        importlib.reload(_atsc)

        ep_start, ep_end = 1, None
        raw = self.eps_var.get().strip().lower()
        if raw and raw != "all":
            m = re.match(r"(\d+)(?:\s*[-–]\s*(\d+))?", raw)
            if m:
                ep_start = int(m.group(1))
                ep_end   = int(m.group(2)) if m.group(2) else ep_start

        def _on_progress(done: int, total: int):
            def _upd():
                self.progress["maximum"] = total
                self.progress["value"]   = done
                self._set_status(
                    f"Episode {done} / {total}" if done > 0
                    else f"0 / {total} episodes queued"
                )
            self.root.after(0, _upd)

        _atsc.scrape_and_download(
            show_url    = url,
            output_dir  = Path(self.out_var.get()),
            dry_run     = self.dryrun_var.get(),
            delay       = self.delay_var.get(),
            ep_start    = ep_start,
            ep_end      = ep_end,
            headless    = self.headless_var.get(),
            workers     = self.workers_var.get(),
            on_progress = _on_progress,
        )

    def _run_general(self, url: str):
        importlib.reload(_sc)
        _sc.scrape_and_download(
            start_url    = url,
            output_dir   = Path(self.out_var.get()),
            follow_pages = self.follow_var.get(),
            max_depth    = self.depth_var.get(),
            dry_run      = self.dryrun_var.get(),
            use_ytdlp    = self.ytdlp_var.get(),
            delay        = self.delay_var.get(),
        )

    def _finish(self):
        self._running = False
        # Leave bar at its current filled position (accurate for both done and stopped)
        self.start_btn.configure(state=NORMAL)
        self.stop_btn.configure(state=DISABLED)

    def _stop(self):
        self._log("\n⏹  Stop requested…\n", "err")
        # Kill yt-dlp subprocess if running
        if self._yt_proc and self._yt_proc.poll() is None:
            self._yt_proc.terminate()
            self._yt_proc = None
        _sc._STOP_FLAG   = True
        _atsc._STOP_FLAG = True
        self._finish()
        self._set_status("Stopped")


# ── Entry point ───────────────────────────────────────────────────────────────
def main():
    root = Tk()
    ScraperGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
