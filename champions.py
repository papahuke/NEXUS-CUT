"""Ikon champion untuk daftar momen & klip.

Gambar champion diunduh dari Data Dragon (CDN resmi Riot) saat pertama dibutuhkan,
lalu disimpan di folder cache supaya tidak diunduh ulang. Kalau offline atau fitur
dimatikan, dipakai badge bulat berisi inisial champion.

Nexus Cut was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by
Riot Games. Riot Games does not endorse or sponsor this project.
"""
from __future__ import annotations

import colorsys
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.request

from PIL import Image, ImageDraw, ImageFont

DDRAGON = "https://ddragon.leagueoflegends.com"
RIOT_NOTICE = ("Nexus Cut was created under Riot Games' \"Legal Jibber Jabber\" policy using assets "
               "owned by Riot Games. Riot Games does not endorse or sponsor this project.")
UA = "NexusCut-app"
log = logging.getLogger("nexuscut")


def _initials(name: str) -> str:
    parts = re.findall(r"[A-Z][a-z']*|[a-z']+|\d+", name or "?")
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (name or "?")[:2].upper()


def _ring(img: Image.Image, size: int, ring=(200, 170, 110, 255)) -> Image.Image:
    """Potong bulat + cincin emas tipis."""
    S = size * 4
    big = img.convert("RGBA").resize((S, S), Image.LANCZOS)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, S - 1, S - 1), fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(big, (0, 0), mask)
    w = max(4, S // 14)
    ImageDraw.Draw(out).ellipse((w // 2, w // 2, S - 1 - w // 2, S - 1 - w // 2), outline=ring, width=w)
    return out.resize((size, size), Image.LANCZOS)


def badge(name: str, size: int) -> Image.Image:
    """Badge cadangan: lingkaran warna (tetap per champion) + inisial."""
    h = int(hashlib.md5((name or "?").encode()).hexdigest()[:4], 16) / 0xFFFF
    r, g, b = colorsys.hls_to_rgb(h, 0.38, 0.45)
    S = 128
    img = Image.new("RGBA", (S, S), (int(r * 255), int(g * 255), int(b * 255), 255))
    d = ImageDraw.Draw(img)
    font = None
    for f in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(f, 54)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    t = _initials(name)
    x0, y0, x1, y1 = d.textbbox((0, 0), t, font=font)
    d.text(((S - (x1 - x0)) / 2 - x0, (S - (y1 - y0)) / 2 - y0), t, font=font, fill=(255, 255, 255, 255))
    return _ring(img, size)


class ChampionIcons:
    def __init__(self, cache_dir: str, enabled: bool = True):
        self.dir = cache_dir
        self.enabled = enabled
        self._pending: dict[str, list] = {}
        self._failed: dict[str, float] = {}
        self._lock = threading.Lock()
        self._version = None

    def _path(self, key):
        return os.path.join(self.dir, f"{key}.png")

    def get(self, key: str | None, name: str | None, size: int, on_ready=None) -> Image.Image | None:
        """Ikon bulat ukuran `size`. Kalau belum ada di cache, kembalikan badge dan unduh di belakang;
        `on_ready()` dipanggil (dari thread lain) setelah gambar asli siap."""
        if not key:
            return None
        path = self._path(key)
        if self.enabled and os.path.isfile(path):
            try:
                return _ring(Image.open(path), size)
            except Exception:
                pass
        if self.enabled:
            self._request(key, on_ready)
        return badge(name or key, size)

    def _request(self, key, on_ready):
        with self._lock:
            if time.time() - self._failed.get(key, 0) < 300:
                return
            if key in self._pending:
                if on_ready:
                    self._pending[key].append(on_ready)
                return
            self._pending[key] = [on_ready] if on_ready else []
        threading.Thread(target=self._download, args=(key,), daemon=True).start()

    def _get(self, url, timeout=8):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def version(self) -> str:
        if self._version:
            return self._version
        vf = os.path.join(self.dir, "version.json")
        try:
            with open(vf, encoding="utf-8") as f:
                v = json.load(f)
            if time.time() - v.get("t", 0) < 86400:
                self._version = v["v"]
                return self._version
        except Exception:
            pass
        ver = json.loads(self._get(f"{DDRAGON}/api/versions.json"))[0]
        os.makedirs(self.dir, exist_ok=True)
        with open(vf, "w", encoding="utf-8") as f:
            json.dump({"v": ver, "t": time.time()}, f)
        self._version = ver
        return ver

    def _download(self, key):
        ok = False
        try:
            data = self._get(f"{DDRAGON}/cdn/{self.version()}/img/champion/{key}.png")
            os.makedirs(self.dir, exist_ok=True)
            tmp = self._path(key) + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            Image.open(tmp).verify()
            os.replace(tmp, self._path(key))
            ok = True
        except Exception as e:
            log.info("Ikon champion %s gagal diunduh: %r", key, e)
        with self._lock:
            cbs = self._pending.pop(key, [])
            if not ok:
                self._failed[key] = time.time()
        if ok:
            for cb in cbs:
                try:
                    cb()
                except Exception:
                    pass
