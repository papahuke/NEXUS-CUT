"""Mesin editor Nexus Cut: efek klip, teks, watermark, format, dan montage via ffmpeg.

Satu fungsi (build_graph) dipakai untuk preview dan ekspor, jadi yang terlihat di
preview sama dengan hasil akhir (hanya resolusinya lebih kecil).
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import icons

FPS_EXPORT = 60
SLOWMO = 0.5            # kecepatan saat slow motion
ZOOM = 1.3              # perbesaran saat zoom
FX_BEFORE, FX_AFTER = 2.0, 0.6     # jendela efek di sekitar momen (detik)
TITLE_BEFORE, TITLE_SHOW = 0.3, 2.4

FORMATS = {               # kunci format -> (lebar, tinggi) ekspor
    "accurate": (1920, 1080),
    "vertical": (1080, 1920),
    "vcrop": (1080, 1920),
}

TITLE_DEFAULT = {
    "KILL": "KILL!", "ASSIST": "ASSIST", "FIRSTBLOOD": "FIRST BLOOD!", "DOUBLEKILL": "DOUBLE KILL!",
    "TRIPLEKILL": "TRIPLE KILL!", "QUADRAKILL": "QUADRA KILL!", "PENTAKILL": "PENTAKILL!!",
    "ACE": "ACE!", "DEATH": "OOPS...", "DRAGON": "DRAGON", "BARON": "BARON", "MANUAL": "",
}


def _no_window():
    return {"creationflags": 0x08000000} if os.name == "nt" else {}


# ---------------------------------------------------------------- info video
def probe_info(ffmpeg: str, video: str) -> dict:
    """Durasi, jumlah jalur suara, ukuran, fps (dibaca dari output ffmpeg -i)."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", video], capture_output=True, text=True,
                       errors="replace", **_no_window())
    out = r.stderr
    info = {"duration": None, "audio": 0, "w": 1920, "h": 1080, "fps": 60.0}
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", out)
    if m:
        h, mi, s = m.groups()
        info["duration"] = int(h) * 3600 + int(mi) * 60 + float(s)
    info["audio"] = len(re.findall(r"Stream #\d+:\d+.*?: Audio:", out))
    vm = re.search(r"Stream #\d+:\d+.*?: Video:.*?(\d{2,5})x(\d{2,5})", out)
    if vm:
        info["w"], info["h"] = int(vm.group(1)), int(vm.group(2))
    fm = re.search(r"(\d+(?:\.\d+)?) fps", out)
    if fm:
        info["fps"] = float(fm.group(1))
    return info


# ---------------------------------------------------------------- pengaturan klip
def default_edit(plan) -> dict:
    kind = plan.name.upper()
    title = TITLE_DEFAULT.get(kind)
    if title is None:                       # STEAL dll: pakai label momennya
        title = (plan.labels[0] if plan.labels else kind).upper()
    return {"title_on": kind not in ("MANUAL",), "title": title, "slowmo": False, "zoom": False,
            "vol_game": 1.0, "vol_mic": 1.0, "crop_x": 0.5}


def moment_time(plan) -> float:
    """Detik momen terpenting di dalam klip (relatif ke awal klip)."""
    times = getattr(plan, "times", None) or []
    kinds = plan.kinds
    best = plan.name.upper()
    t = next((tt for k, tt in zip(kinds, times) if k == best), None)
    if t is None:
        t = times[0] if times else plan.end - 4
    return max(0.0, min(t - plan.start, plan.end - plan.start))


def fx_window(plan, edit) -> tuple[float, float] | None:
    if not (edit.get("slowmo") or edit.get("zoom")):
        return None
    L = plan.end - plan.start
    m = moment_time(plan)
    a, b = max(0.0, m - FX_BEFORE), min(L, m + FX_AFTER)
    return (a, b) if b - a >= 0.5 else None


def out_duration(plan, edit) -> float:
    L = plan.end - plan.start
    w = fx_window(plan, edit)
    if w and edit.get("slowmo"):
        L += (w[1] - w[0]) * (1 / SLOWMO - 1)
    return L


def src_to_out(plan, edit, t: float) -> float:
    """Detik di dalam klip asli -> detik di hasil (memperhitungkan slow motion)."""
    w = fx_window(plan, edit)
    if not (w and edit.get("slowmo")) or t <= w[0]:
        return t
    a, b = w
    k = 1 / SLOWMO
    return a + (min(t, b) - a) * k + max(0.0, t - b)


def out_to_src(plan, edit, t: float) -> float:
    w = fx_window(plan, edit)
    if not (w and edit.get("slowmo")) or t <= w[0]:
        return t
    a, b = w
    k = 1 / SLOWMO
    if t <= a + (b - a) * k:
        return a + (t - a) / k
    return b + (t - a - (b - a) * k)


# ---------------------------------------------------------------- gambar teks
_FONT_CANDIDATES = ["seguibl.ttf", "segoeuib.ttf", "arialbd.ttf", "impact.ttf",
                    "DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def _font(size: int):
    for name in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _asset_dir() -> str:
    d = os.path.join(tempfile.gettempdir(), "nexuscut_assets")
    os.makedirs(d, exist_ok=True)
    return d


def _key(*parts) -> str:
    return hashlib.md5(repr(parts).encode("utf-8")).hexdigest()[:16]


def _lighten(hex_color: str, k: float):
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (int(r + (255 - r) * k), int(g + (255 - g) * k), int(b + (255 - b) * k), 255)


def title_png(text: str, kind: str, color: str, out_w: int) -> str:
    """Judul ala game: ikon momen + teks tebal bergaris, disimpan sebagai PNG transparan."""
    path = os.path.join(_asset_dir(), f"title_{_key(text, kind, color, out_w)}.png")
    if os.path.isfile(path):
        return path
    size = max(14, int(out_w * (0.058 if out_w >= 1600 else 0.085)))
    font = _font(size)
    stroke = max(2, size // 11)
    d0 = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    x0, y0, x1, y1 = d0.textbbox((0, 0), text, font=font, stroke_width=stroke)
    tw, th = x1 - x0, y1 - y0
    ic = int(size * 1.15)
    gap = int(size * 0.25)
    pad = stroke * 3
    W = min(out_w - 8, ic + gap + tw + pad * 2)
    H = max(ic, th) + pad * 2
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # bayangan lembut
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(sh)
    ds.text((pad + ic + gap - x0, (H - th) // 2 - y0 + stroke), text, font=font,
            fill=(0, 0, 0, 200), stroke_width=stroke * 2, stroke_fill=(0, 0, 0, 200))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(stroke * 1.5)))
    # ikon
    icon = icons.icon(kind, color, ic)
    img.alpha_composite(icon, (pad, (H - ic) // 2))
    # teks
    d = ImageDraw.Draw(img)
    d.text((pad + ic + gap - x0, (H - th) // 2 - y0), text, font=font, fill=_lighten(color, 0.35),
           stroke_width=stroke, stroke_fill=(11, 15, 23, 255))
    img.save(path)
    return path


def watermark_png(text: str, out_w: int, out_h: int, logo: str | None) -> str:
    path = os.path.join(_asset_dir(), f"wm_{_key(text, out_w, out_h, logo)}.png")
    if os.path.isfile(path):
        return path
    size = max(10, int(min(out_w, out_h) * 0.034))
    font = _font(size)
    stroke = max(1, size // 10)
    d0 = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    x0, y0, x1, y1 = d0.textbbox((0, 0), text, font=font, stroke_width=stroke)
    tw, th = x1 - x0, y1 - y0
    lg = int(size * 1.35)
    gap = int(size * 0.3) if logo else 0
    W, H = (lg if logo else 0) + gap + tw + 4, max(lg, th) + 4
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if logo and os.path.isfile(logo):
        li = Image.open(logo).convert("RGBA").resize((lg, lg), Image.LANCZOS)
        img.alpha_composite(li, (0, (H - lg) // 2))
    d = ImageDraw.Draw(img)
    d.text(((lg + gap if logo else 0) - x0 + 2, (H - th) // 2 - y0), text, font=font,
           fill=(255, 255, 255, 255), stroke_width=stroke, stroke_fill=(11, 15, 23, 255))
    a = img.getchannel("A").point(lambda v: int(v * 0.85))
    img.putalpha(a)
    img.save(path)
    return path


# ---------------------------------------------------------------- filter graph
def _sizes(fmt: str, preview: bool):
    """(lebar kerja, tinggi kerja, lebar hasil, tinggi hasil)."""
    if preview:
        work = (640, 360)
        out = (640, 360) if fmt in ("accurate", "fast") else (360, 640)
    else:
        work = (1920, 1080)
        out = FORMATS.get(fmt, (1920, 1080))
    return (*work, *out)


def build_graph(plan, edit: dict, fmt: str, info: dict, *, preview: bool, fps: int,
                want_video=True, want_audio=True, overlays: dict | None = None):
    """
    Kembalikan (input_args, filter_complex, map_args, durasi_hasil, (w, h)).
    overlays: {"title": png|None, "wm": png|None, "wm_pos": "br"|"mid"} sudah dirender sesuai ukuran hasil.
    """
    overlays = overlays or {}
    L = plan.end - plan.start
    WW, WH, OW, OH = _sizes(fmt, preview)
    win = fx_window(plan, edit)
    dur = out_duration(plan, edit)
    inputs = ["-ss", f"{plan.start:.3f}", "-t", f"{L:.3f}", "-i", plan.video]
    parts, maps = [], []
    next_in = 1

    # segmen: (a, b, efek_tengah?)
    if win:
        a, b = win
        segs = [(s, e, mid) for s, e, mid in ((0.0, a, False), (a, b, True), (b, L, False)) if e - s > 0.04]
    else:
        segs = [(0.0, L, False)]
    slow = bool(edit.get("slowmo"))
    zoom = bool(edit.get("zoom"))

    if want_video:
        parts.append(f"[0:v]scale={WW}:{WH}:force_original_aspect_ratio=decrease,"
                     f"pad={WW}:{WH}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}[base]")
        if len(segs) > 1 or segs[0][2]:
            n = len(segs)
            parts.append(f"[base]split={n}" + "".join(f"[p{i}]" for i in range(n)))
            for i, (s, e, mid) in enumerate(segs):
                chain = f"[p{i}]trim={s:.3f}:{e:.3f},setpts=PTS-STARTPTS"
                if mid and zoom:
                    chain += f",crop=trunc(iw/{ZOOM}/2)*2:trunc(ih/{ZOOM}/2)*2,scale={WW}:{WH},setsar=1"
                if mid and slow:
                    chain += f",setpts={1 / SLOWMO:.3f}*PTS"
                parts.append(chain + f"[s{i}]")
            parts.append("".join(f"[s{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,fps={fps}[cv]")
        else:
            parts.append("[base]null[cv]")
        # format
        if fmt == "vertical":
            blur = max(4, int(20 * OW / 1080))
            parts.append(f"[cv]split=2[ba][fa];[ba]scale={OW}:{OH}:force_original_aspect_ratio=increase,"
                         f"crop={OW}:{OH},boxblur={blur}:2[bg];[fa]scale={OW}:-2[fg];"
                         f"[bg][fg]overlay=(W-w)/2:(H-h)/2[fv]")
        elif fmt == "vcrop":
            x = min(1.0, max(0.0, float(edit.get("crop_x", 0.5))))
            parts.append(f"[cv]crop=w=trunc(ih*9/32)*2:h=ih:x=(iw-ow)*{x:.3f}:y=0,scale={OW}:{OH},setsar=1[fv]")
        else:
            parts.append(f"[cv]scale={OW}:{OH},setsar=1[fv]")
        cur = "fv"
        vertical = fmt in ("vertical", "vcrop")
        # judul
        title = overlays.get("title")
        if title:
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", title]
            m_out = src_to_out(plan, edit, moment_time(plan))
            t0 = max(0.0, m_out - TITLE_BEFORE)
            t1 = min(dur - 0.4, t0 + TITLE_SHOW)
            if t1 <= t0:
                t0, t1 = 0.0, max(0.5, dur - 0.4)
            y = f"H*{0.20 if vertical else 0.09}"
            parts.append(f"[{next_in}:v]format=rgba,fade=t=in:st={t0:.2f}:d=0.2:alpha=1,"
                         f"fade=t=out:st={t1:.2f}:d=0.4:alpha=1[tt]")
            parts.append(f"[{cur}][tt]overlay=x=(W-w)/2:y={y}:shortest=1:"
                         f"enable='between(t,{t0:.2f},{t1 + 0.4:.2f})'[ov1]")
            cur = "ov1"
            next_in += 1
        wm = overlays.get("wm")
        if wm:
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.3f}", "-i", wm]
            if vertical:
                pos = "x=(W-w)/2:y=H*0.70"
            else:
                pos = "x=W-w-W*0.02:y=H-h-H*0.03"
            parts.append(f"[{next_in}:v]format=rgba[wm];[{cur}][wm]overlay={pos}:shortest=1[ov2]")
            cur = "ov2"
            next_in += 1
        parts.append(f"[{cur}]format={'rgb24' if preview else 'yuv420p'}[vout]")
        maps += ["-map", "[vout]"]

    if want_audio:
        n_a = info.get("audio", 0)
        vg, vm = float(edit.get("vol_game", 1.0)), float(edit.get("vol_mic", 1.0))
        if n_a >= 3:   # rekaman Nexus Cut: 0 = campuran, 1 = game, 2 = mic
            parts.append(f"[0:a:1]volume={vg:.2f}[ag];[0:a:2]volume={vm:.2f}[am];"
                         f"[ag][am]amix=inputs=2:normalize=0:duration=first[a0]")
        elif n_a >= 1:
            parts.append(f"[0:a:0]volume={vg:.2f}[a0]")
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={L:.3f}[a0]")
        parts.append("[a0]aresample=48000,aformat=channel_layouts=stereo[ab]")
        if len(segs) > 1 or segs[0][2]:
            n = len(segs)
            parts.append(f"[ab]asplit={n}" + "".join(f"[q{i}]" for i in range(n)))
            for i, (s, e, mid) in enumerate(segs):
                chain = f"[q{i}]atrim={s:.3f}:{e:.3f},asetpts=PTS-STARTPTS"
                if mid and slow:
                    chain += f",atempo={SLOWMO}"
                parts.append(chain + f"[r{i}]")
            parts.append("".join(f"[r{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[aout]")
        else:
            parts.append("[ab]anull[aout]")
        maps += ["-map", "[aout]"]

    return inputs, ";".join(parts), maps, dur, (OW, OH)


def overlays_for(plan, edit, fmt, preview, color, wm_text, logo):
    _, _, OW, OH = _sizes(fmt, preview)
    ov = {}
    if edit.get("title_on") and edit.get("title", "").strip():
        ov["title"] = title_png(edit["title"].strip(), plan.name.upper(), color, OW)
    if wm_text:
        ov["wm"] = watermark_png(wm_text, OW, OH, logo)
    return ov


def preview_cmds(ffmpeg, plan, edit, fmt, info, overlays, skip=0.0, fps=20):
    """Dua perintah ffmpeg untuk preview: gambar (rgb24) dan suara (s16le 48k stereo)."""
    if fmt == "fast":
        fmt = "accurate"
    base = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    ss = ["-ss", f"{skip:.3f}"] if skip > 0.05 else []
    i_v, g_v, m_v, dur, size = build_graph(plan, edit, fmt, info, preview=True, fps=fps,
                                           want_audio=False, overlays=overlays)
    vcmd = base + i_v + ["-filter_complex", g_v] + m_v + ss + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    i_a, g_a, m_a, _, _ = build_graph(plan, edit, fmt, info, preview=True, fps=fps,
                                      want_video=False, overlays={})
    acmd = base + i_a + ["-filter_complex", g_a] + m_a + ss + ["-f", "s16le", "-ar", "48000", "-ac", "2", "-"]
    return vcmd, acmd, size, dur


def export_cmd(ffmpeg, plan, edit, fmt, info, overlays, out, fps=FPS_EXPORT):
    i_, g, m, dur, _ = build_graph(plan, edit, fmt, info, preview=False, fps=fps, overlays=overlays)
    return ([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-nostdin"] + i_ +
            ["-filter_complex", g] + m +
            ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", out]), dur


def fast_cmd(ffmpeg, plan, out):
    L = plan.end - plan.start
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-nostdin", "-ss", f"{plan.start:.3f}",
            "-i", plan.video, "-t", f"{L:.3f}", "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
            "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", out]


TRANSITIONS = {"fade": "fade", "hitam": "fadeblack", "geser": "slideleft", "tanpa": None}


def montage_cmd(ffmpeg, files: list[str], durations: list[float], transition: str, out: str,
                fps=FPS_EXPORT, td=0.5):
    """Gabung beberapa klip (format sama) jadi satu video, dengan transisi."""
    tr = TRANSITIONS.get(transition)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-nostdin"]
    for f in files:
        cmd += ["-i", f]
    n = len(files)
    parts = []
    for i in range(n):
        parts.append(f"[{i}:v]settb=AVTB,fps={fps},format=yuv420p,setsar=1[v{i}]")
        parts.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
    if n == 1:
        parts.append("[v0]null[vo];[a0]anull[ao]")
    elif not tr:
        parts.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vo][ao]")
    else:
        td = min(td, min(durations) / 3)
        vprev, aprev, off = "v0", "a0", 0.0
        for i in range(1, n):
            off += durations[i - 1] - td
            vo, ao = (f"x{i}", f"y{i}") if i < n - 1 else ("vo", "ao")
            parts.append(f"[{vprev}][v{i}]xfade=transition={tr}:duration={td:.2f}:offset={off:.3f}[{vo}]")
            parts.append(f"[{aprev}][a{i}]acrossfade=d={td:.2f}[{ao}]")
            vprev, aprev = vo, ao
    cmd += ["-filter_complex", ";".join(parts), "-map", "[vo]", "-map", "[ao]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
    return cmd


def run(cmd) -> tuple[bool, str]:
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **_no_window())
    return r.returncode == 0, r.stderr.strip()[-400:]


def run_progress(cmd, duration: float, on_progress=None) -> tuple[bool, str]:
    """Jalankan ffmpeg sambil membaca progres (0..1) dari -progress."""
    cmd = cmd[:-1] + ["-progress", "pipe:1", "-nostats", cmd[-1]]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         text=True, errors="replace", **_no_window())
    import threading
    err = []
    threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()
    for line in p.stdout:
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                us = int(line.split("=", 1)[1])
            except ValueError:
                continue
            if on_progress and duration > 0:
                on_progress(min(1.0, us / 1e6 / duration))
    p.wait()
    return p.returncode == 0, ("".join(err)).strip()[-400:]


class ExportJob:
    """Ekspor klip terpilih (satu file per klip, atau satu montage)."""

    def __init__(self, ffmpeg, plans, fmt, out_dir, vinfo, wm_text, logo, montage, transition,
                 colors=None, log=print, progress=None):
        self.ff, self.plans, self.fmt, self.out_dir = ffmpeg, plans, fmt, out_dir
        self.vinfo, self.wm, self.logo = vinfo, wm_text, logo
        self.montage, self.transition = montage, transition
        self.colors = colors or {}
        self.log, self.progress = log, progress or (lambda v: None)

    def _info(self, video):
        if video not in self.vinfo:
            self.vinfo[video] = probe_info(self.ff, video)
        return self.vinfo[video]

    def _render(self, p, fmt, out, done, total_w, weight):
        ed = getattr(p, "edit", None) or default_edit(p)
        info = self._info(p.video)
        ov = overlays_for(p, ed, fmt, False, self.colors.get(p.name.upper(), "#c8aa6e"), self.wm, self.logo)
        cmd, dur = export_cmd(self.ff, p, ed, fmt, info, ov, out)
        return run_progress(cmd, dur, lambda v: self.progress((done + v * weight) / total_w))

    def run(self) -> list[str]:
        os.makedirs(self.out_dir, exist_ok=True)
        fmt = self.fmt
        if self.montage and fmt == "fast":
            fmt = "accurate"
            self.log("Montage butuh render ulang, format Cepat diganti 16:9.")
        suffix = {"vertical": "_vertikal", "vcrop": "_vertikal-crop"}.get(fmt, "")
        n = len(self.plans)
        outs, parts = [], []
        tmp_dir = os.path.join(self.out_dir, ".nexuscut_tmp")
        total_w = n + (max(1, n // 2) if self.montage else 0)
        import time as _t
        for i, p in enumerate(self.plans, 1):
            base = os.path.splitext(os.path.basename(p.video))[0]
            stamp = _t.strftime("%H-%M-%S", _t.gmtime(p.start))
            self.log(f"[{i}/{n}] {', '.join(p.labels)}  ({p.end - p.start:.0f} dtk)")
            if self.montage:
                os.makedirs(tmp_dir, exist_ok=True)
                out = os.path.join(tmp_dir, f"part_{i:03d}.mp4")
            else:
                out = os.path.join(self.out_dir, f"{base}_{i:02d}_{p.name}_{stamp}{suffix}.mp4")
            if fmt == "fast":
                ok, err = run(fast_cmd(self.ff, p, out))
                self.progress(i / total_w)
            else:
                ok, err = self._render(p, fmt, out, i - 1, total_w, 1)
            if not ok:
                self.log(f"   GAGAL: {err[-300:]}")
                continue
            (parts if self.montage else outs).append(out)
        if self.montage and parts:
            base = os.path.splitext(os.path.basename(self.plans[0].video))[0]
            out = os.path.join(self.out_dir, f"{base}_montage_{_t.strftime('%H-%M-%S')}{suffix}.mp4")
            durs = [probe_info(self.ff, f)["duration"] or 1.0 for f in parts]
            tr = self.transition if len(parts) > 1 else "tanpa"
            self.log(f"Menggabung {len(parts)} klip jadi montage (transisi: {tr})...")
            cmd = montage_cmd(self.ff, parts, durs, tr, out)
            td = 0.5 if TRANSITIONS.get(tr) else 0.0
            total = sum(durs) - td * (len(parts) - 1)
            ok, err = run_progress(cmd, total, lambda v: self.progress((n + v * (total_w - n)) / total_w))
            if ok:
                outs.append(out)
            else:
                self.log(f"   Montage GAGAL: {err[-300:]}")
            for f in parts:
                try:
                    os.remove(f)
                except OSError:
                    pass
            try:
                os.rmdir(tmp_dir)
            except OSError:
                pass
        self.progress(1.0)
        return outs
