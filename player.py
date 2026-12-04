"""Pemutar preview klip ringan: ffmpeg mendekode frame kecil, ditampilkan di Tk (tanpa suara)."""
from __future__ import annotations

import os
import subprocess
import threading
import time

from PIL import Image


def _no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


class ClipPlayer:
    W, H, FPS = 640, 360, 20

    def __init__(self, ffmpeg: str | None):
        self.ffmpeg = ffmpeg
        self.proc = None
        self.frame: Image.Image | None = None
        self.pos = 0.0          # detik di dalam rekaman
        self.playing = False
        self._gen = 0

    def play(self, video: str, start: float, end: float):
        self.stop()
        if not self.ffmpeg or not os.path.isfile(video):
            return
        self._gen += 1
        gen = self._gen
        dur = max(0.5, end - start)
        vf = (f"scale={self.W}:{self.H}:force_original_aspect_ratio=decrease,"
              f"pad={self.W}:{self.H}:(ow-iw)/2:(oh-ih)/2,fps={self.FPS}")
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{start:.2f}", "-i", video,
               "-t", f"{dur:.2f}", "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     stdin=subprocess.DEVNULL, **_no_window())
        self.playing = True
        proc = self.proc

        def run():
            size = self.W * self.H * 3
            t0 = time.time()
            i = 0
            while gen == self._gen:
                buf = proc.stdout.read(size)
                if len(buf) < size:
                    break
                wait = t0 + i / self.FPS - time.time()
                if wait > 0:
                    time.sleep(wait)
                if gen != self._gen:
                    break
                self.frame = Image.frombytes("RGB", (self.W, self.H), buf)
                self.pos = start + i / self.FPS
                i += 1
            if gen == self._gen:
                self.playing = False
        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        self._gen += 1
        self.playing = False
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None
