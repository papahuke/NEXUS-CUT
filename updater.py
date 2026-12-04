"""
Update otomatis & unduh ffmpeg untuk Nexus Cut.

Sumber update = GitHub Releases (repo diatur di UPDATE_REPO / config "update_repo").
Rilis berisi aset:
  - NexusCut.exe          -> dipakai versi .exe
  - NexusCut.zip         -> dipakai versi script (Python)
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

APP_NAME = "Nexus Cut"
AUTHOR = "PapahUke"
APP_VERSION = "1.1.1"
UPDATE_REPO = ""          # contoh: "namakamu/nexus-cut" (diisi setelah repo dibuat)
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
UA = {"User-Agent": "NexusCut-updater"}


def app_dir() -> str:
    return os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]))


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in v.lstrip("vV").split(".")[:3] if x.isdigit())


def check(repo: str | None = None, timeout=8) -> dict | None:
    """Kembalikan info rilis kalau ada versi lebih baru, selain itu None."""
    repo = repo or UPDATE_REPO
    if not repo:
        return None
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        rel = json.load(r)
    tag = rel.get("tag_name", "")
    if not tag or _ver(tag) <= _ver(APP_VERSION):
        return None
    want = "NexusCut.exe" if is_frozen() else "NexusCut.zip"
    asset = next((a for a in rel.get("assets", []) if a.get("name") == want), None)
    if not asset:
        return None
    return {"version": tag.lstrip("vV"), "url": asset["browser_download_url"],
            "notes": (rel.get("body") or "").strip()[:600]}


def _download(url: str, dest: str, progress=None):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total and int(done * 100 / total) != int((done - len(chunk)) * 100 / total):
                progress(done / total)


def install(info: dict, progress=None) -> str:
    """Unduh & siapkan update. Mengembalikan perintah yang dijalankan setelah app ditutup."""
    d = app_dir()
    if is_frozen():
        exe = sys.executable
        new = exe + ".new"
        _download(info["url"], new, progress)
        bat = os.path.join(tempfile.gettempdir(), "nexuscut_update.bat")
        with open(bat, "w", encoding="utf-8") as f:
            f.write(f'''@echo off
:wait
timeout /t 1 /nobreak >nul
move /y "{new}" "{exe}" >nul 2>nul || goto wait
start "" "{exe}"
del "%~f0"
''')
        return bat
    # versi script: timpa file .py dari zip (config, sesi & log tidak disentuh)
    tmp = os.path.join(tempfile.gettempdir(), "nexuscut_update.zip")
    _download(info["url"], tmp, progress)
    with zipfile.ZipFile(tmp) as z:
        for m in z.infolist():
            name = m.filename.split("/", 1)[-1]
            if not name or name.endswith("/") or name in ("config.json",) or ".." in name:
                continue
            with z.open(m) as src, open(os.path.join(d, name), "wb") as dst:
                dst.write(src.read())
    os.remove(tmp)
    return ""


def restart_after_update(bat: str):
    if bat:
        subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)
    else:
        launcher = os.path.join(app_dir(), "Jalankan Nexus Cut.bat")
        subprocess.Popen(["cmd", "/c", launcher], cwd=app_dir(), creationflags=0x08000000)


def download_ffmpeg(progress=None) -> str:
    """Unduh ffmpeg.exe ke folder app (tanpa perlu winget/admin)."""
    dest = os.path.join(app_dir(), "ffmpeg.exe")
    tmp = os.path.join(tempfile.gettempdir(), "ffmpeg_nexuscut.zip")
    _download(FFMPEG_URL, tmp, progress)
    with zipfile.ZipFile(tmp) as z:
        name = next(n for n in z.namelist() if n.endswith("/bin/ffmpeg.exe"))
        with z.open(name) as src, open(dest, "wb") as dst:
            dst.write(src.read())
    os.remove(tmp)
    return dest
