"""
Nexus Cut - logika inti (tanpa GUI).

- LiveGameWatcher : membaca League of Legends Live Client Data API
                    (https://127.0.0.1:2999) saat game berjalan dan mencatat
                    momen penting milik pemain (kill, multikill, steal objektif, dll).
- Session         : menyimpan daftar penanda (marker) ke file JSON.
- cut_clips       : memotong klip dari file rekaman memakai ffmpeg.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, asdict, field

LIVE_API = "https://127.0.0.1:2999/liveclientdata"
log = logging.getLogger("nexuscut")

# Berapa detik sebelum/sesudah momen yang ikut dipotong, per jenis momen.
DEFAULT_WINDOWS = {
    "MANUAL":       (30, 5),   # tombol hotkey ditekan SETELAH momen terjadi
    "PENTAKILL":    (40, 8),
    "QUADRAKILL":   (35, 7),
    "TRIPLEKILL":   (25, 6),
    "DOUBLEKILL":   (18, 5),
    "KILL":         (15, 4),
    "ASSIST":       (15, 4),
    "FIRSTBLOOD":   (15, 4),
    "DEATH":        (15, 3),
    "STEAL":        (20, 5),
    "BARON":        (20, 5),
    "DRAGON":       (15, 4),
    "ACE":          (20, 5),
}

MULTIKILL_NAMES = {2: "DOUBLEKILL", 3: "TRIPLEKILL", 4: "QUADRAKILL", 5: "PENTAKILL"}


# --------------------------------------------------------------------------- #
# Marker & Session
# --------------------------------------------------------------------------- #
@dataclass
class Marker:
    kind: str                 # MANUAL, KILL, DOUBLEKILL, ...
    wall_time: str            # ISO waktu lokal kejadian
    label: str = ""
    rec_offset: float | None = None   # detik dalam rekaman OBS (kalau OBS tersambung)
    champ: str | None = None          # champion terkait (id Data Dragon, mis. "MonkeyKing"), kalau ada
    champ_name: str | None = None     # nama tampil champion (mis. "Wukong")

    @property
    def wall(self) -> dt.datetime:
        return dt.datetime.fromisoformat(self.wall_time)


@dataclass
class Session:
    path: str
    markers: list[Marker] = field(default_factory=list)
    recording_start: str | None = None      # ISO, kalau diketahui (perekam app / OBS)
    video: str | None = None                # file rekaman dari perekam bawaan app
    recordings: list = field(default_factory=list)   # [{"path", "start"}] kalau rekaman terbagi
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def new(cls, folder: str) -> "Session":
        os.makedirs(folder, exist_ok=True)
        name = dt.datetime.now().strftime("sesi_%Y-%m-%d_%H-%M-%S.json")
        s = cls(path=os.path.join(folder, name))
        s.save()
        return s

    @classmethod
    def load(cls, path: str) -> "Session":
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return cls(
            path=path,
            markers=[Marker(**{k: v for k, v in m.items() if k in Marker.__dataclass_fields__})
                     for m in data.get("markers", [])],
            recording_start=data.get("recording_start"),
            video=data.get("video"),
            recordings=data.get("recordings", []),
        )

    def add(self, marker: Marker) -> None:
        with self._lock:
            self.markers.append(marker)
            self.save()

    def save(self) -> None:
        data = {
            "recording_start": self.recording_start,
            "video": self.video,
            "recordings": self.recordings,
            "markers": [asdict(m) for m in self.markers],
        }
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------- #
# OBS (opsional) - pakai obs-websocket v5 bawaan OBS 28+
# --------------------------------------------------------------------------- #
class ObsLink:
    def __init__(self, host="localhost", port=4455, password=""):
        self.host, self.port, self.password = host, port, password
        self.client = None

    def connect(self) -> str:
        try:
            import obsws_python as obs  # type: ignore
        except ImportError:
            raise RuntimeError("Paket 'obsws-python' belum terpasang (pip install obsws-python)")
        self.client = obs.ReqClient(host=self.host, port=self.port,
                                    password=self.password, timeout=3)
        return self.client.get_version().obs_version

    def record_offset(self) -> float | None:
        """Detik sejak rekaman OBS dimulai, atau None kalau tidak sedang merekam."""
        if not self.client:
            return None
        try:
            st = self.client.get_record_status()
            if not st.output_active:
                return None
            return st.output_duration / 1000.0
        except Exception:
            return None


# --------------------------------------------------------------------------- #
# League of Legends Live Client Data API
# --------------------------------------------------------------------------- #
_SSL = ssl.create_default_context()
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE   # API lokal Riot memakai sertifikat self-signed


# Jangan lewat proxy sistem/VPN: API game ada di komputer sendiri
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                      urllib.request.HTTPSHandler(context=_SSL))


def _get(endpoint: str, base: str = LIVE_API):
    with _OPENER.open(f"{base}/{endpoint}", timeout=2) as r:
        return json.loads(r.read().decode("utf-8"))


def _same_name(a: str | None, me: str) -> bool:
    """Nama di event bisa 'Nama' atau 'Nama#TAG'; samakan tanpa tag & huruf besar."""
    if not a or not me:
        return False
    return a.split("#")[0].strip().lower() == me.split("#")[0].strip().lower()


def _norm(name: str | None) -> str:
    return (name or "").split("#")[0].strip().lower()


def champion_map(players: list) -> dict:
    """Nama pemain -> (id champion Data Dragon, nama champion) dari allPlayers API game."""
    out = {}
    for p in players:
        raw = p.get("rawChampionName") or ""
        key = raw.rsplit("_", 1)[-1] if raw.startswith("game_character_displayname_") else ""
        disp = p.get("championName") or key
        key = key or "".join(ch for ch in disp if ch.isalnum())
        if not key:
            continue
        for n in (p.get("riotIdGameName"), p.get("riotId"), p.get("summonerName")):
            if n:
                out[_norm(n)] = (key, disp)
    return out


def classify_event(ev: dict, me: str, my_team_names: set[str], opts: dict,
                   my_team: str | None = None, champs: dict | None = None) -> tuple[str, str] | None:
    """Ubah 1 event API jadi (kind, label) kalau layak di-klip, selain itu None."""
    champs = champs or {}

    def nm(n):      # tampilkan nama champion kalau diketahui, bukan nama akun
        return champs.get(_norm(n), (None, n))[1] or n or ""
    name = ev.get("EventName")
    killer = ev.get("KillerName")
    if name == "ChampionKill":
        if _same_name(killer, me) and opts.get("kills", True):
            return "KILL", f"Kill {nm(ev.get('VictimName', ''))}"
        if _same_name(ev.get("VictimName"), me) and opts.get("deaths", False):
            return "DEATH", f"Mati oleh {nm(killer)}"
        if opts.get("assists", False) and any(_same_name(a, me) for a in ev.get("Assisters", [])):
            return "ASSIST", f"Assist ke {nm(ev.get('VictimName', ''))}"
    elif name == "Multikill" and _same_name(killer, me):
        kind = MULTIKILL_NAMES.get(int(ev.get("KillStreak", 2)), "PENTAKILL")
        return kind, kind.title()
    elif name == "FirstBlood" and _same_name(ev.get("Recipient"), me):
        return "FIRSTBLOOD", "First Blood"
    elif name in ("DragonKill", "BaronKill", "HeraldKill", "HordeKill", "AtakhanKill"):
        stolen = str(ev.get("Stolen", "False")).lower() == "true"
        mine = _same_name(killer, me)
        if stolen and (mine or any(_same_name(killer, n) for n in my_team_names)):
            return "STEAL", f"{name.replace('Kill', '')} STEAL!"
        if mine and opts.get("objectives", True):
            return ("BARON" if name == "BaronKill" else "DRAGON"), name.replace("Kill", "")
    elif name == "Ace" and opts.get("aces", True):
        acer = ev.get("Acer")
        if (my_team and ev.get("AcingTeam") == my_team) or _same_name(acer, me) \
                or any(_same_name(acer, n) for n in my_team_names):
            return "ACE", "Ace"
    return None


def event_champ(ev: dict, kind: str, me: str, champs: dict) -> tuple[str, str] | None:
    """Champion yang paling pas ditampilkan untuk momen ini (korban, pembunuh, atau champion sendiri)."""
    if kind in ("KILL", "ASSIST"):
        who = ev.get("VictimName")
    elif kind == "DEATH":
        who = ev.get("KillerName")
    else:
        who = me
    return champs.get(_norm(who))


class LiveGameWatcher(threading.Thread):
    """Polling Live Client Data API setiap ~1 detik selama app berjalan."""

    def __init__(self, on_marker, on_status, obs: ObsLink | None = None,
                 opts: dict | None = None, base: str = LIVE_API, interval: float = 1.0):
        super().__init__(daemon=True)
        self.on_marker, self.on_status = on_marker, on_status
        self.obs, self.base, self.interval = obs, base, interval
        self.opts = opts or {}
        self._stop = threading.Event()
        self._seen: set[int] = set()
        self._game_id = None

    def stop(self):
        self._stop.set()

    def run(self):
        in_game = False
        last_err = None
        while not self._stop.is_set():
            try:
                self._poll()
                if not in_game:
                    self.on_status("Game terdeteksi, memantau event...")
                    log.info("API game tersambung")
                in_game = True
                last_err = None
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                if err != last_err:
                    log.info("API game belum tersedia: %s", err)
                last_err = err
                if in_game:
                    self.on_status("Menunggu game LoL dimulai...")
                    self._seen.clear()
                in_game = False
            self._stop.wait(self.interval)

    def _poll(self):
        data = _get("allgamedata", self.base)
        game_time = float(data["gameData"]["gameTime"])
        ap = data.get("activePlayer", {})
        me = ap.get("riotIdGameName") or ap.get("riotId") or ap.get("summonerName", "")
        players = data.get("allPlayers", [])
        my_team = next((p.get("team") for p in players
                        if _same_name(p.get("riotIdGameName") or p.get("riotId") or p.get("summonerName"), me)), None)
        team_names = {p.get("riotIdGameName") or p.get("summonerName", "") for p in players
                      if p.get("team") == my_team}
        events = data.get("events", {}).get("Events", [])
        champs = champion_map(players)
        self.champs = champs
        if me != getattr(self, "_me_logged", None):
            self._me_logged = me
            log.info("Pemain aktif: %r, tim %s, gameTime %.0f, %d event", me, my_team, game_time, len(events))

        # Game baru (gameTime mundur) -> reset event yang sudah dilihat
        if events and events[0].get("EventID") == 0 and game_time < 5 and self._seen:
            self._seen.clear()
        first_poll = not self._seen and game_time > 30   # app dibuka di tengah game

        now = dt.datetime.now()
        rec_now = self.obs.record_offset() if self.obs else None
        for ev in events:
            eid = ev.get("EventID")
            if eid in self._seen:
                continue
            self._seen.add(eid)
            if first_poll:
                continue   # jangan klip event lama sebelum app dibuka
            res = classify_event(ev, me, team_names, self.opts, my_team, champs)
            log.info("Event %s %s -> %s", ev.get("EventName"),
                     {k: v for k, v in ev.items() if k in ("KillerName", "VictimName", "Recipient", "KillStreak", "Acer")}, res)
            if not res:
                continue
            kind, label = res
            lag = max(0.0, game_time - float(ev.get("EventTime", game_time)))
            wall = now - dt.timedelta(seconds=lag)
            self.on_marker(Marker(
                kind=kind, label=label, wall_time=wall.isoformat(timespec="milliseconds"),
                rec_offset=None if rec_now is None else round(rec_now - lag, 2),
                champ=(event_champ(ev, kind, me, champs) or (None, None))[0],
                champ_name=(event_champ(ev, kind, me, champs) or (None, None))[1],
            ))


# --------------------------------------------------------------------------- #
# Pemotongan klip
# --------------------------------------------------------------------------- #
OBS_NAME_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ _](\d{2})-(\d{2})-(\d{2})")


def guess_recording_start(video_path: str, ffmpeg: str | None = None) -> tuple[dt.datetime | None, str]:
    """
    Tebak waktu mulai rekaman. Mengembalikan (waktu, sumber).
    1. Nama file berisi tanggal-jam (OBS & Streamlabs: '2026-12-04 19-30-00.mp4')
    2. Waktu file terakhir ditulis dikurangi durasi video. Cocok untuk rekaman lokal
       apa pun (TikTok LIVE Studio, dll), karena file selesai ditulis saat rekaman berhenti.
    """
    m = OBS_NAME_RE.search(os.path.basename(video_path))
    if m:
        try:
            return dt.datetime(*map(int, m.groups())), "nama file"
        except ValueError:
            pass
    ffmpeg = ffmpeg or find_ffmpeg()
    try:
        dur = probe_duration(ffmpeg, video_path) if ffmpeg else None
        if dur:
            end = dt.datetime.fromtimestamp(os.path.getmtime(video_path))
            return (end - dt.timedelta(seconds=dur)).replace(microsecond=0), "waktu file"
    except Exception:
        pass
    return None, ""


def find_ffmpeg() -> str | None:
    here = os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv[0] else __file__))
    for cand in (os.path.join(here, "ffmpeg.exe"), os.path.join(here, "ffmpeg", "bin", "ffmpeg.exe")):
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffmpeg")


def probe_duration(ffmpeg: str, video: str) -> float | None:
    """Durasi video (detik) dibaca dari output ffmpeg -i."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", video], capture_output=True, text=True,
                       errors="replace", **_no_window())
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", r.stderr)
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


@dataclass
class ClipPlan:
    start: float
    end: float
    kinds: list[str]
    labels: list[str]
    times: list[float] = field(default_factory=list)   # detik momen di rekaman (urut sama dengan kinds)
    champs: list = field(default_factory=list)          # (id, nama) champion per momen, atau None

    @property
    def name(self) -> str:
        order = ["PENTAKILL", "QUADRAKILL", "TRIPLEKILL", "STEAL", "ACE", "DOUBLEKILL",
                 "BARON", "FIRSTBLOOD", "KILL", "DRAGON", "ASSIST", "DEATH", "MANUAL"]
        best = min(self.kinds, key=lambda k: order.index(k) if k in order else 99)
        return best.lower()


def plan_clips(session: Session, rec_start: dt.datetime | None, duration: float | None,
               windows: dict | None = None, merge_gap: float = 3.0) -> list[ClipPlan]:
    """Ubah marker jadi rentang (start, end) di dalam rekaman, gabung yang berdekatan."""
    windows = windows or DEFAULT_WINDOWS
    rec_start = rec_start or (dt.datetime.fromisoformat(session.recording_start)
                              if session.recording_start else None)
    raw = []
    for m in session.markers:
        if m.rec_offset is not None:
            t = m.rec_offset
        elif rec_start is not None:
            t = (m.wall - rec_start).total_seconds()
        else:
            continue
        if t < -2 or (duration is not None and t > duration + 2):
            continue        # momen di luar rekaman ini (mis. di bagian rekaman lain)
        pre, post = windows.get(m.kind, (20, 5))
        s, e = max(0.0, t - pre), t + post
        if duration is not None:
            if s >= duration:
                continue
            e = min(e, duration)
        if e > s:
            raw.append(ClipPlan(s, e, [m.kind], [m.label or m.kind], [t],
                                [(m.champ, m.champ_name or m.champ) if m.champ else None]))
    raw.sort(key=lambda c: c.start)
    merged: list[ClipPlan] = []
    for c in raw:
        if merged and c.start <= merged[-1].end + merge_gap:
            last = merged[-1]
            last.end = max(last.end, c.end)
            last.kinds += c.kinds
            last.labels += c.labels
            last.times += c.times
            last.champs += c.champs
        else:
            merged.append(c)
    return merged


VERTICAL_FILTER = (
    "[0:v]split=2[a][b];"
    "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
    "[b]scale=1080:-2[fg];"
    "[bg][fg]overlay=(W-w)/2:(H-h)/2[v]"
)


def _no_window():
    if os.name == "nt":
        return {"creationflags": 0x08000000}   # CREATE_NO_WINDOW
    return {}


def cut_clips(video: str, plans: list[ClipPlan], out_dir: str, mode: str = "fast",
              ffmpeg: str | None = None, log=print) -> list[str]:
    """
    mode:
      fast     - tanpa re-encode (instan, awal klip bisa meleset 1-2 detik ke keyframe)
      accurate - re-encode H.264 landscape (potongan tepat)
      vertical - re-encode 1080x1920 dengan latar blur untuk TikTok/Shorts/Reels
    """
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg tidak ditemukan. Install: winget install Gyan.FFmpeg")
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(video))[0]
    outputs = []
    for i, p in enumerate(plans, 1):
        stamp = time.strftime("%H-%M-%S", time.gmtime(p.start))
        suffix = "_vertikal" if mode == "vertical" else ""
        out = os.path.join(out_dir, f"{base}_{i:02d}_{p.name}_{stamp}{suffix}.mp4")
        dur = p.end - p.start
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-ss", f"{p.start:.2f}", "-i", video, "-t", f"{dur:.2f}"]
        if mode == "fast":
            cmd += ["-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                    "-avoid_negative_ts", "make_zero"]
        elif mode == "vertical":
            cmd += ["-filter_complex", VERTICAL_FILTER, "-map", "[v]", "-map", "0:a:0?",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-c:a", "aac", "-b:a", "160k"]
        else:
            cmd += ["-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "18", "-c:a", "aac", "-b:a", "160k"]
        cmd += ["-movflags", "+faststart", out]
        log(f"[{i}/{len(plans)}] {', '.join(p.labels)}  ({dur:.0f} dtk)")
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **_no_window())
        if r.returncode != 0:
            log(f"   GAGAL: {r.stderr.strip()[-300:]}")
            continue
        outputs.append(out)
    return outputs


SESSION_NAME_RE = re.compile(r"sesi_(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})")


def find_session_recording(session_path: str, rec_dir: str) -> str | None:
    """
    Cari rekaman perekam-app yang cocok dengan sesi (nama file rekaman = jam mulai rekam).
    Juga menemukan sisa file '.video.mkv' kalau app ditutup sebelum rekaman selesai disimpan.
    """
    m = SESSION_NAME_RE.search(os.path.basename(session_path))
    if not m or not os.path.isdir(rec_dir):
        return None
    s_start = dt.datetime(*map(int, m.groups()))
    best = None
    for name in os.listdir(rec_dir):
        if not name.lower().endswith((".mkv", ".mp4")):
            continue
        mm = OBS_NAME_RE.search(name)
        if not mm:
            continue
        try:
            t = dt.datetime(*map(int, mm.groups()))
        except ValueError:
            continue
        diff = (t - s_start).total_seconds()
        if -120 <= diff <= 900:
            partial = ".video." in name
            score = (partial, abs(diff))
            if best is None or score < best[0]:
                best = (score, os.path.join(rec_dir, name))
    return best[1] if best else None
