"""
Nexus Cut - app clipper untuk streamer League of Legends (Windows).

Tab "Live"       : jalankan selama stream. Tekan hotkey (default F9) untuk menandai
                   momen, dan kill/multikill/steal kamu ditandai otomatis dari game.
Tab "Editor": setelah stream, pilih file rekaman + sesi, lalu potong jadi klip.
"""
import datetime as dt
import json
import os
import queue
import sys
import threading
import time
import shutil
from tkinter import filedialog, messagebox

import customtkinter as ctk

import clipper_core as core
import logging
LOG = logging.getLogger("nexuscut")
import recorder as rec
import player as rp

import updater as upd
import icons
import editor as ed_mod
import champions

APP_DIR = upd.app_dir()
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)     # file bawaan (ikon) di dalam .exe
CONFIG = os.path.join(APP_DIR, "config.json")
DEFAULT_CFG = {
    "hotkey": "f9",
    "sessions_dir": os.path.join(APP_DIR, "sesi"),
    "clips_dir": os.path.join(os.path.expanduser("~"), "Videos", "Nexus Cut", "Klip"),
    "obs_enabled": False, "obs_host": "localhost", "obs_port": 4455, "obs_password": "",
    "kills": True, "deaths": False, "assists": False, "objectives": True, "aces": True,
    "mode": "accurate", "wm_on": True, "wm_text": "PapahUke", "montage": False, "transition": "Fade",
    "update_repo": "",
    "overlay": False, "sound": False, "cfg_ver": 3, "champ_icons": True,
    "rec_enabled": True, "rec_game_audio": True, "rec_mic": True, "rec_monitor": 0,
    "rec_dir": os.path.join(os.path.expanduser("~"), "Videos", "Nexus Cut"),
}

# ---- palet warna (gelap, aksen emas & cyan ala Hextech) ----
BG = "#0b0f17"
PANEL = "#131a26"
PANEL_2 = "#1a2333"
BORDER = "#243047"
TEXT = "#e6edf7"
MUTED = "#8593ab"
GOLD = "#c8aa6e"
GOLD_HOVER = "#d9bf86"
CYAN = "#0ac8b9"
RED = "#e84057"
RED_HOVER = "#f05a6e"

KIND_COLORS = {
    "PENTAKILL": "#ff4d6d", "QUADRAKILL": "#ff7b54", "TRIPLEKILL": "#ffb347",
    "DOUBLEKILL": "#f5d061", "KILL": "#4ade80", "FIRSTBLOOD": "#f87171",
    "STEAL": "#c084fc", "BARON": "#a78bfa", "DRAGON": "#60a5fa", "ACE": "#22d3ee",
    "DEATH": "#94a3b8", "MANUAL": GOLD, "ASSIST": "#38bdf8",
}
KIND_TEXT = {"MANUAL": "MANUAL", "FIRSTBLOOD": "FIRST BLOOD"}
MODES = {"Cepat": "fast", "16:9": "accurate", "9:16 Blur": "vertical", "9:16 Crop": "vcrop"}

FONT = "Segoe UI"

_ICON_CACHE = {}


def kind_icon(kind, size=18):
    """Ikon momen sebagai CTkImage (gambar 2x supaya tajam di layar HiDPI)."""
    key = (kind, size)
    if key not in _ICON_CACHE:
        img = icons.icon(kind, KIND_COLORS.get(kind, GOLD), size * 2)
        _ICON_CACHE[key] = ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
    return _ICON_CACHE[key]


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    # v2: notifikasi & bunyi dimatikan default (mengganggu saat main)
    if cfg.get("cfg_ver", 1) < 2:
        cfg["overlay"], cfg["sound"], cfg["cfg_ver"] = False, False, 2
    # v3: editor baru; format default 16:9 supaya efek (teks, slow-mo, dll) terpakai
    if cfg.get("cfg_ver", 2) < 3:
        if cfg.get("mode") == "fast":
            cfg["mode"] = "accurate"
        cfg["cfg_ver"] = 3
    # folder klip lama -> satukan dengan folder rekaman supaya gampang dicari
    if os.path.normcase(cfg["clips_dir"]) == os.path.normcase(os.path.join(os.path.expanduser("~"), "Videos", "LoL Clips")):
        cfg["clips_dir"] = DEFAULT_CFG["clips_dir"]
    return cfg


def save_cfg(cfg):
    try:
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


def fmt_t(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"


def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=14, border_width=1,
                        border_color=BORDER, **kw)


def section_title(parent, text):
    return ctk.CTkLabel(parent, text=text.upper(), text_color=MUTED,
                        font=ctk.CTkFont(FONT, 11, "bold"))


class Meter(ctk.CTkCanvas):
    """Meter audio bergaya mixer: hijau / kuning / merah, skala -60..0 dB."""
    ZONES = [(0.0, 0.67, "#1f4d2e", "#3ddc84"), (0.67, 0.85, "#4d4620", "#f5d061"), (0.85, 1.0, "#4d1f26", "#ff4d6d")]

    def __init__(self, master, **kw):
        super().__init__(master, height=10, bg=PANEL, highlightthickness=0, **kw)
        self.value = 0.0
        self.bind("<Configure>", lambda e: self.draw())

    def set_peak(self, peak: float):
        import math
        db = 20 * math.log10(peak) if peak > 1e-5 else -100
        v = max(0.0, min(1.0, (db + 60) / 60))
        self.value = v if v > self.value else max(0.0, self.value - 0.04)
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        for a, b, dim, bright in self.ZONES:
            x0, x1 = a * w, b * w
            self.create_rectangle(x0, 0, x1, h, fill=dim, width=0)
            if self.value > a:
                self.create_rectangle(x0, 0, min(x1, self.value * w), h, fill=bright, width=0)
        for i in range(1, 12):          # garis skala tiap 5 dB
            x = i * w / 12
            self.create_line(x, 0, x, h, fill=PANEL)


def dock(parent, title):
    """Panel bergaya 'dock' dengan judul di atas."""
    outer = ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=10, border_width=1, border_color=BORDER)
    bar = ctk.CTkFrame(outer, fg_color=PANEL_2, corner_radius=8, height=30)
    bar.pack(fill="x", padx=4, pady=(4, 0))
    bar.pack_propagate(False)
    ctk.CTkLabel(bar, text=title, font=ctk.CTkFont(FONT, 12, "bold"), text_color=TEXT).pack(side="left", padx=10)
    body = ctk.CTkFrame(outer, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=8, pady=8)
    outer.bar = bar
    return outer, body


class Timeline(ctk.CTkFrame):
    """Timeline editor: peta seluruh rekaman di atas, detail klip terpilih di bawah.

    Ujung klip bisa di-drag, klik di dalam klip untuk lompat ke detik itu, scroll mouse untuk zoom.
    """
    OV_H = 14          # tinggi peta rekaman (px kanvas)
    HANDLE = 8

    def __init__(self, master, on_select, on_trim, on_seek, **kw):
        super().__init__(master, fg_color=PANEL, corner_radius=10, border_width=1, border_color=BORDER, **kw)
        import tkinter as tk
        self.cv = tk.Canvas(self, bg=PANEL, highlightthickness=0, bd=0, width=200, height=80)
        self.cv.pack(fill="both", expand=True, padx=8, pady=6)
        self.on_select, self.on_trim, self.on_seek = on_select, on_trim, on_seek
        self.dur = 0.0
        self.clips = []        # (index, start, end, checked, kind)
        self.markers = []      # (t, kind)
        self.sel = None
        self.v0, self.v1 = 0.0, 60.0
        self.ph = None
        self.drag = None
        self.last_drag = None
        self._imgs = {}
        self.cv.bind("<Configure>", lambda e: self.redraw())
        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Motion>", self._hover)
        self.cv.bind("<MouseWheel>", lambda e: self._zoom(e.x, -1 if e.delta > 0 else 1))
        self.cv.bind("<Button-4>", lambda e: self._zoom(e.x, -1))
        self.cv.bind("<Button-5>", lambda e: self._zoom(e.x, 1))

    # ---- data
    def set_data(self, dur, clips, markers, sel, focus=True):
        self.dur = max(1.0, dur or max([e for _, _, e, _, _ in clips] + [1.0]))
        self.clips, self.markers = clips, markers
        self.sel = sel
        if focus:
            self.focus_sel()
        self.redraw()

    def clear(self):
        self.set_data(1.0, [], [], None, focus=False)

    def focus_sel(self):
        c = self._clip(self.sel)
        if not c:
            self.v0, self.v1 = 0.0, min(self.dur, 120.0)
            return
        _, s, e, _, _ = c
        pad = max(6.0, (e - s) * 0.45)
        self.v0, self.v1 = max(0.0, s - pad), min(self.dur, e + pad)

    def _clip(self, idx):
        return next((c for c in self.clips if c[0] == idx), None)

    def update_clip(self, idx, s, e):
        self.clips = [(i, s, e, ch, k) if i == idx else (i, s_, e_, ch, k) for i, s_, e_, ch, k in self.clips]
        self.redraw()

    # ---- koordinat
    def _geo(self):
        w = max(50, self.cv.winfo_width())
        h = max(60, self.cv.winfo_height())
        return w, h, self.OV_H + 10, h - 2      # lebar, tinggi, atas detail, bawah detail

    def _x(self, t):
        w = self._geo()[0]
        return (t - self.v0) / max(0.01, self.v1 - self.v0) * w

    def _t(self, x):
        w = self._geo()[0]
        return self.v0 + x / w * (self.v1 - self.v0)

    def _icon(self, kind):
        if kind not in self._imgs:
            from PIL import ImageTk
            self._imgs[kind] = ImageTk.PhotoImage(icons.icon(kind, KIND_COLORS.get(kind, GOLD), 16), master=self.cv)
        return self._imgs[kind]

    # ---- gambar
    def redraw(self):
        cv = self.cv
        cv.delete("all")
        w, h, top, bot = self._geo()
        # peta seluruh rekaman
        cv.create_rectangle(0, 0, w, self.OV_H, fill=PANEL_2, outline="")
        k = w / self.dur
        for i, s, e, ch, kind in self.clips:
            col = GOLD if i == self.sel else (CYAN if ch else BORDER)
            cv.create_rectangle(s * k, 2, max(s * k + 2, e * k), self.OV_H - 2, fill=col, outline="")
        cv.create_rectangle(self.v0 * k, 0, self.v1 * k, self.OV_H, outline=TEXT, width=1)
        # penggaris
        cv.create_rectangle(0, top, w, bot, fill="#0f1520", outline=BORDER)
        span = self.v1 - self.v0
        step = next((s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if span / s <= w / 70), 900)
        t = (int(self.v0 // step) + 1) * step
        while t < self.v1:
            x = self._x(t)
            cv.create_line(x, top, x, top + 6, fill=MUTED)
            cv.create_text(x + 3, top + 3, text=fmt_t(t), anchor="nw", fill=MUTED, font=(FONT, 8))
            t += step
        ty0, ty1 = top + 18, bot - 4
        # klip
        for i, s, e, ch, kind in self.clips:
            if e < self.v0 or s > self.v1:
                continue
            x0, x1 = self._x(s), self._x(e)
            if i == self.sel:
                cv.create_rectangle(x0, ty0, x1, ty1, fill="#2b2618", outline=GOLD, width=2)
                for xx in (x0, x1):
                    cv.create_rectangle(xx - self.HANDLE / 2, ty0 - 2, xx + self.HANDLE / 2, ty1 + 2,
                                        fill=GOLD, outline="")
                    for dy in (-5, 0, 5):
                        ym = (ty0 + ty1) / 2 + dy
                        cv.create_line(xx - 2, ym, xx + 2, ym, fill="#3a3020")
                cv.create_text(x0 + 8, ty1 - 4, anchor="sw", fill=GOLD, font=(FONT, 9, "bold"),
                               text=f"{fmt_t(s)} – {fmt_t(e)}  ({e - s:.0f} dtk)")
            else:
                cv.create_rectangle(x0, ty0 + 6, x1, ty1 - 6, fill=PANEL_2 if ch else BG,
                                    outline=CYAN if ch else BORDER)
        # momen
        for t, kind in self.markers:
            if self.v0 <= t <= self.v1:
                x = self._x(t)
                cv.create_line(x, ty0, x, ty1, fill=KIND_COLORS.get(kind, GOLD), width=2)
                cv.create_image(x, ty0 + 1, image=self._icon(kind), anchor="s")
            # titik di peta
            xo = t * k
            cv.create_line(xo, 0, xo, 4, fill=KIND_COLORS.get(kind, GOLD))
        self.ph_line = cv.create_line(-10, top, -10, bot, fill="#ffffff", width=2)
        self.set_playhead(self.ph)

    def set_playhead(self, t):
        self.ph = t
        if not hasattr(self, "ph_line"):
            return
        w, h, top, bot = self._geo()
        x = self._x(t) if t is not None and self.v0 <= t <= self.v1 else -10
        self.cv.coords(self.ph_line, x, top, x, bot)

    # ---- mouse
    def _near_handle(self, x):
        c = self._clip(self.sel)
        if not c:
            return None
        _, s, e, _, _ = c
        if abs(x - self._x(s)) <= self.HANDLE:
            return "start"
        if abs(x - self._x(e)) <= self.HANDLE:
            return "end"
        return None

    def _hover(self, e):
        self.cv.configure(cursor="sb_h_double_arrow" if e.y > self.OV_H and self._near_handle(e.x) else "hand2")

    def _press(self, e):
        w = self._geo()[0]
        if e.y <= self.OV_H + 4:           # klik di peta: pilih klip terdekat
            t = e.x / w * self.dur
            hit = min(self.clips, key=lambda c: 0 if c[1] <= t <= c[2] else min(abs(c[1] - t), abs(c[2] - t)),
                      default=None)
            if hit:
                self.on_select(hit[0])
            return
        hd = self._near_handle(e.x)
        if hd:
            self.drag = hd
            return
        t = self._t(e.x)
        for i, s, en, ch, kind in self.clips:
            if s <= t <= en:
                if i == self.sel:
                    self.on_seek(i, t)
                else:
                    self.on_select(i)
                return

    def _motion(self, e):
        if not self.drag:
            return
        c = self._clip(self.sel)
        if not c:
            return
        i, s, en, ch, kind = c
        t = max(0.0, min(self.dur, self._t(e.x)))
        if self.drag == "start":
            s = min(t, en - 2)
        else:
            en = max(t, s + 2)
        self.update_clip(i, s, en)
        self.on_trim(i, s, en, False)

    def _release(self, e):
        if self.drag:
            c = self._clip(self.sel)
            self.last_drag, self.drag = self.drag, None
            if c:
                self.on_trim(c[0], c[1], c[2], True)

    def _zoom(self, x, direction):
        t = self._t(x)
        f = 1.25 if direction > 0 else 0.8
        span = min(self.dur, max(4.0, (self.v1 - self.v0) * f))
        r = x / max(1, self._geo()[0])
        self.v0 = max(0.0, t - span * r)
        self.v1 = min(self.dur, self.v0 + span)
        self.v0 = max(0.0, self.v1 - span)
        self.redraw()


class App(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.title(f"{upd.APP_NAME} {upd.APP_VERSION}  ·  by {upd.AUTHOR}")
        self.cfg = load_cfg()
        self.champ_icons = champions.ChampionIcons(os.path.join(APP_DIR, "cache", "champion"),
                                                   self.cfg.get("champ_icons", True))
        self._champ_lbls = {}
        self.geometry(f"1280x{self.FULL_H}" if self.cfg.get("preview", True) else f"1280x{self.COMPACT_MIN_H}")
        self.minsize(1080, 720 if self.cfg.get("preview", True) else self.COMPACT_MIN_H)
        self._set_icon()
        self.after(300, self._set_icon)   # CustomTkinter menimpa ikon setelah ~200 ms
        self.q = queue.Queue()
        self.session = None
        self.watcher = None
        self.obs = None
        self.hotkey_handle = None
        self.recorder = None
        self.rec_t0 = None
        self._game_seen = False
        self.counts = {"kills": 0, "assists": 0, "multi": 0, "obj": 0, "manual": 0}
        self._preview_img = None
        self._preview_stop = threading.Event()

        self.f_title = ctk.CTkFont(FONT, 18, "bold")
        self.f_h = ctk.CTkFont(FONT, 14, "bold")
        self.f_body = ctk.CTkFont(FONT, 13)
        self.f_small = ctk.CTkFont(FONT, 12)
        self.f_big = ctk.CTkFont(FONT, 20, "bold")

        # variabel pengaturan (dipakai panel & jendela Pengaturan)
        self.hotkey_var = ctk.StringVar(value=self.cfg["hotkey"])
        self.rec_on = ctk.BooleanVar(value=self.cfg["rec_enabled"])
        self.rec_game = ctk.BooleanVar(value=self.cfg["rec_game_audio"])
        self.rec_mic = ctk.BooleanVar(value=self.cfg["rec_mic"])
        self.rec_dir = ctk.StringVar(value=self.cfg["rec_dir"])
        self.rec_monitor = ctk.StringVar(value=str(self.cfg.get("rec_monitor", 0) + 1))
        self.obs_on = ctk.BooleanVar(value=self.cfg["obs_enabled"])
        self.obs_port = ctk.StringVar(value=str(self.cfg["obs_port"]))
        self.obs_pw = ctk.StringVar(value=self.cfg["obs_password"])
        self.preview_on = ctk.BooleanVar(value=self.cfg.get("preview", True))
        self.status = ctk.StringVar(value="Siap. Klik Mulai Sesi sebelum main atau live.")

        self._build_header()
        self._build_statusbar()
        self.tabs = ctk.CTkTabview(
            self, fg_color=BG, segmented_button_fg_color=PANEL,
            segmented_button_selected_color=GOLD, segmented_button_selected_hover_color=GOLD_HOVER,
            segmented_button_unselected_color=PANEL, segmented_button_unselected_hover_color=PANEL_2,
            text_color=TEXT, corner_radius=10, anchor="w", command=self._on_tab)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self.tabs._segmented_button.configure(font=self.f_h, height=32)
        self.live_tab = self.tabs.add("  Studio  ")
        self.cut_tab = self.tabs.add("  Editor  ")
        self._build_live()
        self._build_cut()
        self.preview_on.trace_add("write", lambda *a: self._apply_preview_layout())
        self.after(200, lambda: self._apply_preview_layout(startup=True))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._drain)
        self.after(150, self._tick_ui)
        self.after(1500, self._check_ffmpeg)
        self.after(4000, lambda: self.check_update(silent=True))
        threading.Thread(target=self._preview_loop, daemon=True).start()

    # ------------------------------------------------------------------ header & status bar
    def _build_header(self):
        h = ctk.CTkFrame(self, fg_color="transparent")
        h.pack(fill="x", padx=16, pady=(10, 0))
        try:
            from PIL import Image
            img = Image.open(os.path.join(RES_DIR, "icon.png"))
            logo = ctk.CTkLabel(h, text="", image=ctk.CTkImage(img, size=(34, 34)))
        except Exception:
            logo = ctk.CTkLabel(h, text="◆", text_color=GOLD, font=ctk.CTkFont(FONT, 22, "bold"))
        logo.pack(side="left")
        ctk.CTkLabel(h, text=upd.APP_NAME, font=self.f_title, text_color=TEXT).pack(side="left", padx=(8, 6))
        ctk.CTkLabel(h, text=f"by {upd.AUTHOR}", font=ctk.CTkFont(FONT, 12, "bold"),
                     text_color=GOLD).pack(side="left", pady=(4, 0))
        ctk.CTkButton(h, text="⚙  Pengaturan", width=120, height=30, fg_color=PANEL, hover_color=PANEL_2,
                      border_width=1, border_color=BORDER, text_color=TEXT, font=self.f_small,
                      command=self.open_settings).pack(side="right")
        self.update_btn = ctk.CTkButton(h, text="", width=10, height=30, fg_color=CYAN, hover_color="#26dccd",
                                        text_color="#111", font=ctk.CTkFont(FONT, 12, "bold"),
                                        command=self.do_update)
        self._update_info = None

    def _build_statusbar(self):
        sb = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0, height=30)
        sb.pack(side="bottom", fill="x")
        sb.pack_propagate(False)
        ctk.CTkLabel(sb, textvariable=self.status, font=self.f_small, text_color=MUTED,
                     anchor="w").pack(side="left", padx=12, fill="x", expand=True)
        self.disk_lbl = ctk.CTkLabel(sb, text="", font=self.f_small, text_color=MUTED)
        self.disk_lbl.pack(side="right", padx=12)
        self.enc_lbl = ctk.CTkLabel(sb, text="", font=self.f_small, text_color=MUTED)
        self.enc_lbl.pack(side="right", padx=12)
        self.game_lbl = ctk.CTkLabel(sb, text="", font=self.f_small, text_color=MUTED)
        self.game_lbl.pack(side="right", padx=12)
        self.pill = ctk.CTkLabel(sb, text="●  Siap", font=ctk.CTkFont(FONT, 12, "bold"), text_color=MUTED)
        self.pill.pack(side="right", padx=12)

    # ------------------------------------------------------------------ update & ffmpeg
    def check_update(self, silent=True):
        repo = self.cfg.get("update_repo") or upd.UPDATE_REPO
        if not repo:
            if not silent:
                messagebox.showinfo("Nexus Cut", "Sumber update belum diatur.")
            return

        def work():
            try:
                info = upd.check(repo)
            except Exception as e:
                LOG.info("Cek update gagal: %r", e)
                info, err = None, e
            else:
                err = None
            self.after(0, lambda: self._on_update_checked(info, err, silent))
        threading.Thread(target=work, daemon=True).start()

    def _on_update_checked(self, info, err, silent):
        if info:
            self._update_info = info
            self.update_btn.configure(text=f"⬇  Update ke {info['version']}", width=160)
            self.update_btn.pack(side="right", padx=8)
            LOG.info("Update tersedia: %s", info["version"])
        elif not silent:
            messagebox.showinfo("Nexus Cut", f"Gagal cek update: {err}" if err
                                else f"Sudah versi terbaru ({upd.APP_VERSION}).")

    def do_update(self):
        info = self._update_info
        if not info:
            return
        if self.recorder or self.watcher:
            messagebox.showinfo("Nexus Cut", "Stop Sesi dulu sebelum update."); return
        notes = f"\n\nYang baru:\n{info['notes']}" if info.get("notes") else ""
        if not messagebox.askyesno("Update Nexus Cut",
                                   f"Pasang versi {info['version']} sekarang? App akan dibuka ulang.{notes}"):
            return
        self.update_btn.configure(state="disabled", text="Mengunduh... 0%")

        def work():
            try:
                cmd = upd.install(info, progress=lambda f: self.after(
                    0, lambda: self.update_btn.configure(text=f"Mengunduh... {int(f * 100)}%")))
                self.after(0, lambda: self._finish_update(cmd))
            except Exception as e:
                LOG.exception("Update gagal")
                self.after(0, lambda: (messagebox.showerror("Nexus Cut", f"Update gagal: {e}"),
                                       self.update_btn.configure(state="normal",
                                                                 text=f"⬇  Update ke {info['version']}")))
        threading.Thread(target=work, daemon=True).start()

    def _finish_update(self, cmd):
        LOG.info("Update terpasang, membuka ulang")
        try:
            upd.restart_after_update(cmd)
        finally:
            self.on_close()

    def _check_ffmpeg(self):
        if core.find_ffmpeg():
            return
        if not messagebox.askyesno("Nexus Cut", "ffmpeg (alat untuk merekam & memotong video) belum ada.\n"
                                                  "Unduh sekarang? Ukurannya sekitar 100 MB, sekali saja."):
            self.status.set("ffmpeg belum ada: rekam & potong klip belum bisa dipakai.")
            return

        def work():
            try:
                upd.download_ffmpeg(progress=lambda f: self.q.put(
                    ("status", f"Mengunduh ffmpeg... {int(f * 100)}%")))
                self.q.put(("status", "ffmpeg siap dipakai."))
                self.player.ffmpeg = core.find_ffmpeg()
            except Exception as e:
                LOG.exception("Unduh ffmpeg gagal")
                self.q.put(("status", f"Gagal mengunduh ffmpeg: {e}. Coba: winget install Gyan.FFmpeg"))
        threading.Thread(target=work, daemon=True).start()

    def _set_icon(self):
        ico, png = os.path.join(RES_DIR, "icon.ico"), os.path.join(RES_DIR, "icon.png")
        try:
            if os.name == "nt" and os.path.isfile(ico):
                self.iconbitmap(ico)
            elif os.path.isfile(png):
                import tkinter as tk
                self._icon_img = tk.PhotoImage(file=png)
                self.iconphoto(True, self._icon_img)
        except Exception:
            pass

    def _set_pill(self, text, color):
        self.pill.configure(text=f"●  {text}", text_color=color)

    # ------------------------------------------------------------------ Studio tab
    def _build_live(self):
        f = self.live_tab
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)

        # ---- preview
        pv = ctk.CTkFrame(f, fg_color="#000000", corner_radius=10, border_width=1, border_color=BORDER)
        pv.grid(row=0, column=0, sticky="nsew", pady=(2, 8))
        self.preview = ctk.CTkLabel(pv, text="Preview mati", text_color=MUTED, font=self.f_body)
        self.preview.pack(fill="both", expand=True, padx=2, pady=2)
        self.preview_box = pv
        ctk.CTkSwitch(pv, text="Preview", variable=self.preview_on, font=self.f_small, text_color=TEXT,
                      progress_color=CYAN, bg_color="#000000", width=90).place(relx=1.0, x=-12, y=10, anchor="ne")

        # ---- docks
        docks = ctk.CTkFrame(f, fg_color="transparent", height=250)
        self.docks = docks
        docks.grid(row=1, column=0, sticky="ew")
        docks.grid_propagate(False)
        docks.rowconfigure(0, weight=1)
        for i, w in enumerate((5, 3, 4, 3)):
            docks.columnconfigure(i, weight=w, uniform="d")

        # Momen
        d, body = dock(docks, "Momen")
        d.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self.count_lbl = ctk.CTkLabel(d.bar, text="0", font=self.f_small, text_color="#111",
                                      fg_color=GOLD, corner_radius=8, width=26, height=20)
        self.count_lbl.pack(side="left")
        self.stat_lbls = {}
        for key, kind in [("manual", "MANUAL"), ("obj", "BARON"), ("multi", "TRIPLEKILL"),
                          ("assists", "ASSIST"), ("kills", "KILL")]:
            lbl = ctk.CTkLabel(d.bar, text=" 0", image=kind_icon(kind, 16), compound="left",
                               font=self.f_small, text_color=KIND_COLORS[kind])
            lbl.pack(side="right", padx=5)
            self.stat_lbls[key] = (lbl, "")
        self.list = ctk.CTkScrollableFrame(body, fg_color="transparent")
        self.list.pack(fill="both", expand=True)
        self.empty_lbl = ctk.CTkLabel(self.list, text="Belum ada momen.\nKill & multikill muncul di sini otomatis.",
                                      font=self.f_small, text_color=MUTED)
        self.empty_lbl.pack(pady=30)

        # Tandai otomatis
        d, body = dock(docks, "Tandai Otomatis")
        d.grid(row=0, column=1, sticky="nsew", padx=4)
        self.opt_vars = {}
        for key, text, kind in [("kills", "Kill & multikill", "KILL"), ("objectives", "Dragon, Baron, steal", "DRAGON"),
                                ("aces", "Ace tim", "ACE"), ("assists", "Assist", "ASSIST"),
                                ("deaths", "Mati (momen lucu)", "DEATH")]:
            v = ctk.BooleanVar(value=self.cfg[key]); self.opt_vars[key] = v
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", pady=3)
            ctk.CTkSwitch(row, text="", variable=v, width=40, progress_color=CYAN,
                          switch_width=34, switch_height=16).pack(side="left")
            ctk.CTkLabel(row, text=f"  {text}", image=kind_icon(kind, 16), compound="left",
                         font=self.f_small, text_color=TEXT).pack(side="left")

        # Mixer audio
        d, body = dock(docks, "Mixer Audio")
        d.grid(row=0, column=2, sticky="nsew", padx=4)
        self.meters = {}
        for key, name, var in [("game", "Suara Game", self.rec_game), ("mic", "Mic", self.rec_mic)]:
            ch = ctk.CTkFrame(body, fg_color="transparent")
            ch.pack(fill="x", pady=(6, 10))
            top = ctk.CTkFrame(ch, fg_color="transparent")
            top.pack(fill="x")
            ctk.CTkLabel(top, text=name, font=self.f_body, text_color=TEXT).pack(side="left")
            db = ctk.CTkLabel(top, text="-∞ dB", font=self.f_small, text_color=MUTED)
            db.pack(side="right")
            row = ctk.CTkFrame(ch, fg_color="transparent")
            row.pack(fill="x", pady=(4, 0))
            btn = ctk.CTkButton(row, text="", width=34, height=26, fg_color=PANEL_2, hover_color=BORDER,
                                font=self.f_body)
            btn.configure(command=lambda v=var, b=btn: (v.set(not v.get()), self._mute_icon(v, b)))
            btn.pack(side="right", padx=(8, 0))
            m = Meter(row, width=100)
            m.pack(side="left", fill="x", expand=True)
            self._mute_icon(var, btn)
            self.meters[key] = (m, db)
        ctk.CTkLabel(body, text="Ikon speaker: ikut direkam atau tidak.\nBerlaku saat Mulai Sesi berikutnya.",
                     font=ctk.CTkFont(FONT, 11), text_color=MUTED, justify="left").pack(anchor="w", pady=(4, 0))

        # Kontrol
        d, body = dock(docks, "Kontrol")
        d.grid(row=0, column=3, sticky="nsew", padx=(4, 0))
        self.start_btn = ctk.CTkButton(body, text="▶  Mulai Sesi", height=40, corner_radius=8, font=self.f_h,
                                       fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#111",
                                       command=self.toggle_session)
        self.start_btn.pack(fill="x", pady=(2, 6))
        ctk.CTkButton(body, text="★  Tandai Momen", height=36, corner_radius=8, font=self.f_body,
                      fg_color=PANEL_2, hover_color=BORDER, border_width=1, border_color=GOLD,
                      text_color=GOLD, command=self.mark_manual).pack(fill="x", pady=4)
        ctk.CTkSwitch(body, text="Rekam langsung dari app", variable=self.rec_on, font=self.f_small,
                      text_color=TEXT, progress_color=CYAN, switch_width=34, switch_height=16).pack(anchor="w", pady=(8, 4))
        ctk.CTkSwitch(body, text="Tampilkan preview layar", variable=self.preview_on, font=self.f_small,
                      text_color=TEXT, progress_color=CYAN, switch_width=34, switch_height=16).pack(anchor="w", pady=4)
        self.hk_lbl = ctk.CTkLabel(body, text="", font=self.f_small, text_color=MUTED, justify="left")
        self.hk_lbl.pack(anchor="w", pady=(4, 0))
        self._refresh_hint()

    def _refresh_hint(self):
        self.hk_lbl.configure(text=f"Hotkey tandai: {self.hotkey_var.get().upper() or 'F9'}")

    def _mute_icon(self, var, btn):
        btn.configure(text="🔊" if var.get() else "🔇", text_color=TEXT if var.get() else RED)

    # ------------------------------------------------------------------ preview & meter
    FULL_H, COMPACT_MIN_H = 880, 480

    def _unscale(self, px):
        try:
            return int(self._reverse_window_scaling(px))
        except Exception:
            return int(px)

    def _set_height(self, h):
        if self.state() != "normal":      # jangan ganggu kalau jendela di-maximize
            return
        w = self._unscale(self.winfo_width())
        self.geometry(f"{w}x{int(h)}")

    def _apply_preview_layout(self, startup=False):
        """Preview mati: kotak hitam disembunyikan, panel bawah naik, jendela Studio jadi ringkas."""
        f = self.live_tab
        self.update_idletasks()
        if self.preview_on.get():
            self.preview_box.grid()
            f.rowconfigure(0, weight=1)
            f.rowconfigure(1, weight=0)
            self.docks.grid_configure(sticky="ew")
            self.minsize(1080, 720)
            if self._unscale(self.winfo_height()) < self.FULL_H - 20:
                self._set_height(self.FULL_H)
        else:
            gone = self._unscale(self.preview_box.winfo_height()) + 10 if self.preview_box.winfo_ismapped() else 0
            self.preview_box.grid_remove()
            f.rowconfigure(0, weight=0)
            f.rowconfigure(1, weight=1)
            self.docks.grid_configure(sticky="nsew")
            self.minsize(1080, self.COMPACT_MIN_H)
            if self._on_studio():
                cur = self._unscale(self.winfo_height())
                target = self.COMPACT_MIN_H if startup or not gone else max(self.COMPACT_MIN_H, cur - gone)
                self._set_height(target)

    def _on_studio(self):
        return self.tabs.get() == "  Studio  "

    def _on_tab(self):
        # Tab Editor butuh ruang; Studio tanpa preview cukup ringkas.
        if self.preview_on.get():
            return
        if self._on_studio():
            self._set_height(self.COMPACT_MIN_H)
        elif self._unscale(self.winfo_height()) < self.FULL_H - 20:
            self._set_height(self.FULL_H)

    def _preview_loop(self):
        try:
            from PIL import ImageGrab
        except Exception:
            return
        while not self._preview_stop.is_set():
            if self.preview_on.get():
                try:
                    mons = rec.list_monitors()
                    idx = int(self.cfg.get("rec_monitor", 0))
                    if mons and idx < len(mons):
                        img = ImageGrab.grab(bbox=mons[idx], all_screens=True)
                    else:
                        img = ImageGrab.grab()
                    img.thumbnail((960, 540))
                    self._preview_img = img
                except Exception:
                    self._preview_img = None
            time.sleep(0.25)

    def _tick_ui(self):
        # preview
        if self.preview_on.get() and self._preview_img is not None:
            w = max(self.preview.winfo_width() - 4, 50)
            h = max(self.preview.winfo_height() - 4, 50)
            img = self._preview_img
            scale = min(w / img.width, h / img.height)
            size = (int(img.width * scale), int(img.height * scale))
            self._pv_ctkimg = ctk.CTkImage(img, size=size)   # simpan referensi, kalau tidak Tk menghapus gambarnya
            self.preview.configure(image=self._pv_ctkimg, text="")
        elif not self.preview_on.get() and getattr(self, "_pv_ctkimg", None) is not None:
            self.preview.configure(image=None, text="Preview mati (hemat CPU)")
            try:
                self.preview._label.configure(image="")   # CTkLabel tidak melepas gambar Tk-nya sendiri
            except Exception:
                pass
            self._pv_ctkimg = None
        self._tick_player()
        # meter audio
        levels = self.recorder.levels() if self.recorder else {}
        import math
        for key, (m, db) in self.meters.items():
            peak = levels.get(key, 0.0)
            m.set_peak(peak)
            db.configure(text=f"{20 * math.log10(peak):.0f} dB" if peak > 1e-5 else "-∞ dB")
        self.after(50 if (self.recorder or self.player.playing) else 200, self._tick_ui)

    # ------------------------------------------------------------------ Pengaturan
    def open_settings(self):
        if getattr(self, "_settings", None) and self._settings.winfo_exists():
            self._settings.focus(); return
        w = ctk.CTkToplevel(self, fg_color=BG)
        self._settings = w
        w.title("Pengaturan")
        w.geometry("540x720")
        w.transient(self)
        w.after(200, lambda: (w.lift(), w.focus()))
        sw = dict(font=self.f_body, text_color=TEXT, progress_color=CYAN)

        def section(t):
            ctk.CTkLabel(w, text=t.upper(), text_color=MUTED,
                         font=ctk.CTkFont(FONT, 11, "bold")).pack(anchor="w", padx=20, pady=(16, 4))

        def row(label, widget_fn):
            r = ctk.CTkFrame(w, fg_color="transparent")
            r.pack(fill="x", padx=20, pady=4)
            ctk.CTkLabel(r, text=label, font=self.f_body, text_color=TEXT, width=150, anchor="w").pack(side="left")
            widget_fn(r).pack(side="left", fill="x", expand=True)
            return r

        section("Umum")
        row("Hotkey tandai momen", lambda r: ctk.CTkEntry(r, textvariable=self.hotkey_var, fg_color=PANEL_2,
                                                           border_color=BORDER))
        self.overlay_var = ctk.BooleanVar(value=self.cfg.get("overlay", False))
        self.sound_var = ctk.BooleanVar(value=self.cfg.get("sound", False))
        ctk.CTkSwitch(w, text="Notifikasi di atas game saat momen ditandai", variable=self.overlay_var,
                      **sw).pack(anchor="w", padx=20, pady=4)
        ctk.CTkSwitch(w, text="Bunyi saat momen ditandai", variable=self.sound_var, **sw).pack(anchor="w", padx=20, pady=4)
        self.champ_var = ctk.BooleanVar(value=self.cfg.get("champ_icons", True))
        ctk.CTkSwitch(w, text="Ikon champion asli (diunduh dari server Riot)", variable=self.champ_var,
                      **sw).pack(anchor="w", padx=20, pady=4)
        r_ = ctk.CTkFrame(w, fg_color="transparent")
        r_.pack(fill="x", padx=20, pady=(8, 0))
        ctk.CTkLabel(r_, text=f"{upd.APP_NAME} versi {upd.APP_VERSION}  ·  dibuat oleh {upd.AUTHOR}",
                     font=self.f_small, text_color=MUTED).pack(side="left")
        ctk.CTkButton(r_, text="Cek update", width=100, height=28, fg_color=PANEL_2, hover_color=BORDER,
                      text_color=TEXT, command=lambda: self.check_update(silent=False)).pack(side="left", padx=10)
        section("Rekam layar")
        ctk.CTkSwitch(w, text="Rekam langsung dari app", variable=self.rec_on, **sw).pack(anchor="w", padx=20, pady=4)
        r = row("Folder rekaman", lambda r: ctk.CTkEntry(r, textvariable=self.rec_dir, fg_color=PANEL_2,
                                                         border_color=BORDER))
        ctk.CTkButton(r, text="Pilih", width=60, fg_color=PANEL_2, hover_color=BORDER, text_color=TEXT,
                      command=lambda: self.rec_dir.set(filedialog.askdirectory(initialdir=self.rec_dir.get())
                                                       or self.rec_dir.get())).pack(side="left", padx=(6, 0))
        row("Monitor", lambda r: ctk.CTkSegmentedButton(r, values=["1", "2", "3"], variable=self.rec_monitor,
                                                        selected_color=CYAN, selected_hover_color="#26dccd"))
        ctk.CTkLabel(w, text="Tips: set LoL ke mode Borderless supaya layar pasti terekam.",
                     font=self.f_small, text_color=MUTED).pack(anchor="w", padx=20)
        section("Rekaman dari software lain")
        ctk.CTkLabel(w, text="Streamlabs, TikTok LIVE Studio, Game Bar: matikan 'Rekam langsung'\n"
                             "dan nyalakan rekaman di software itu. Tidak perlu setting lain.",
                     font=self.f_small, text_color=MUTED, justify="left").pack(anchor="w", padx=20)
        ctk.CTkSwitch(w, text="Sambungkan OBS WebSocket", variable=self.obs_on, **sw).pack(anchor="w", padx=20, pady=(8, 4))
        row("Port OBS", lambda r: ctk.CTkEntry(r, textvariable=self.obs_port, fg_color=PANEL_2, border_color=BORDER))
        row("Password OBS", lambda r: ctk.CTkEntry(r, textvariable=self.obs_pw, show="•", fg_color=PANEL_2,
                                                   border_color=BORDER))

        ctk.CTkLabel(w, text=champions.RIOT_NOTICE, font=ctk.CTkFont(FONT, 10), text_color=MUTED,
                     justify="left", wraplength=490).pack(anchor="w", padx=20, pady=(10, 0), side="bottom")

        def close():
            self._sync_cfg(); self._refresh_hint(); w.destroy()
        ctk.CTkButton(w, text="Simpan", height=38, fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#111",
                      font=self.f_h, command=close).pack(fill="x", padx=20, pady=20, side="bottom")
        w.protocol("WM_DELETE_WINDOW", close)

    # ---- ikon champion
    def champ_label(self, parent, key, name, size=24, **kw):
        """Label berisi ikon champion; gambar asli menggantikan badge setelah selesai diunduh."""
        if not key:
            return None
        img = self.champ_icons.get(key, name, size * 2, on_ready=lambda: self.q.put(("champ_ready", key)))
        lbl = ctk.CTkLabel(parent, text="", image=ctk.CTkImage(img, size=(size, size)), width=size + 4, **kw)
        self._champ_lbls.setdefault(key, []).append((lbl, name, size))
        return lbl

    def _champ_ready(self, key):
        alive = []
        for lbl, name, size in self._champ_lbls.pop(key, []):
            try:
                if lbl.winfo_exists():
                    img = self.champ_icons.get(key, name, size * 2)
                    lbl.configure(image=ctk.CTkImage(img, size=(size, size)))
                    alive.append((lbl, name, size))
            except Exception:
                pass
        if alive:
            self._champ_lbls[key] = alive

    def _marker_row(self, m):
        if self.empty_lbl.winfo_ismapped():
            self.empty_lbl.pack_forget()
        col = KIND_COLORS.get(m.kind, GOLD)
        r = ctk.CTkFrame(self.list, fg_color=PANEL_2, corner_radius=10, height=44)
        r.pack_propagate(False)
        kids = self.list.winfo_children()
        anchor = next((w for w in kids if w is not self.empty_lbl and w is not r and w.winfo_ismapped()), None)
        if anchor:
            r.pack(fill="x", pady=3, padx=4, before=anchor)
        else:
            r.pack(fill="x", pady=3, padx=4)
        ctk.CTkLabel(r, text="", image=kind_icon(m.kind, 24), width=28).pack(side="left", padx=(10, 8))
        ctk.CTkLabel(r, text=KIND_TEXT.get(m.kind, m.kind), font=ctk.CTkFont(FONT, 12, "bold"),
                     text_color=col, width=100, anchor="w").pack(side="left")
        cl = self.champ_label(r, getattr(m, "champ", None), getattr(m, "champ_name", None), 26)
        if cl:
            cl.pack(side="left", padx=(0, 8))
        ctk.CTkLabel(r, text=m.label, font=self.f_body, text_color=TEXT, anchor="w").pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(r, text=m.wall.strftime("%H:%M:%S"), font=self.f_small,
                     text_color=MUTED).pack(side="right", padx=12)
        r.configure(cursor="hand2")
        for w in [r, *r.winfo_children()]:
            w.bind("<Button-1>", lambda e, mm=m: self.goto_marker(mm))

    def _bump_stats(self, kind):
        if kind in ("KILL", "FIRSTBLOOD"):
            self.counts["kills"] += 1
        elif kind in core.MULTIKILL_NAMES.values():
            self.counts["multi"] += 1
        elif kind in ("STEAL", "BARON", "DRAGON", "ACE"):
            self.counts["obj"] += 1
        elif kind == "ASSIST":
            self.counts["assists"] += 1
        elif kind == "MANUAL":
            self.counts["manual"] += 1
        for k, (lbl, txt) in self.stat_lbls.items():
            lbl.configure(text=f" {self.counts[k]}")
        self.count_lbl.configure(text=str(len(self.session.markers) if self.session else 0))

    def _clear_list(self):
        for w in self.list.winfo_children():
            if w is not self.empty_lbl:
                w.destroy()
        self.empty_lbl.pack(pady=30)
        self.counts = dict.fromkeys(self.counts, 0)
        for lbl, txt in self.stat_lbls.values():
            lbl.configure(text=f"{txt} 0")
        self.count_lbl.configure(text="0")

    def toggle_session(self):
        if self.session and self.watcher:
            self.stop_session(); return
        self._sync_cfg()
        self.session = core.Session.new(self.cfg["sessions_dir"])
        self._game_seen = False
        LOG.info("Sesi dimulai: %s (rekam app: %s)", self.session.path, self.cfg["rec_enabled"])
        self.game_lbl.configure(text="Game: menunggu", text_color=MUTED)
        self._clear_list()
        self.obs = None
        obs_msg = ""
        if self.cfg["obs_enabled"]:
            try:
                link = core.ObsLink(self.cfg["obs_host"], int(self.cfg["obs_port"]), self.cfg["obs_password"])
                ver = link.connect()
                self.obs = link
                off = link.record_offset()
                if off is not None:
                    start = dt.datetime.now() - dt.timedelta(seconds=off)
                    self.session.recording_start = start.isoformat(timespec="milliseconds")
                    self.session.save()
                obs_msg = f"OBS {ver} tersambung" + ("." if off is not None else " (belum merekam).")
            except Exception as e:
                obs_msg = "OBS tidak tersambung, pakai jam komputer."
        self.watcher = core.LiveGameWatcher(
            on_marker=lambda m: self.q.put(("marker", m)),
            on_status=lambda s: self.q.put(("status", s)),
            obs=self.obs, opts={k: self.cfg[k] for k in self.opt_vars})
        self.watcher.start()
        self._register_hotkey()
        if self.cfg["rec_enabled"]:
            try:
                mon = rec.lol_window_monitor()
            except Exception:
                mon = None
            if mon is not None and mon != int(self.cfg.get("rec_monitor", 0)):
                LOG.info("Game sudah terbuka di monitor %s, pindah rekam ke monitor itu", mon)
                self.cfg["rec_monitor"] = mon
                self.rec_monitor.set(str(mon + 1))
                save_cfg(self.cfg)
            self._start_recorder()
        self.start_btn.configure(text="■  Stop Sesi", fg_color=RED, hover_color=RED_HOVER, text_color="#fff")
        self._set_pill("Live", RED)
        self.status.set(f"Tekan {self.cfg['hotkey'].upper()} untuk menandai momen. {obs_msg} Menunggu game LoL...")

    def stop_session(self, wait=False):
        if self.watcher:
            self.watcher.stop(); self.watcher = None
        self._unregister_hotkey()
        self.start_btn.configure(text="▶  Mulai Sesi", fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#111")
        self._set_pill("Siap", MUTED)
        if self.session:
            n = len(self.session.markers)
            LOG.info("Sesi selesai: %d momen, game pernah terdeteksi: %s", n, self._game_seen)
            if n:
                self.status.set(f"Sesi selesai: {n} momen tersimpan. Lanjut ke tab Editor.")
            elif not self._game_seen:
                self.status.set("Sesi selesai tanpa momen: game LoL tidak terdeteksi oleh app. Kirim file nexuscut.log ke Claude.")
            else:
                self.status.set("Sesi selesai tanpa momen: belum ada kill/objektif kamu dan F9 belum ditekan.")
            self.game_lbl.configure(text="")
            self.sess_var.set(self.session.path)
        if self.recorder:
            r, self.recorder, self.rec_t0 = self.recorder, None, None
            self.start_btn.configure(state="disabled", text="Menyimpan rekaman...")
            self._set_pill("Menyimpan...", GOLD)

            def finish():
                try:
                    path = r.stop()
                except Exception as e:
                    LOG.exception("Gagal menyimpan rekaman")
                    path = None
                    self.q.put(("status", f"Gagal menyimpan rekaman: {e}"))
                self.q.put(("rec_saved", path))
            if wait:
                finish()
            else:
                threading.Thread(target=finish, daemon=True).start()

    # ------------------------------------------------------------------ perekam bawaan
    def _start_recorder(self):
        self._set_pill("Menyiapkan rekaman...", GOLD)
        r = rec.ScreenRecorder(self.cfg["rec_dir"], self.cfg["rec_game_audio"], self.cfg["rec_mic"],
                               int(self.cfg.get("rec_monitor", 0)),
                               log=lambda s: self.q.put(("status", s)))
        self.recorder = r

        def go():
            try:
                start = r.start()
                self.q.put(("rec_started", start))
            except Exception as e:
                self.q.put(("rec_failed", str(e)))
        threading.Thread(target=go, daemon=True).start()

    def _check_game_monitor(self):
        try:
            mon = rec.lol_window_monitor()
        except Exception:
            mon = None
        cur = int(self.cfg.get("rec_monitor", 0))
        LOG.info("Jendela game di monitor %s, yang direkam monitor %s", mon, cur)
        if mon is not None and mon != cur and self.recorder:
            msg = (f"PERINGATAN: LoL ada di Monitor {mon + 1}, tapi yang direkam Monitor {cur + 1}. "
                   f"Stop Sesi, pilih Monitor {mon + 1} di Pengaturan, lalu Mulai Sesi lagi.")
            self.status.set(msg)
            LOG.warning(msg)
            self.notify(core.Marker(kind="DEATH", label=f"LoL di Monitor {mon + 1}, direkam Monitor {cur + 1}",
                                    wall_time=dt.datetime.now().isoformat()), sound=False, title="CEK MONITOR")

    def _tick_rec(self):
        if self.recorder and self.rec_t0:
            el = int((dt.datetime.now() - self.rec_t0).total_seconds())
            self._set_pill(f"REC  {el // 3600:02d}:{el % 3600 // 60:02d}:{el % 60:02d}", RED)
            if el % 5 == 0:
                try:
                    free = shutil.disk_usage(self.cfg["rec_dir"]).free / 1e9
                    self.disk_lbl.configure(text=f"Disk kosong {free:.0f} GB")
                except Exception:
                    pass
            self.enc_lbl.configure(text=getattr(self.recorder, "encoder_label", ""))
            self.after(1000, self._tick_rec)

    def _register_hotkey(self):
        try:
            import keyboard  # type: ignore
            self.hotkey_handle = keyboard.add_hotkey(self.cfg["hotkey"], lambda: self.q.put(("manual", None)))
            LOG.info("Hotkey %s aktif", self.cfg["hotkey"])
        except Exception as e:
            LOG.error("Hotkey gagal: %r", e)
            self.q.put(("status", f"Hotkey global tidak aktif ({e}). Pakai tombol Tandai Momen."))

    def _unregister_hotkey(self):
        if self.hotkey_handle is not None:
            try:
                import keyboard  # type: ignore
                keyboard.remove_hotkey(self.hotkey_handle)
            except Exception:
                pass
            self.hotkey_handle = None

    def mark_manual(self):
        if not self.session or not self.watcher:
            messagebox.showinfo("Nexus Cut", "Klik 'Mulai Sesi' dulu."); return
        off = self.obs.record_offset() if self.obs else None
        self._add_marker(core.Marker(kind="MANUAL", label="Ditandai manual",
                                     wall_time=dt.datetime.now().isoformat(timespec="milliseconds"),
                                     rec_offset=off))

    def _add_marker(self, m):
        if not self.session:
            return
        if self.obs and not self.session.recording_start:
            off = self.obs.record_offset()
            if off is not None:
                self.session.recording_start = (dt.datetime.now() - dt.timedelta(seconds=off)).isoformat(timespec="milliseconds")
        self.session.add(m)
        LOG.info("Momen: %s %s %s", m.kind, m.label, m.wall_time)
        self._marker_row(m)
        self._bump_stats(m.kind)
        if self.watcher:
            self.notify(m)

    def _drain(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "marker":
                    self._add_marker(val)
                elif kind == "manual":
                    self.mark_manual()
                elif kind == "status":
                    LOG.info("Status: %s", val)
                    self.status.set(val)
                    if val.startswith("Rekaman layar terputus") and self.cfg.get("overlay", False):
                        self.notify(core.Marker(kind="DEATH", label="Menyambung lagi otomatis...",
                                                wall_time=dt.datetime.now().isoformat()), sound=False,
                                    title="REKAMAN TERPUTUS")
                    if val.startswith("Game terdeteksi"):
                        self._game_seen = True
                        self.game_lbl.configure(text="Game: ✓ terhubung", text_color="#4ade80")
                        self.after(3000, self._check_game_monitor)
                    elif val.startswith("Menunggu game"):
                        self.game_lbl.configure(text="Game: menunggu", text_color=MUTED)
                    if self.watcher and not self.rec_t0:
                        self._set_pill("Live · in game" if val.startswith("Game") else "Live", RED)
                elif kind == "rec_started":
                    if self.recorder and self.session:
                        self.session.recording_start = val.isoformat(timespec="milliseconds")
                        self.session.save()
                        self.rec_t0 = val
                        self._tick_rec()
                elif kind == "rec_failed":
                    LOG.error("Rekam gagal: %s", val)
                    self.recorder = None
                    self._set_pill("Live", RED)
                    self.status.set(f"Rekam layar gagal: {val} Penandaan momen tetap jalan.")
                elif kind == "rec_saved":
                    LOG.info("Rekaman disimpan: %s", val)
                    self.start_btn.configure(state="normal", text="▶  Mulai Sesi")
                    self._set_pill("Siap", MUTED)
                    if val and self.session:
                        self.session.recordings = [
                            {"path": p_, "start": dt.datetime.fromtimestamp(t_).isoformat(timespec="milliseconds")}
                            for p_, t_ in val]
                        self.session.video = val[0][0]
                        self.session.recording_start = self.session.recordings[0]["start"]
                        self.session.save()
                        self.sess_var.set(self.session.path)
                        self.video_var.set(val[0][0])
                        self.start_var.set(dt.datetime.fromisoformat(self.session.recording_start)
                                           .isoformat(sep=" ", timespec="milliseconds"))
                        self.start_src.configure(text="perekam app" if len(val) == 1 else f"{len(val)} bagian")
                        self.tabs.set("  Editor  ")
                        parts = f" ({len(val)} bagian)" if len(val) > 1 else ""
                        self.status.set(f"Rekaman tersimpan{parts}: {os.path.dirname(val[0][0])}")
                        self.log.delete("1.0", "end")
                        self.log.insert("end", f"Rekaman siap{parts} · {len(self.session.markers)} momen. "
                                               "Cek klip, atur efek, lalu klik Ekspor.\n")
                        self.load_clips(quiet=True)
                    elif self.session:
                        self.status.set("Rekaman gagal disimpan. Kirim file nexuscut.log ke Claude.")
                elif kind == "champ_ready":
                    self._champ_ready(val)
                elif kind == "cutlog":
                    self.log.insert("end", val + "\n"); self.log.see("end")
                elif kind == "cutprog":
                    self.prog.set(val)
                elif kind == "cutdone":
                    self.cut_btn.configure(state="normal")
                    self._update_export_btn()
                    self.prog.set(1 if val else 0)
                    if val:
                        if messagebox.askyesno("Selesai", f"{len(val)} klip jadi. Buka folder?"):
                            os.startfile(os.path.dirname(val[0]))  # type: ignore[attr-defined]
        except queue.Empty:
            pass
        self.after(100, self._drain)

    # ------------------------------------------------------------------ Cut tab
    def _build_cut(self):
        f = self.cut_tab
        f.columnconfigure(0, weight=3, uniform="c")
        f.columnconfigure(1, weight=5, uniform="c")
        f.columnconfigure(2, weight=3, uniform="c")
        f.rowconfigure(1, weight=1)
        self.plans: list = []
        self.keep_vars: list = []
        self.clip_rows: list = []
        self.sel = None
        self.video_dur = None
        self.vinfo: dict = {}
        self.player = rp.ClipPlayer(core.find_ffmpeg())
        self._shown_frame = None
        self._plans_video = None
        self._refresh_job = None
        self._insp_loading = False

        # ---- file
        files = card(f)
        files.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(2, 6))
        files.columnconfigure(1, weight=1)
        files.columnconfigure(4, weight=1)
        self.video_var = ctk.StringVar()
        self.sess_var = ctk.StringVar()
        self.out_var = ctk.StringVar(value=self.cfg["clips_dir"])
        self.start_var = ctk.StringVar()
        cells = [(0, 0, "Rekaman", self.video_var, self._pick_video),
                 (0, 3, "Sesi", self.sess_var, self._pick_session),
                 (1, 0, "Folder hasil", self.out_var, self._pick_out),
                 (1, 3, "Mulai rekam", self.start_var, None)]
        for r, c, lbl, var, cmd in cells:
            pady = (8, 3) if r == 0 else (3, 8)
            ctk.CTkLabel(files, text=lbl, font=self.f_small, text_color=MUTED, width=80,
                         anchor="w").grid(row=r, column=c, sticky="w", padx=(14, 4), pady=pady)
            ctk.CTkEntry(files, textvariable=var, height=28, fg_color=PANEL_2,
                         border_color=BORDER).grid(row=r, column=c + 1, sticky="ew", pady=pady)
            if cmd:
                ctk.CTkButton(files, text="Pilih", width=56, height=28, fg_color=PANEL_2, hover_color=BORDER,
                              border_width=1, border_color=BORDER, text_color=TEXT,
                              command=cmd).grid(row=r, column=c + 2, padx=(6, 14), pady=pady)
            else:
                self.start_src = ctk.CTkLabel(files, text="otomatis", font=self.f_small, text_color=MUTED, width=56)
                self.start_src.grid(row=r, column=c + 2, padx=(6, 14), pady=pady)

        # ---- daftar klip
        d, body = dock(f, "Klip")
        d.grid(row=1, column=0, sticky="nsew", padx=(0, 4))
        self.clip_count = ctk.CTkLabel(d.bar, text="0", font=self.f_small, text_color="#111",
                                       fg_color=GOLD, corner_radius=8, width=26, height=20)
        self.clip_count.pack(side="left")
        ctk.CTkButton(d.bar, text="↻ Muat momen", width=100, height=22, font=self.f_small, fg_color=PANEL,
                      hover_color=BORDER, text_color=TEXT, command=self.load_clips).pack(side="right", padx=4)
        self.clip_list = ctk.CTkScrollableFrame(body, fg_color="transparent")
        self.clip_list.pack(fill="both", expand=True)
        self.clip_empty = ctk.CTkLabel(self.clip_list, font=self.f_small, text_color=MUTED, justify="center",
                                       text="Pilih rekaman & sesi, lalu klik ↻ Muat momen.\n"
                                            "Kalau pakai perekam app, ini terisi otomatis.")
        self.clip_empty.pack(pady=30)

        # ---- pemutar
        d, body = dock(f, "Preview")
        d.grid(row=1, column=1, sticky="nsew", padx=4)
        self.player_lbl = ctk.CTkLabel(body, text="Klik klip di kiri untuk memutar", fg_color="#000000",
                                       corner_radius=8, text_color=MUTED, font=self.f_body)
        self.player_lbl.pack(fill="both", expand=True)
        bar = ctk.CTkFrame(body, fg_color="transparent")
        bar.pack(fill="x", pady=(6, 0))
        self.play_btn = ctk.CTkButton(bar, text="▶", width=40, height=30, fg_color=CYAN, hover_color="#26dccd",
                                      text_color="#111", font=self.f_h, command=self.toggle_play)
        self.play_btn.pack(side="left")
        self.mute_btn = ctk.CTkButton(bar, text="🔊" if self.player.has_audio else "🔇", width=34, height=30,
                                      fg_color=PANEL_2, hover_color=BORDER, text_color=TEXT, font=self.f_body,
                                      command=self.toggle_mute)
        self.mute_btn.pack(side="left", padx=(6, 0))
        self.pos_lbl = ctk.CTkLabel(bar, text="--:-- / --:--", font=self.f_small, text_color=MUTED, width=90)
        self.pos_lbl.pack(side="left", padx=6)
        self.trim_lbls = {}
        for key, name in (("end", "Akhir"), ("start", "Mulai")):
            box = ctk.CTkFrame(bar, fg_color=PANEL_2, corner_radius=8)
            box.pack(side="right", padx=(6, 0))
            ctk.CTkLabel(box, text=name, font=self.f_small, text_color=MUTED).pack(side="left", padx=(8, 2))
            for txt, delta in (("−1", -1), ("+1", 1)):
                if txt == "+1":
                    v = ctk.CTkLabel(box, text="--:--", font=self.f_small, text_color=TEXT, width=44)
                    v.pack(side="left")
                    self.trim_lbls[key] = v
                ctk.CTkButton(box, text=txt, width=28, height=24, fg_color=PANEL, hover_color=BORDER,
                              text_color=TEXT, font=self.f_small,
                              command=lambda k=key, dl=delta: self.trim(k, dl)).pack(side="left", padx=2, pady=3)

        # ---- panel edit klip
        d, body = dock(f, "Edit Klip")
        d.grid(row=1, column=2, sticky="nsew", padx=(4, 0))
        insp = ctk.CTkScrollableFrame(body, fg_color="transparent")
        insp.pack(fill="both", expand=True)
        self.insp = insp
        sw = dict(font=self.f_small, text_color=TEXT, progress_color=CYAN, switch_width=34, switch_height=16)
        self.ed_title_on = ctk.BooleanVar(value=True)
        self.ed_title = ctk.StringVar()
        self.ed_slow = ctk.BooleanVar()
        self.ed_zoom = ctk.BooleanVar()
        self.ed_vg = ctk.DoubleVar(value=1.0)
        self.ed_vm = ctk.DoubleVar(value=1.0)
        self.ed_cx = ctk.DoubleVar(value=0.5)
        ctk.CTkSwitch(insp, text="Teks judul di momen", variable=self.ed_title_on,
                      command=lambda: self._edit_changed("moment"), **sw).pack(anchor="w", pady=(2, 4))
        te = ctk.CTkEntry(insp, textvariable=self.ed_title, height=28, fg_color=PANEL_2, border_color=BORDER)
        te.pack(fill="x", pady=(0, 8))
        te.bind("<KeyRelease>", lambda e: self._edit_changed("moment"))
        ctk.CTkSwitch(insp, text="Slow motion 0.5x di momen", variable=self.ed_slow,
                      command=lambda: self._edit_changed("moment"), **sw).pack(anchor="w", pady=4)
        ctk.CTkSwitch(insp, text="Zoom di momen", variable=self.ed_zoom,
                      command=lambda: self._edit_changed("moment"), **sw).pack(anchor="w", pady=(4, 10))
        self.vol_rows = {}
        for key, name, var in (("game", "Suara game", self.ed_vg), ("mic", "Mic", self.ed_vm)):
            top = ctk.CTkFrame(insp, fg_color="transparent")
            top.pack(fill="x")
            nl = ctk.CTkLabel(top, text=name, font=self.f_small, text_color=TEXT)
            nl.pack(side="left")
            vl = ctk.CTkLabel(top, text="100%", font=self.f_small, text_color=MUTED)
            vl.pack(side="right")
            sl = ctk.CTkSlider(insp, from_=0, to=2, number_of_steps=40, variable=var, height=16,
                               progress_color=CYAN, button_color=GOLD, button_hover_color=GOLD_HOVER,
                               command=lambda v, l=vl: (l.configure(text=f"{v * 100:.0f}%"),
                                                        self._edit_changed("pos")))
            sl.pack(fill="x", pady=(2, 8))
            self.vol_rows[key] = (nl, vl, sl)
        self.vol_note = ctk.CTkLabel(insp, text="", font=ctk.CTkFont(FONT, 11), text_color=MUTED,
                                     justify="left", wraplength=220)
        self.vol_note.pack(anchor="w")
        top = ctk.CTkFrame(insp, fg_color="transparent")
        top.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(top, text="Posisi crop 9:16", font=self.f_small, text_color=TEXT).pack(side="left")
        self.crop_note = ctk.CTkLabel(top, text="", font=self.f_small, text_color=MUTED)
        self.crop_note.pack(side="right")
        self.crop_sl = ctk.CTkSlider(insp, from_=0, to=1, number_of_steps=40, variable=self.ed_cx, height=16,
                                     progress_color=CYAN, button_color=GOLD, button_hover_color=GOLD_HOVER,
                                     command=lambda v: self._edit_changed("pos"))
        self.crop_sl.pack(fill="x", pady=(2, 0))
        lr = ctk.CTkFrame(insp, fg_color="transparent")
        lr.pack(fill="x")
        for side, t in (("left", "kiri"), ("right", "kanan")):
            ctk.CTkLabel(lr, text=t, font=ctk.CTkFont(FONT, 10), text_color=MUTED, height=14).pack(side=side)
        ctk.CTkButton(insp, text="Terapkan ke semua klip", height=30, fg_color=PANEL_2, hover_color=BORDER,
                      border_width=1, border_color=GOLD, text_color=GOLD, font=self.f_small,
                      command=self.apply_all).pack(fill="x", pady=(12, 2))
        self.fast_note = ctk.CTkLabel(insp, text="", font=ctk.CTkFont(FONT, 11), text_color=GOLD,
                                      justify="left", wraplength=220)
        self.fast_note.pack(anchor="w", pady=(4, 0))

        # ---- timeline
        self.timeline = Timeline(f, on_select=lambda i: self.select_clip(i, play=True),
                                 on_trim=self._tl_trim, on_seek=self._tl_seek, height=116)
        self.timeline.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.timeline.grid_propagate(False)

        # ---- ekspor
        run = card(f)
        run.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        run.columnconfigure(3, weight=1)
        inv = {v: k for k, v in MODES.items()}
        self.mode_seg = ctk.CTkSegmentedButton(
            run, values=list(MODES), font=self.f_small, height=32,
            fg_color=PANEL_2, selected_color=CYAN, selected_hover_color="#26dccd",
            unselected_color=PANEL_2, unselected_hover_color=BORDER, text_color=TEXT,
            command=lambda v: self._mode_changed())
        self.mode_seg.set(inv.get(self.cfg["mode"], "16:9"))
        self.mode_seg.grid(row=0, column=0, padx=(14, 8), pady=(10, 4), sticky="w")
        wmf = ctk.CTkFrame(run, fg_color="transparent")
        wmf.grid(row=0, column=1, padx=8, pady=(10, 4), sticky="w")
        self.wm_on = ctk.BooleanVar(value=self.cfg.get("wm_on", True))
        self.wm_text = ctk.StringVar(value=self.cfg.get("wm_text", upd.AUTHOR))
        ctk.CTkSwitch(wmf, text="Watermark", variable=self.wm_on, command=lambda: self._edit_changed("pos"),
                      **sw).pack(side="left")
        we = ctk.CTkEntry(wmf, textvariable=self.wm_text, width=110, height=28, fg_color=PANEL_2,
                          border_color=BORDER)
        we.pack(side="left", padx=(6, 0))
        we.bind("<KeyRelease>", lambda e: self._edit_changed("pos"))
        mf = ctk.CTkFrame(run, fg_color="transparent")
        mf.grid(row=0, column=2, padx=8, pady=(10, 4), sticky="w")
        self.montage_on = ctk.BooleanVar(value=self.cfg.get("montage", False))
        ctk.CTkSwitch(mf, text="Gabung jadi montage", variable=self.montage_on,
                      command=self._update_export_btn, **sw).pack(side="left")
        self.trans_seg = ctk.CTkSegmentedButton(
            mf, values=["Fade", "Hitam", "Geser", "Tanpa"], font=self.f_small, height=28,
            fg_color=PANEL_2, selected_color=GOLD, selected_hover_color=GOLD_HOVER,
            unselected_color=PANEL_2, unselected_hover_color=BORDER, text_color=TEXT)
        self.trans_seg.set(self.cfg.get("transition", "Fade"))
        self.trans_seg.pack(side="left", padx=(8, 0))
        self.prog = ctk.CTkProgressBar(run, height=8, progress_color=CYAN, fg_color=PANEL_2)
        self.prog.set(0)
        self.prog.grid(row=0, column=3, sticky="ew", padx=10)
        self.cut_btn = ctk.CTkButton(run, text="⬇  Ekspor", height=38, width=170, corner_radius=8,
                                     font=self.f_h, fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#111",
                                     command=self.start_cut)
        self.cut_btn.grid(row=0, column=4, padx=14, pady=(10, 4))
        self.log = ctk.CTkTextbox(run, height=44, fg_color=PANEL_2, text_color=TEXT, corner_radius=8,
                                  font=ctk.CTkFont("Consolas", 11))
        self.log.grid(row=1, column=0, columnspan=5, sticky="ew", padx=14, pady=(2, 10))
        self._load_inspector(None)
        self._mode_changed(replay=False)

    @property
    def mode(self):
        return MODES.get(self.mode_seg.get(), "accurate")

    # ---- panel edit
    def _mode_changed(self, replay=True):
        fmt = self.mode
        self.crop_sl.configure(state="normal" if fmt == "vcrop" else "disabled")
        self.crop_note.configure(text="" if fmt == "vcrop" else "pilih format 9:16 Crop")
        self.fast_note.configure(text="Format Cepat tidak memakai efek (teks, slow-mo, zoom, volume, "
                                      "watermark). Pilih 16:9 atau 9:16 untuk memakai efek." if fmt == "fast" else "")
        self._update_export_btn()
        if replay and self.sel is not None:
            self.play_sel(skip=self.player.elapsed if self.player.playing else 0.0)

    def _update_export_btn(self):
        if str(self.cut_btn.cget("state")) == "disabled":
            return
        self.cut_btn.configure(text="⬇  Ekspor Montage" if self.montage_on.get() else "⬇  Ekspor")

    def _load_inspector(self, p):
        self._insp_loading = True
        ed = p.edit if p is not None else ed_mod.default_edit(core.ClipPlan(0, 1, ["MANUAL"], [""]))
        self.ed_title_on.set(ed["title_on"])
        self.ed_title.set(ed["title"])
        self.ed_slow.set(ed["slowmo"])
        self.ed_zoom.set(ed["zoom"])
        self.ed_vg.set(ed["vol_game"])
        self.ed_vm.set(ed["vol_mic"])
        self.ed_cx.set(ed["crop_x"])
        for key, var in (("game", self.ed_vg), ("mic", self.ed_vm)):
            self.vol_rows[key][1].configure(text=f"{var.get() * 100:.0f}%")
        tracks = self.vinfo.get(p.video, {}).get("audio", 0) if p is not None else 0
        nl, vl, sl = self.vol_rows["game"]
        nl.configure(text="Suara game" if tracks >= 3 else "Volume suara")
        self.vol_rows["mic"][2].configure(state="normal" if tracks >= 3 else "disabled")
        self.vol_note.configure(text="" if tracks >= 3 or p is None else
                                ("Rekaman ini cuma 1 jalur suara (game & mic sudah tercampur). "
                                 "Rekaman baru dari Nexus Cut bisa diatur terpisah." if tracks else
                                 "Rekaman ini tidak punya suara."))
        self._insp_loading = False

    def _edit_changed(self, kind):
        if self._insp_loading or self.sel is None or not self.plans:
            return
        p = self.plans[self.sel]
        p.edit.update(title_on=self.ed_title_on.get(), title=self.ed_title.get(), slowmo=self.ed_slow.get(),
                      zoom=self.ed_zoom.get(), vol_game=round(self.ed_vg.get(), 2),
                      vol_mic=round(self.ed_vm.get(), 2), crop_x=round(self.ed_cx.get(), 3))
        self._row_text(self.sel)
        if self._refresh_job:
            self.after_cancel(self._refresh_job)
        self._refresh_job = self.after(500, lambda: self._refresh_preview(kind))

    def _refresh_preview(self, kind):
        self._refresh_job = None
        if self.sel is None:
            return
        p = self.plans[self.sel]
        if kind == "moment":    # lompat ke sebelum momen supaya efeknya langsung kelihatan
            ed = self._preview_edit(p)
            skip = max(0.0, ed_mod.src_to_out(p, ed, ed_mod.moment_time(p)) - 2.5)
        else:
            skip = self.player.elapsed if self.player.playing else 0.0
        self.play_sel(skip=skip)

    def apply_all(self):
        if self.sel is None:
            return
        src = self.plans[self.sel].edit
        for i, p in enumerate(self.plans):
            p.edit.update({k: src[k] for k in ("title_on", "slowmo", "zoom", "vol_game", "vol_mic", "crop_x")})
            self._row_text(i)
        self.status.set(f"Pengaturan efek diterapkan ke {len(self.plans)} klip (teks judul tetap per klip).")

    # ---- memuat daftar klip
    def _inputs(self, quiet=False):
        video, sess_path = self.video_var.get().strip(), self.sess_var.get().strip()
        err = None
        if not os.path.isfile(video) or not os.path.isfile(sess_path):
            err = "Pilih file rekaman dan file sesi dulu."
        rec_start = None
        txt = self.start_var.get().strip()
        if not err and txt:
            try:
                rec_start = dt.datetime.fromisoformat(txt)
            except ValueError:
                err = "Format jam mulai: 2026-12-04 19:30:00"
        session = None
        if not err:
            session = core.Session.load(sess_path)
            if not rec_start and not session.recording_start and not any(m.rec_offset is not None for m in session.markers):
                err = "Jam mulai rekaman tidak diketahui. Isi 'Mulai rekam'."
        if err:
            LOG.info("Muat klip gagal: %s (video=%r, sesi=%r)", err, video, sess_path)
            self._clip_msg(err)
            if not quiet:
                messagebox.showerror("Nexus Cut", err)
            return None
        return video, session, rec_start

    def _clip_msg(self, text):
        self.player.stop()
        for w in self.clip_rows:
            w.destroy()
        self.clip_rows, self.keep_vars, self.plans, self.sel = [], [], [], None
        self.clip_count.configure(text="0")
        self.clip_empty.configure(text=text, text_color=GOLD)
        self.clip_empty.pack(pady=30)
        self.timeline.clear()
        self._load_inspector(None)

    def _sources(self, video, session, rec_start):
        """Daftar (file, jam_mulai) yang dipakai. Sesi perekam-app bisa punya beberapa bagian."""
        recs = [(r_["path"], dt.datetime.fromisoformat(r_["start"])) for r_ in session.recordings
                if os.path.isfile(r_.get("path", ""))]
        if recs and (not video or video in [p_ for p_, _ in recs]):
            return recs
        return [(video, rec_start or (dt.datetime.fromisoformat(session.recording_start)
                                      if session.recording_start else None))]

    def load_clips(self, select_time=None, quiet=False):
        inp = self._inputs(quiet)
        ff = core.find_ffmpeg()
        if not inp or not ff:
            if not ff and not quiet:
                messagebox.showerror("Nexus Cut", "ffmpeg belum terpasang.\nwinget install Gyan.FFmpeg")
            return
        video, session, rec_start = inp
        self.player.ffmpeg = ff
        self._clip_msg("Memuat momen...")

        def work():
            try:
                plans, info = [], []
                for path, start in self._sources(video, session, rec_start):
                    vi = ed_mod.probe_info(ff, path)
                    self.vinfo[path] = vi
                    dur = vi["duration"]
                    ps = core.plan_clips(session, start, dur)
                    for p_ in ps:
                        p_.video, p_.dur, p_.seg_start = path, dur, start
                    plans += ps
                    info.append(f"{os.path.basename(path)} mulai {str(start)[11:19]} durasi {int(dur or 0)} dtk")
                    LOG.info("Muat klip: %s mulai=%s info=%s -> %d klip", path, start, vi, len(ps))
                if not plans and session.markers:
                    first = session.markers[0].wall_time
                    msg = (f"{len(session.markers)} momen ada (pertama jam {first[11:19]}),\n"
                           f"tapi tidak ada yang jatuh di dalam rekaman:\n" + "\n".join(info))
                    self.after(0, lambda: self._clip_msg(msg)); return
                self.after(0, lambda: self._show_clips(video, plans, None, select_time))
            except Exception as e:
                LOG.exception("Muat klip error")
                self.after(0, lambda: self._clip_msg(f"Error saat memuat: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def _show_clips(self, video, plans, dur, select_time=None):
        self.player.stop()
        self.plans, self._plans_video = plans, video
        for p_ in plans:
            if not hasattr(p_, "video"):
                p_.video, p_.dur, p_.seg_start = video, dur, None
            if not hasattr(p_, "edit"):
                p_.edit = ed_mod.default_edit(p_)
            if p_.video not in self.vinfo and self.player.ffmpeg:
                self.vinfo[p_.video] = ed_mod.probe_info(self.player.ffmpeg, p_.video)
        for w in self.clip_rows:
            w.destroy()
        self.clip_rows, self.keep_vars, self.sel = [], [], None
        self.clip_count.configure(text=str(len(plans)))
        if not plans:
            self.clip_empty.configure(text="Tidak ada momen di dalam rekaman ini.\nCek jam mulai rekaman.")
            self.clip_empty.pack(pady=30)
            self.timeline.clear()
            return
        self.clip_empty.pack_forget()
        for i, p in enumerate(plans):
            self.clip_rows.append(self._clip_row(i, p))
        idx = 0
        if select_time is not None:
            idx = next((i for i, p in enumerate(plans) if p.start <= select_time <= p.end),
                       min(range(len(plans)), key=lambda i: abs(plans[i].start - select_time)))
        self.select_clip(idx, play=True)

    def _clip_row(self, i, p):
        best = p.name.upper()
        col = KIND_COLORS.get(best, GOLD)
        r = ctk.CTkFrame(self.clip_list, fg_color=PANEL_2, corner_radius=8, height=48, border_width=1,
                         border_color=PANEL_2)
        r.pack(fill="x", pady=3, padx=2)
        r.pack_propagate(False)
        v = ctk.BooleanVar(value=True)
        self.keep_vars.append(v)
        ctk.CTkCheckBox(r, text="", variable=v, width=24, checkbox_width=18, checkbox_height=18,
                        fg_color=CYAN, hover_color=CYAN, border_color=BORDER,
                        command=lambda: (self._update_count(), self._refresh_timeline(focus=False))
                        ).pack(side="left", padx=(10, 4))
        ic = ctk.CTkLabel(r, text="", image=kind_icon(best, 26), width=30)
        ic.pack(side="left", padx=(2, 8))
        ic.bind("<Button-1>", lambda e, k=i: self.select_clip(k, play=True))
        txt = ctk.CTkFrame(r, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        t1 = ctk.CTkLabel(txt, text=KIND_TEXT.get(best, best), font=ctk.CTkFont(FONT, 12, "bold"),
                          text_color=col, anchor="w", height=16)
        t1.pack(anchor="w")
        t2 = ctk.CTkLabel(txt, text="", font=ctk.CTkFont(FONT, 11), text_color=MUTED, anchor="w", height=14)
        t2.pack(anchor="w")
        r.info = t2
        t2.configure(text=self._clip_text(p))
        seen = []
        for c in getattr(p, "champs", []):
            if c and c[0] not in [x[0] for x in seen]:
                seen.append(c)
        for key, name in seen[:3][::-1]:
            cl = self.champ_label(r, key, name, 24)
            cl.pack(side="right", padx=(0, 6), before=txt)
            cl.bind("<Button-1>", lambda e, k=i: self.select_clip(k, play=True))
        for w in (r, txt, t1, t2):
            w.bind("<Button-1>", lambda e, k=i: self.select_clip(k, play=True))
        return r

    @staticmethod
    def _clip_text(p):
        ed = getattr(p, "edit", {})
        fx = "".join(s for k, s in (("slowmo", " · slow"), ("zoom", " · zoom")) if ed.get(k))
        extra = f" +{len(p.labels) - 1}" if len(p.labels) > 1 else ""
        return f"{fmt_t(p.start)} · {p.end - p.start:.0f} dtk · {p.labels[0]}{extra}{fx}"

    def _row_text(self, i):
        self.clip_rows[i].info.configure(text=self._clip_text(self.plans[i]))

    def _update_count(self):
        n = sum(v.get() for v in self.keep_vars)
        self.clip_count.configure(text=f"{n}/{len(self.plans)}" if n != len(self.plans) else str(n))

    def _refresh_timeline(self, focus=True):
        if self.sel is None or not self.plans:
            self.timeline.clear(); return
        vid = self.plans[self.sel].video
        clips, markers = [], []
        for i, (p, v) in enumerate(zip(self.plans, self.keep_vars)):
            if p.video != vid:
                continue
            clips.append((i, p.start, p.end, v.get(), p.name.upper()))
            markers += list(zip(p.times, p.kinds))
        dur = self.vinfo.get(vid, {}).get("duration") or getattr(self.plans[self.sel], "dur", None)
        self.timeline.set_data(dur, clips, markers, self.sel, focus=focus)

    def select_clip(self, i, play=False):
        if not self.plans:
            return
        if self.sel is not None and self.sel < len(self.clip_rows):
            self.clip_rows[self.sel].configure(border_color=PANEL_2)
        self.sel = i
        self.clip_rows[i].configure(border_color=GOLD)
        p = self.plans[i]
        self.trim_lbls["start"].configure(text=fmt_t(p.start))
        self.trim_lbls["end"].configure(text=fmt_t(p.end))
        self._load_inspector(p)
        self._refresh_timeline()
        if play:
            self.play_sel()

    def _preview_edit(self, p):
        return {} if self.mode == "fast" else p.edit

    def play_sel(self, skip=0.0):
        if self.sel is None or not self.player.ffmpeg:
            return
        p = self.plans[self.sel]
        fmt = self.mode
        ed = self._preview_edit(p)
        info = self.vinfo.get(p.video, {"audio": 1})
        try:
            ov = {} if fmt == "fast" else ed_mod.overlays_for(
                p, ed, fmt, True, KIND_COLORS.get(p.name.upper(), GOLD), self._wm_text(),
                os.path.join(RES_DIR, "icon.png"))
            vcmd, acmd, size, dur = ed_mod.preview_cmds(self.player.ffmpeg, p, ed or ed_mod.default_edit(p) | {
                "title_on": False, "slowmo": False, "zoom": False}, fmt, info, ov, skip=skip)
        except Exception:
            LOG.exception("Preview gagal dibuat")
            return
        self.player.play(vcmd, acmd, size, dur, skip=skip)

    def _wm_text(self):
        return self.wm_text.get().strip() if self.wm_on.get() else ""

    def toggle_play(self):
        if self.player.playing:
            self.player.stop()
        else:
            p = self.plans[self.sel] if self.sel is not None and self.plans else None
            el = self.player.elapsed
            self.play_sel(skip=el if p and el < self.player.total - 0.3 else 0.0)

    def toggle_mute(self):
        if not self.player.has_audio:
            self.status.set("Suara preview butuh PyAudioWPatch (sudah termasuk di versi .exe).")
            return
        self.player.muted = not self.player.muted
        self.mute_btn.configure(text="🔇" if self.player.muted else "🔊",
                                text_color=RED if self.player.muted else TEXT)
        if self.player.playing:
            self.play_sel(skip=self.player.elapsed)

    def trim(self, key, delta):
        if self.sel is None:
            return
        p = self.plans[self.sel]
        if key == "start":
            p.start = max(0.0, min(p.start + delta, p.end - 2))
        else:
            p.end = max(p.start + 2, p.end + delta)
            if p.dur:
                p.end = min(p.end, p.dur)
        self._after_trim(key)

    def _after_trim(self, key):
        p = self.plans[self.sel]
        self.trim_lbls["start"].configure(text=fmt_t(p.start))
        self.trim_lbls["end"].configure(text=fmt_t(p.end))
        self._row_text(self.sel)
        self.timeline.update_clip(self.sel, p.start, p.end)
        ed = self._preview_edit(p)
        total = ed_mod.out_duration(p, ed or {})
        self.play_sel(skip=0.0 if key == "start" else max(0.0, total - 4))

    def _tl_trim(self, i, s, e, final):
        p = self.plans[i]
        p.start, p.end = round(s, 2), round(e, 2)
        self.trim_lbls["start"].configure(text=fmt_t(p.start))
        self.trim_lbls["end"].configure(text=fmt_t(p.end))
        self._row_text(i)
        if final:
            self._after_trim(self.timeline.last_drag or "start")

    def _tl_seek(self, i, t):
        p = self.plans[i]
        ed = self._preview_edit(p)
        self.play_sel(skip=ed_mod.src_to_out(p, ed or {}, max(0.0, t - p.start)))

    def _tick_player(self):
        fr = self.player.frame
        if fr is not None and fr is not self._shown_frame:
            self._shown_frame = fr
            w = max(self.player_lbl.winfo_width() - 4, 50)
            h = max(self.player_lbl.winfo_height() - 4, 50)
            s = min(w / fr.width, h / fr.height)
            self._player_img = ctk.CTkImage(fr, size=(int(fr.width * s), int(fr.height * s)))
            self.player_lbl.configure(image=self._player_img, text="")
        self.play_btn.configure(text="■" if self.player.playing else "▶")
        if self.sel is not None and self.plans:
            p = self.plans[self.sel]
            el = self.player.elapsed
            self.pos_lbl.configure(text=f"{fmt_t(el)} / {fmt_t(self.player.total)}" if self.player.frame
                                   else "--:-- / --:--")
            if self.player.frame is not None:
                self.timeline.set_playhead(p.start + ed_mod.out_to_src(p, self._preview_edit(p) or {}, el))

    # ---- pilih file
    def _pick_video(self):
        p = filedialog.askopenfilename(title="Pilih rekaman",
                                       filetypes=[("Video", "*.mkv *.mp4 *.mov *.flv *.ts"), ("Semua", "*.*")])
        if p:
            self.video_var.set(p)
            self.start_var.set("")
            self.start_src.configure(text="mencari...")

            def guess():
                g, src = core.guess_recording_start(p)
                self.after(0, lambda: (self.start_var.set(g.strftime("%Y-%m-%d %H:%M:%S") if g else ""),
                                       self.start_src.configure(text=src or "isi manual"),
                                       self.load_clips(quiet=True)))
            threading.Thread(target=guess, daemon=True).start()

    def _pick_session(self):
        p = filedialog.askopenfilename(initialdir=self.cfg["sessions_dir"], title="Pilih file sesi",
                                       filetypes=[("Sesi", "*.json")])
        if p:
            self.sess_var.set(p)
            self._use_session(p)

    def _use_session(self, p):
        try:
            s = core.Session.load(p)
        except Exception as e:
            self._clip_msg(f"File sesi tidak bisa dibaca: {e}"); return
        if not s.markers:
            self._clip_msg("Sesi ini tidak punya momen sama sekali.\nTandai momen (kill/F9) saat main."); return
        video = s.video if s.video and os.path.isfile(s.video) else None
        if not video:
            video = core.find_session_recording(p, self.cfg["rec_dir"])
            LOG.info("Sesi %s: video tercatat=%r, ditemukan=%r", p, s.video, video)
        if video:
            self.video_var.set(video)
            if s.recording_start:
                self.start_var.set(dt.datetime.fromisoformat(s.recording_start).isoformat(sep=" ", timespec="milliseconds"))
                self.start_src.configure(text="perekam app")
                self.load_clips(quiet=True)
            else:
                self.start_src.configure(text="mencari...")

                def guess():
                    g, src = core.guess_recording_start(video)
                    self.after(0, lambda: (self.start_var.set(g.isoformat(sep=" ") if g else ""),
                                           self.start_src.configure(text=src or "isi manual"),
                                           self.load_clips(quiet=True)))
                threading.Thread(target=guess, daemon=True).start()
        elif not self.video_var.get().strip():
            self._clip_msg(f"Sesi berisi {len(s.markers)} momen, tapi rekamannya tidak ketemu di\n"
                           f"{self.cfg['rec_dir']}\nKlik Pilih di kolom Rekaman untuk memilih video secara manual.")
        else:
            self.load_clips(quiet=True)

    def _pick_out(self):
        p = filedialog.askdirectory(initialdir=self.out_var.get())
        if p:
            self.out_var.set(p)

    # ---- ekspor
    def start_cut(self):
        if not self.plans:
            inp = self._inputs()
            if not inp:
                return
            messagebox.showinfo("Nexus Cut", "Daftar klip dimuat dulu. Cek klipnya, lalu klik Ekspor lagi.")
            self.load_clips(); return
        chosen = [p for p, v in zip(self.plans, self.keep_vars) if v.get()]
        if not chosen:
            messagebox.showinfo("Nexus Cut", "Belum ada klip yang dicentang."); return
        ff = core.find_ffmpeg()
        if not ff:
            messagebox.showerror("Nexus Cut", "ffmpeg belum terpasang.\nwinget install Gyan.FFmpeg"); return
        self.player.stop()
        self._sync_cfg()
        self.cut_btn.configure(state="disabled", text="Mengekspor...")
        self.prog.set(0)
        self.log.delete("1.0", "end")
        fmt, out_dir = self.mode, self.out_var.get()
        montage = self.montage_on.get()
        trans = self.trans_seg.get().lower()
        wm = self._wm_text()
        logo = os.path.join(RES_DIR, "icon.png")
        vinfo = dict(self.vinfo)

        def work():
            q = self.q
            try:
                job = ed_mod.ExportJob(ff, chosen, fmt, out_dir, vinfo, wm, logo, montage, trans,
                                       colors=KIND_COLORS, log=lambda s: q.put(("cutlog", s)),
                                       progress=lambda v: q.put(("cutprog", v)))
                outs = job.run()
                q.put(("cutlog", f"✓ Selesai: {len(outs)} file di {out_dir}"))
                q.put(("cutdone", outs))
            except Exception as e:
                LOG.exception("Ekspor error")
                q.put(("cutlog", f"Error: {e}")); q.put(("cutdone", []))
        threading.Thread(target=work, daemon=True).start()

    # ---- klik momen di Studio
    def goto_marker(self, m):
        if self.recorder or (self.watcher and not (self.session and self.session.video)):
            self.status.set("Preview klip bisa dibuka setelah Stop Sesi.")
            return
        self.tabs.set("  Editor  ")
        for i, p in enumerate(self.plans):
            ss = getattr(p, "seg_start", None)
            if ss and ss + dt.timedelta(seconds=p.start) <= m.wall <= ss + dt.timedelta(seconds=p.end):
                self.select_clip(i, play=True); return
        if not self.plans and self.session:
            self._use_session(self.session.path)

    # ---- notifikasi di atas game
    def notify(self, m, sound=True, title=None):
        if sound and self.cfg.get("sound", False):
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                self.bell()
        if not self.cfg.get("overlay", False):
            return
        col = KIND_COLORS.get(m.kind, GOLD)
        fg = None
        if os.name == "nt":
            try:
                import ctypes
                fg = ctypes.windll.user32.GetForegroundWindow()
            except Exception:
                pass
        try:
            if getattr(self, "_toast", None) and self._toast.winfo_exists():
                self._toast.destroy()
            import tkinter as tk
            t = tk.Toplevel(self)
            self._toast = t
            t.overrideredirect(True)
            t.attributes("-topmost", True)
            try:
                t.attributes("-alpha", 0.0)
            except Exception:
                pass
            t.configure(bg=col)
            inner = tk.Frame(t, bg="#0b0f17")
            inner.pack(padx=(5, 0), pady=0, fill="both")
            try:
                from PIL import Image, ImageTk
                ic = icons.icon(m.kind, col, 28)
                ch = self.champ_icons.get(getattr(m, "champ", None), getattr(m, "champ_name", None), 28)
                if ch is not None:
                    combo = Image.new("RGBA", (62, 28), (0, 0, 0, 0))
                    combo.alpha_composite(ic, (0, 0))
                    combo.alpha_composite(ch, (34, 0))
                    ic = combo
                self._toast_icon = ImageTk.PhotoImage(ic, master=t)
            except Exception:
                self._toast_icon = None
            tk.Label(inner, text=f"  {title or KIND_TEXT.get(m.kind, m.kind)}", bg="#0b0f17", fg=col,
                     image=self._toast_icon or "", compound="left",
                     font=(FONT, 15, "bold")).pack(anchor="w", padx=14, pady=(10, 0))
            sub = m.label if title else ("Momen disimpan" if m.kind == "MANUAL" else f"{m.label} · ditandai")
            tk.Label(inner, text=sub, bg="#0b0f17", fg=TEXT,
                     font=(FONT, 11)).pack(anchor="w", padx=14, pady=(0, 10))
            t.update_idletasks()
            w = max(260, t.winfo_reqwidth())
            t.geometry(f"{w}x{t.winfo_reqheight()}+{t.winfo_screenwidth() - w - 28}+28")
            if os.name == "nt":   # jangan curi fokus dari game & tembus klik
                import ctypes
                hwnd = ctypes.windll.user32.GetParent(t.winfo_id())
                ex = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
                ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex | 0x08000000 | 0x20 | 0x80 | 0x80000)
                if fg and ctypes.windll.user32.GetForegroundWindow() != fg:
                    ctypes.windll.user32.SetForegroundWindow(fg)     # kembalikan fokus ke game

            def fade(a, step):
                if not t.winfo_exists():
                    return
                try:
                    t.attributes("-alpha", a)
                except Exception:
                    pass
                if step > 0 and a < 0.93:
                    t.after(20, lambda: fade(min(0.93, a + 0.15), step))
                elif step < 0:
                    if a <= 0.05:
                        t.destroy()
                    else:
                        t.after(30, lambda: fade(a - 0.1, step))
            fade(0.0, 1)
            t.after(2200, lambda: fade(0.93, -1))
        except Exception:
            pass

    # ------------------------------------------------------------------ misc
    def _sync_cfg(self):
        self.cfg["hotkey"] = self.hotkey_var.get().strip() or "f9"
        for k, v in self.opt_vars.items():
            self.cfg[k] = v.get()
        self.cfg["obs_enabled"] = self.obs_on.get()
        try:
            self.cfg["obs_port"] = int(self.obs_port.get())
        except ValueError:
            pass
        self.cfg["obs_password"] = self.obs_pw.get()
        self.cfg["rec_enabled"] = self.rec_on.get()
        self.cfg["rec_game_audio"] = self.rec_game.get()
        self.cfg["rec_mic"] = self.rec_mic.get()
        self.cfg["rec_dir"] = self.rec_dir.get().strip() or DEFAULT_CFG["rec_dir"]
        try:
            self.cfg["rec_monitor"] = max(0, int(self.rec_monitor.get()) - 1)
        except ValueError:
            pass
        self.cfg["preview"] = self.preview_on.get()
        if hasattr(self, "overlay_var"):
            self.cfg["overlay"] = self.overlay_var.get()
            self.cfg["sound"] = self.sound_var.get()
            self.cfg["champ_icons"] = self.champ_var.get()
            self.champ_icons.enabled = self.cfg["champ_icons"]
        if hasattr(self, "mode_seg"):
            self.cfg["mode"] = self.mode
            self.cfg["clips_dir"] = self.out_var.get()
            self.cfg["wm_on"] = self.wm_on.get()
            self.cfg["wm_text"] = self.wm_text.get()
            self.cfg["montage"] = self.montage_on.get()
            self.cfg["transition"] = self.trans_seg.get()
        save_cfg(self.cfg)

    def on_close(self):
        self._preview_stop.set()
        self.player.stop()
        self._sync_cfg()
        if self.watcher or self.recorder:
            self.stop_session(wait=True)
        self.destroy()


def setup_logging():
    import logging
    path = os.path.join(APP_DIR, "nexuscut.log")
    try:
        if os.path.isfile(path) and os.path.getsize(path) > 2_000_000:
            os.replace(path, path + ".old")
    except OSError:
        pass
    logging.basicConfig(filename=path, level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(message)s")
    if sys.stdout is None or sys.stderr is None:      # pythonw: tangkap error ke log
        f = open(path, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f

    def hook(*exc):
        logging.getLogger("nexuscut").error("Error tak terduga", exc_info=exc)
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    logging.getLogger("nexuscut").info("=== Nexus Cut %s by PapahUke dibuka (Python %s, %s) ===", upd.APP_VERSION, sys.version.split()[0], sys.platform)


if __name__ == "__main__":
    setup_logging()
    App().mainloop()
