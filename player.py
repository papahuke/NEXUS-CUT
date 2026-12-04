"""Pemutar preview klip: ffmpeg mendekode gambar kecil + suara, ditampilkan di Tk.

Gambar dan suara dibuat oleh perintah ffmpeg yang sama dengan ekspor (lihat editor.py),
jadi efek seperti teks, slow motion, dan crop langsung terlihat di preview.
Suara diputar lewat PyAudioWPatch / PyAudio kalau terpasang; kalau tidak, preview tetap jalan tanpa suara.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

from PIL import Image

try:
    import pyaudiowpatch as _pa
except Exception:
    try:
        import pyaudio as _pa
    except Exception:
        _pa = None


def _no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


class ClipPlayer:
    FPS = 20

    def __init__(self, ffmpeg: str | None):
        self.ffmpeg = ffmpeg
        self.frame: Image.Image | None = None
        self.elapsed = 0.0      # detik di dalam hasil klip
        self.total = 0.0
        self.playing = False
        self.muted = False
        self._gen = 0
        self._procs: list = []
        self._pa = None

    @property
    def has_audio(self) -> bool:
        return _pa is not None

    def play(self, vcmd, acmd, size, total, skip=0.0, fps=None):
        """vcmd: ffmpeg -> rawvideo rgb24 ukuran `size`; acmd: ffmpeg -> s16le 48 kHz stereo (boleh None)."""
        self.stop()
        fps = fps or self.FPS
        self._gen += 1
        gen = self._gen
        self.total = total
        self.elapsed = skip
        w, h = size
        flags = dict(stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **_no_window())
        try:
            vp = subprocess.Popen(vcmd, **flags)
        except Exception:
            return
        ap = None
        if acmd and _pa is not None and not self.muted:
            try:
                ap = subprocess.Popen(acmd, **flags)
            except Exception:
                ap = None
        self._procs = [p for p in (vp, ap) if p]
        self.playing = True
        ready_v, ready_a = threading.Event(), threading.Event()
        if not ap:
            ready_a.set()
        start = {}
        lock = threading.Lock()

        def clock():
            # gambar & suara mulai bersamaan saat keduanya siap
            ready_v.wait(5)
            ready_a.wait(5)
            with lock:
                if "t0" not in start:
                    start["t0"] = time.time()
                return start["t0"]

        def video():
            size_b = w * h * 3
            i = 0
            while gen == self._gen:
                buf = vp.stdout.read(size_b)
                if len(buf) < size_b:
                    break
                ready_v.set()
                t0 = clock()
                wait = t0 + i / fps - time.time()
                if wait > 0:
                    time.sleep(wait)
                if gen != self._gen:
                    break
                self.frame = Image.frombytes("RGB", (w, h), buf)
                self.elapsed = skip + i / fps
                i += 1
            ready_v.set()
            if gen == self._gen:
                self.playing = False

        def audio():
            stream = None
            try:
                if self._pa is None:
                    self._pa = _pa.PyAudio()
                stream = self._pa.open(format=_pa.paInt16, channels=2, rate=48000, output=True,
                                       frames_per_buffer=1024)
                first = True
                while gen == self._gen:
                    buf = ap.stdout.read(4096)
                    if not buf:
                        break
                    if first:
                        ready_a.set()
                        clock()
                        first = False
                    stream.write(buf)
            except Exception:
                pass
            finally:
                ready_a.set()
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass

        threading.Thread(target=video, daemon=True).start()
        if ap:
            threading.Thread(target=audio, daemon=True).start()

    def stop(self):
        self._gen += 1
        self.playing = False
        for p in self._procs:
            if p.poll() is None:
                try:
                    p.kill()
                except Exception:
                    pass
        self._procs = []
