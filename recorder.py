"""
Perekam bawaan Nexus Cut (Windows).

- Layar : ffmpeg + ddagrab (Desktop Duplication API, ringan) dengan encoder GPU
          NVIDIA (NVENC) / AMD (AMF) / Intel (QSV), atau CPU (x264) sebagai cadangan.
- Suara : suara game/PC (WASAPI loopback) dan mic, direkam lewat PyAudioWPatch.
Setelah berhenti, video + audio digabung jadi satu file .mkv di folder rekaman.
"""
from __future__ import annotations

import array
import datetime as dt
import os
import queue
import subprocess
import sys
import threading
import time
import wave

import clipper_core as core

# Encoder dicoba berurutan; yang pertama berhasil dipakai.
ENCODERS = [
    ("NVIDIA NVENC", "h264_nvenc", [], ["-preset", "p4", "-rc", "vbr", "-cq", "21", "-b:v", "0"], 60),
    ("AMD AMF", "h264_amf", [], ["-quality", "speed", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22"], 60),
    ("Intel QSV", "h264_qsv", ["hwdownload", "format=bgra", "format=nv12"], ["-global_quality", "23"], 60),
    ("CPU x264", "libx264", ["hwdownload", "format=bgra", "format=yuv420p"],
     ["-preset", "ultrafast", "-crf", "23", "-tune", "zerolatency"], 30),
]


def capture_input(monitor: int, fps: int) -> list[str]:
    """Argumen input ffmpeg untuk menangkap layar."""
    if os.name == "nt":
        return ["-f", "lavfi", "-i", f"ddagrab=output_idx={monitor}:framerate={fps}:draw_mouse=1"]
    # Non-Windows hanya untuk pengujian developer
    return ["-f", "x11grab", "-framerate", str(fps), "-i", os.environ.get("DISPLAY", ":0")]


def _filters(filters: list[str]) -> list[str]:
    if os.name == "nt":
        return filters
    return [f for f in filters if f not in ("hwdownload", "format=bgra")]


def _no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


def pick_encoder(ffmpeg: str, log=print):
    """Cari encoder yang benar-benar jalan di PC ini (tes 1 frame)."""
    for name, codec, filters, args, fps in ENCODERS:
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", *capture_input(0, 5), "-frames:v", "3"]
        if _filters(filters):
            cmd += ["-vf", ",".join(_filters(filters))]
        cmd += ["-c:v", codec, *args, "-f", "null", "-"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, **_no_window())
            if r.returncode == 0:
                return name, codec, filters, args, fps
            log(f"Encoder {name} tidak bisa: {r.stderr.strip()[-120:]}")
        except Exception as e:
            log(f"Encoder {name} gagal dites: {e}")
    return None


class AudioTrack:
    """Rekam satu sumber audio ke WAV, mengisi jeda hening supaya tetap sinkron."""

    def __init__(self, pa, device: dict, path: str, label: str):
        self.pa, self.dev, self.path, self.label = pa, device, path, label
        self.rate = int(device["defaultSampleRate"])
        self.ch = max(1, min(2, int(device["maxInputChannels"])))
        self.q: queue.Queue = queue.Queue()
        self.start_time: float | None = None
        self.level = 0.0
        self._stop = threading.Event()
        self._thread = None
        self.stream = None

    def _cb(self, data, frames, info, status):
        self.q.put(data)
        try:
            a = array.array("h", data)
            self.level = max(max(a), -min(a)) / 32768 if a else 0.0
        except Exception:
            pass
        import pyaudiowpatch as pyaudio  # type: ignore
        return (None, pyaudio.paContinue)

    def start(self):
        import pyaudiowpatch as pyaudio  # type: ignore
        self.wav = wave.open(self.path, "wb")
        self.wav.setnchannels(self.ch)
        self.wav.setsampwidth(2)
        self.wav.setframerate(self.rate)
        self.stream = self.pa.open(format=pyaudio.paInt16, channels=self.ch, rate=self.rate, input=True,
                                   input_device_index=self.dev["index"],
                                   frames_per_buffer=int(self.rate * 0.02), stream_callback=self._cb)
        self.start_time = time.time()
        self._thread = threading.Thread(target=self._writer, daemon=True)
        self._thread.start()

    def _writer(self):
        written = 0
        frame_bytes = 2 * self.ch
        while not self._stop.is_set():
            try:
                while True:
                    chunk = self.q.get_nowait()
                    self.wav.writeframes(chunk)
                    written += len(chunk) // frame_bytes
            except queue.Empty:
                pass
            # WASAPI loopback tidak mengirim data saat PC hening -> isi dengan senyap
            expected = int((time.time() - self.start_time) * self.rate)
            gap = expected - written - int(self.rate * 0.15)
            if gap > 0:
                self.wav.writeframes(b"\x00" * gap * frame_bytes)
                written += gap
            time.sleep(0.05)
        while not self.q.empty():
            self.wav.writeframes(self.q.get_nowait())

    def stop(self):
        try:
            if self.stream:
                self.stream.stop_stream(); self.stream.close()
        finally:
            self._stop.set()
            if self._thread:
                self._thread.join(timeout=3)
            self.wav.close()


class ScreenRecorder:
    def __init__(self, out_dir: str, record_game_audio=True, record_mic=True, monitor=0,
                 ffmpeg: str | None = None, log=print):
        self.out_dir = out_dir
        self.game_audio, self.mic = record_game_audio, record_mic
        self.monitor = monitor
        self.ffmpeg = ffmpeg or core.find_ffmpeg()
        self.log = log
        self.proc = None
        self.tracks: list[AudioTrack] = []
        self._running = False
        self.segments: list[dict] = []
        self.video_start: float | None = None
        self.pa = None

    # -------------------------------------------------------------- start
    def start(self) -> dt.datetime:
        """Mulai rekaman. Kalau perekam layar putus (misal resolusi/mode layar berubah saat
        game dibuka), otomatis disambung lagi sebagai bagian (segmen) baru."""
        if not self.ffmpeg:
            raise RuntimeError("ffmpeg tidak ditemukan. Install: winget install Gyan.FFmpeg")
        os.makedirs(self.out_dir, exist_ok=True)
        self.base = os.path.join(self.out_dir, dt.datetime.now().strftime("%Y-%m-%d %H-%M-%S"))
        enc = pick_encoder(self.ffmpeg, self.log)
        if not enc:
            raise RuntimeError("Tidak ada encoder video yang jalan. Pastikan driver GPU & ffmpeg terbaru.")
        self.enc = enc
        name, codec, filters, args, fps = enc
        self.encoder_name = name
        self.encoder_label = f"{name} · {fps} fps"
        self.segments: list[dict] = []      # {"tmp", "start"}
        self._start_audio()
        try:
            self._start_segment()
        except Exception:
            self._stop_audio()
            raise
        self._running = True
        threading.Thread(target=self._supervise, daemon=True).start()
        self.log(f"Merekam layar ({name}, {fps} fps)"
                 + (", suara game" if any(t.label == "game" for t in self.tracks) else "")
                 + (", mic" if any(t.label == "mic" for t in self.tracks) else ""))
        return dt.datetime.fromtimestamp(self.segments[0]["start"])

    def _start_segment(self):
        name, codec, filters, args, fps = self.enc
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        tmp = os.path.join(self.out_dir, f"{stamp}.video.mkv")
        if os.path.exists(tmp):
            tmp = os.path.join(self.out_dir, f"{stamp}_{len(self.segments) + 1}.video.mkv")
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "info", "-y", *capture_input(self.monitor, fps)]
        if _filters(filters):
            cmd += ["-vf", ",".join(_filters(filters))]
        cmd += ["-c:v", codec, *args, "-g", str(fps * 2), tmp]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdout=subprocess.DEVNULL, **_no_window())
        started = threading.Event()
        seg = {"tmp": tmp, "start": None, "err": []}

        def watch_stderr():
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if seg["start"] is None and ("Press [q]" in line or line.startswith("frame=")):
                    seg["start"] = time.time()
                    started.set()
                if line and not line.startswith("frame="):
                    seg["err"] = (seg["err"] + [line])[-6:]
        threading.Thread(target=watch_stderr, daemon=True).start()
        if not started.wait(10) or proc.poll() is not None:
            try:
                proc.kill()
            except Exception:
                pass
            raise RuntimeError("Gagal mulai rekam layar: " + " | ".join(seg["err"][-2:]))
        self.proc = proc
        self.segments.append(seg)
        self.video_start = seg["start"]

    def _supervise(self):
        fails = 0
        while self._running:
            time.sleep(0.5)
            if not self._running or self.proc is None or self.proc.poll() is None:
                continue
            seg = self.segments[-1]
            reason = " | ".join(seg["err"][-2:])
            self.log(f"Rekaman layar terputus, menyambung lagi... ({reason[-160:]})")
            while self._running:
                try:
                    self._start_segment()
                    fails = 0
                    self.log(f"Rekaman lanjut (bagian {len(self.segments)}).")
                    break
                except Exception as e:
                    fails += 1
                    if fails in (1, 5) or fails % 20 == 0:
                        self.log(f"Belum bisa merekam layar (coba ke-{fails}): {str(e)[-160:]}")
                    time.sleep(min(3, fails))

    def _start_audio(self):
        if not (self.game_audio or self.mic):
            return
        try:
            import pyaudiowpatch as pyaudio  # type: ignore
        except ImportError:
            self.log("Paket PyAudioWPatch belum ada, rekaman tanpa suara.")
            return
        self.pa = pyaudio.PyAudio()
        devs = []
        if self.game_audio:
            try:
                devs.append(("game", self.pa.get_default_wasapi_loopback()))
            except Exception as e:
                self.log(f"Suara game tidak bisa direkam: {e}")
        if self.mic:
            try:
                devs.append(("mic", self.pa.get_default_input_device_info()))
            except Exception as e:
                self.log(f"Mic tidak bisa direkam: {e}")
        for label, dev in devs:
            t = AudioTrack(self.pa, dev, f"{self.base}.{label}.wav", label)
            try:
                t.start(); self.tracks.append(t)
            except Exception as e:
                self.log(f"Audio {label} gagal: {e}")

    def _stop_audio(self):
        for t in self.tracks:
            try:
                t.stop()
            except Exception:
                pass
        if self.pa:
            self.pa.terminate(); self.pa = None

    def levels(self) -> dict:
        return {t.label: getattr(t, "level", 0.0) for t in self.tracks}

    @property
    def recording(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # -------------------------------------------------------------- stop
    def stop(self) -> list[tuple[str, float]]:
        """Hentikan rekaman, gabungkan audio. Kembalikan [(path, waktu_mulai_epoch), ...]."""
        self._running = False
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.write(b"q"); self.proc.stdin.flush()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self._stop_audio()
        # urutan: suara game dulu, lalu mic (editor membaca jalur 1 = game, 2 = mic)
        audios = [(t.path, t.start_time) for t in sorted(self.tracks, key=lambda t: t.label != "game")
                  if t.start_time]
        out = []
        for seg in getattr(self, "segments", []):
            final = seg["tmp"].replace(".video.mkv", ".mkv")
            path = mux(self.ffmpeg, seg["tmp"], seg["start"], audios, final, self.log)
            if path and not core.probe_duration(self.ffmpeg, path):
                path = repair(self.ffmpeg, path, self.log)
            if path:
                out.append((path, seg["start"]))
        for p, _ in audios:
            try:
                os.remove(p)
            except OSError:
                pass
        return out


def repair(ffmpeg, path, log=print) -> str | None:
    """Rekaman yang terputus mendadak kadang tanpa info durasi; tulis ulang (tanpa encode) supaya bisa dipotong."""
    fixed = path[:-4] + ".fixed.mkv"
    r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", path, "-c", "copy", fixed],
                       capture_output=True, text=True, errors="replace", **_no_window())
    if r.returncode == 0 and core.probe_duration(ffmpeg, fixed):
        os.replace(fixed, path)
        return path
    try:
        os.remove(fixed)
    except OSError:
        pass
    log(f"Bagian rekaman {os.path.basename(path)} rusak/kosong, dilewati (file tetap disimpan).")
    return None


def mux(ffmpeg, video, video_start, audios, out, log=print) -> str | None:
    """Gabung video + beberapa WAV (disejajarkan dengan waktu mulai masing-masing)."""
    if not os.path.isfile(video):
        log("File video tidak terbentuk."); return None
    if not audios:
        os.replace(video, out); return out
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", video]
    for path, start in audios:
        off = start - video_start        # >0: audio mulai setelah video
        if off >= 0:
            cmd += ["-itsoffset", f"{off:.3f}", "-i", path]
        else:
            cmd += ["-ss", f"{-off:.3f}", "-i", path]
    n = len(audios)
    if n == 1:
        cmd += ["-map", "0:v", "-map", "1:a"]
    else:
        # jalur 0 = campuran (diputar pemutar biasa), jalur 1 = game, jalur 2 = mic (untuk editor)
        cmd += ["-filter_complex",
                "[1:a]asplit=2[g1][g2];[2:a]asplit=2[m1][m2];"
                "[g1][m1]amix=inputs=2:duration=longest:normalize=0[mix]",
                "-map", "0:v", "-map", "[mix]", "-map", "[g2]", "-map", "[m2]",
                "-metadata:s:a:0", "title=Campuran", "-metadata:s:a:1", "title=Game",
                "-metadata:s:a:2", "title=Mic"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", out]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **_no_window())
    if r.returncode != 0:
        log(f"Gagal menggabung audio, video tetap disimpan tanpa suara: {r.stderr.strip()[-200:]}")
        os.replace(video, out); return out
    os.remove(video)
    return out


# ---------------------------------------------------------------- monitor (Windows)
def list_monitors() -> list[tuple[int, int, int, int]]:
    """Daftar monitor (left, top, right, bottom); monitor utama selalu pertama (= ddagrab output 0)."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    mons = []

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, hdc, rect, lp):
        mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        mons.append(((r.left, r.top, r.right, r.bottom), bool(mi.dwFlags & 1)))
        return 1
    user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    mons.sort(key=lambda m: (not m[1], m[0][0], m[0][1]))
    return [m[0] for m in mons]


def lol_window_monitor() -> int | None:
    """Nomor monitor (0 = utama) tempat jendela game LoL berada, atau None kalau game belum terbuka."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, "League of Legends (TM) Client")
    if not hwnd:
        return None
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    for i, (l, t, rr, b) in enumerate(list_monitors()):
        if l <= cx < rr and t <= cy < b:
            return i
    return None
