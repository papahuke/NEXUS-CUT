"""
Nexus Cut - app clipper untuk streamer League of Legends (Windows).

Tab "Live"       : jalankan selama stream. Tekan hotkey (default F9) untuk menandai
                   momen, dan kill/multikill/steal kamu ditandai otomatis dari game.
Tab "Potong Klip": setelah stream, pilih file rekaman + sesi, lalu potong jadi klip.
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

APP_DIR = upd.app_dir()
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)     # file bawaan (ikon) di dalam .exe
CONFIG = os.path.join(APP_DIR, "config.json")
DEFAULT_CFG = {
    "hotkey": "f9",
    "sessions_dir": os.path.join(APP_DIR, "sesi"),
    "clips_dir": os.path.join(os.path.expanduser("~"), "Videos", "Nexus Cut", "Klip"),
    "obs_enabled": False, "obs_host": "localhost", "obs_port": 4455, "obs_password": "",
    "kills": True, "deaths": False, "assists": False, "objectives": True, "aces": True,
    "mode": "fast",
    "update_repo": "",
    "overlay": False, "sound": False, "cfg_ver": 2,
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
    "DEATH": "#94a3b8", "MANUAL": GOLD,
}
KIND_TEXT = {"MANUAL": "MANUAL", "FIRSTBLOOD": "FIRST BLOOD"}
MODES = {"Cepat": "fast", "Akurat 16:9": "accurate", "Vertikal 9:16": "vertical"}

FONT = "Segoe UI"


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


class App(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.title(f"{upd.APP_NAME} {upd.APP_VERSION}  ·  by {upd.AUTHOR}")
        self.geometry("1280x820")
        self.minsize(1080, 700)
        self._set_icon()
        self.after(300, self._set_icon)   # CustomTkinter menimpa ikon setelah ~200 ms
        self.cfg = load_cfg()
        self.q = queue.Queue()
        self.session = None
        self.watcher = None
        self.obs = None
        self.hotkey_handle = None
        self.recorder = None
        self.rec_t0 = None
        self._game_seen = False
        self.counts = {"kills": 0, "multi": 0, "obj": 0, "manual": 0}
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
            text_color=TEXT, corner_radius=10, anchor="w")
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(0, 4))
        self.tabs._segmented_button.configure(font=self.f_h, height=32)
        self.live_tab = self.tabs.add("  Studio  ")
        self.cut_tab = self.tabs.add("  Potong Klip  ")
        self._build_live()
        self._build_cut()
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
        for key, txt, col in [("manual", "Manual", GOLD), ("obj", "Obj", "#c084fc"),
                              ("multi", "Multi", "#ffb347"), ("kills", "Kill", "#4ade80")]:
            lbl = ctk.CTkLabel(d.bar, text=f"{txt} 0", font=self.f_small, text_color=col)
            lbl.pack(side="right", padx=6)
            self.stat_lbls[key] = (lbl, txt)
        self.list = ctk.CTkScrollableFrame(body, fg_color="transparent")
        self.list.pack(fill="both", expand=True)
        self.empty_lbl = ctk.CTkLabel(self.list, text="Belum ada momen.\nKill & multikill muncul di sini otomatis.",
                                      font=self.f_small, text_color=MUTED)
        self.empty_lbl.pack(pady=30)

        # Tandai otomatis
        d, body = dock(docks, "Tandai Otomatis")
        d.grid(row=0, column=1, sticky="nsew", padx=4)
        self.opt_vars = {}
        for key, text in [("kills", "Kill & multikill"), ("objectives", "Dragon, Baron, steal"),
                          ("aces", "Ace tim"), ("assists", "Assist"), ("deaths", "Mati (momen lucu)")]:
            v = ctk.BooleanVar(value=self.cfg[key]); self.opt_vars[key] = v
            ctk.CTkSwitch(body, text=text, variable=v, font=self.f_small, text_color=TEXT,
                          progress_color=CYAN, switch_width=34, switch_height=16).pack(anchor="w", pady=5)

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
        self.hk_lbl = ctk.CTkLabel(body, text="", font=self.f_small, text_color=MUTED, justify="left")
        self.hk_lbl.pack(anchor="w", pady=(4, 0))
        self._refresh_hint()

    def _refresh_hint(self):
        self.hk_lbl.configure(text=f"Hotkey tandai: {self.hotkey_var.get().upper() or 'F9'}")

    def _mute_icon(self, var, btn):
        btn.configure(text="🔊" if var.get() else "🔇", text_color=TEXT if var.get() else RED)

    # ------------------------------------------------------------------ preview & meter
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
            self.preview.configure(image=ctk.CTkImage(img, size=size), text="")
        elif not self.preview_on.get():
            self.preview.configure(image=None, text="Preview mati (hemat CPU)")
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
        w.geometry("540x640")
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

        def close():
            self._sync_cfg(); self._refresh_hint(); w.destroy()
        ctk.CTkButton(w, text="Simpan", height=38, fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#111",
                      font=self.f_h, command=close).pack(fill="x", padx=20, pady=20, side="bottom")
        w.protocol("WM_DELETE_WINDOW", close)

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
        ctk.CTkFrame(r, width=4, height=24, fg_color=col, corner_radius=2).pack(side="left", padx=(10, 12))
        ctk.CTkLabel(r, text=KIND_TEXT.get(m.kind, m.kind), font=ctk.CTkFont(FONT, 12, "bold"),
                     text_color=col, width=100, anchor="w").pack(side="left")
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
        elif kind == "MANUAL":
            self.counts["manual"] += 1
        for k, (lbl, txt) in self.stat_lbls.items():
            lbl.configure(text=f"{txt} {self.counts[k]}")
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
                self.status.set(f"Sesi selesai: {n} momen tersimpan. Lanjut ke tab Potong Klip.")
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
                        self.tabs.set("  Potong Klip  ")
                        parts = f" ({len(val)} bagian)" if len(val) > 1 else ""
                        self.status.set(f"Rekaman tersimpan{parts}: {os.path.dirname(val[0][0])}")
                        self.log.delete("1.0", "end")
                        self.log.insert("end", f"Rekaman siap{parts} · {len(self.session.markers)} momen. "
                                               "Cek klip, lalu klik Potong Klip.\n")
                        self.load_clips(quiet=True)
                    elif self.session:
                        self.status.set("Rekaman gagal disimpan. Kirim file nexuscut.log ke Claude.")
                elif kind == "cutlog":
                    self.log.insert("end", val + "\n"); self.log.see("end")
                elif kind == "cutprog":
                    self.prog.set(val)
                elif kind == "cutdone":
                    self.cut_btn.configure(state="normal", text="✂  Potong Klip")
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
        f.columnconfigure(0, weight=2, uniform="c")
        f.columnconfigure(1, weight=3, uniform="c")
        f.rowconfigure(1, weight=1)
        self.plans: list = []
        self.keep_vars: list = []
        self.clip_rows: list = []
        self.sel = None
        self.video_dur = None
        self.player = rp.ClipPlayer(core.find_ffmpeg())
        self._shown_frame = None
        self._plans_video = None

        # ---- file
        files = card(f)
        files.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(2, 8))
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
            pady = (10, 4) if r == 0 else (4, 10)
            ctk.CTkLabel(files, text=lbl, font=self.f_small, text_color=MUTED, width=80,
                         anchor="w").grid(row=r, column=c, sticky="w", padx=(14, 4), pady=pady)
            ctk.CTkEntry(files, textvariable=var, height=30, fg_color=PANEL_2,
                         border_color=BORDER).grid(row=r, column=c + 1, sticky="ew", pady=pady)
            if cmd:
                ctk.CTkButton(files, text="Pilih", width=56, height=30, fg_color=PANEL_2, hover_color=BORDER,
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
        d, body = dock(f, "Preview Klip")
        d.grid(row=1, column=1, sticky="nsew", padx=(4, 0))
        self.player_lbl = ctk.CTkLabel(body, text="Klik klip di kiri untuk memutar", fg_color="#000000",
                                       corner_radius=8, text_color=MUTED, font=self.f_body)
        self.player_lbl.pack(fill="both", expand=True)
        bar = ctk.CTkFrame(body, fg_color="transparent")
        bar.pack(fill="x", pady=(8, 0))
        self.play_btn = ctk.CTkButton(bar, text="▶", width=40, height=32, fg_color=CYAN, hover_color="#26dccd",
                                      text_color="#111", font=self.f_h, command=self.toggle_play)
        self.play_btn.pack(side="left")
        self.pos_lbl = ctk.CTkLabel(bar, text="--:--", font=self.f_small, text_color=MUTED, width=70)
        self.pos_lbl.pack(side="left", padx=8)
        self.trim_lbls = {}
        for key, name in (("end", "Akhir"), ("start", "Mulai")):
            box = ctk.CTkFrame(bar, fg_color=PANEL_2, corner_radius=8)
            box.pack(side="right", padx=(8, 0))
            ctk.CTkLabel(box, text=name, font=self.f_small, text_color=MUTED).pack(side="left", padx=(10, 4))
            for txt, delta in (("−1", -1), ("+1", 1)):
                if txt == "+1":
                    v = ctk.CTkLabel(box, text="--:--", font=self.f_small, text_color=TEXT, width=56)
                    v.pack(side="left")
                    self.trim_lbls[key] = v
                ctk.CTkButton(box, text=txt, width=34, height=26, fg_color=PANEL, hover_color=BORDER,
                              text_color=TEXT, font=self.f_small,
                              command=lambda k=key, dl=delta: self.trim(k, dl)).pack(side="left", padx=2, pady=3)
        self.player_prog = ctk.CTkProgressBar(body, height=4, progress_color=GOLD, fg_color=PANEL_2)
        self.player_prog.set(0)
        self.player_prog.pack(fill="x", pady=(8, 0))

        # ---- potong
        run = card(f)
        run.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        run.columnconfigure(1, weight=1)
        inv = {v: k for k, v in MODES.items()}
        self.mode_seg = ctk.CTkSegmentedButton(
            run, values=list(MODES), font=self.f_body, height=36,
            fg_color=PANEL_2, selected_color=CYAN, selected_hover_color="#26dccd",
            unselected_color=PANEL_2, unselected_hover_color=BORDER, text_color=TEXT)
        self.mode_seg.set(inv.get(self.cfg["mode"], "Cepat"))
        self.mode_seg.grid(row=0, column=0, padx=14, pady=(12, 6), sticky="w")
        self.prog = ctk.CTkProgressBar(run, height=8, progress_color=CYAN, fg_color=PANEL_2)
        self.prog.set(0)
        self.prog.grid(row=0, column=1, sticky="ew", padx=10)
        self.cut_btn = ctk.CTkButton(run, text="✂  Potong Klip", height=40, width=200, corner_radius=8,
                                     font=self.f_h, fg_color=GOLD, hover_color=GOLD_HOVER, text_color="#111",
                                     command=self.start_cut)
        self.cut_btn.grid(row=0, column=2, padx=14, pady=(12, 6))
        self.log = ctk.CTkTextbox(run, height=64, fg_color=PANEL_2, text_color=TEXT, corner_radius=8,
                                  font=ctk.CTkFont("Consolas", 11))
        self.log.grid(row=1, column=0, columnspan=3, sticky="ew", padx=14, pady=(0, 12))

    @property
    def mode(self):
        return MODES.get(self.mode_seg.get(), "fast")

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
        for w in self.clip_rows:
            w.destroy()
        self.clip_rows, self.keep_vars, self.plans, self.sel = [], [], [], None
        self.clip_count.configure(text="0")
        self.clip_empty.configure(text=text, text_color=GOLD)
        self.clip_empty.pack(pady=30)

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
                    dur = core.probe_duration(ff, path)
                    ps = core.plan_clips(session, start, dur)
                    for p_ in ps:
                        p_.video, p_.dur, p_.seg_start = path, dur, start
                    plans += ps
                    info.append(f"{os.path.basename(path)} mulai {str(start)[11:19]} durasi {int(dur or 0)} dtk")
                    LOG.info("Muat klip: %s mulai=%s durasi=%s -> %d klip", path, start, dur, len(ps))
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
        for w in self.clip_rows:
            w.destroy()
        self.clip_rows, self.keep_vars, self.sel = [], [], None
        self.clip_count.configure(text=str(len(plans)))
        if not plans:
            self.clip_empty.configure(text="Tidak ada momen di dalam rekaman ini.\nCek jam mulai rekaman.")
            self.clip_empty.pack(pady=30)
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
                        command=lambda: self._update_count()).pack(side="left", padx=(10, 4))
        ctk.CTkFrame(r, width=4, height=26, fg_color=col, corner_radius=2).pack(side="left", padx=(2, 10))
        txt = ctk.CTkFrame(r, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True)
        t1 = ctk.CTkLabel(txt, text=KIND_TEXT.get(best, best), font=ctk.CTkFont(FONT, 12, "bold"),
                          text_color=col, anchor="w", height=16)
        t1.pack(anchor="w")
        t2 = ctk.CTkLabel(txt, text="", font=ctk.CTkFont(FONT, 11), text_color=MUTED, anchor="w", height=14)
        t2.pack(anchor="w")
        r.info = t2
        t2.configure(text=self._clip_text(p))
        for w in (r, txt, t1, t2):
            w.bind("<Button-1>", lambda e, k=i: self.select_clip(k, play=True))
        return r

    @staticmethod
    def _clip_text(p):
        extra = f" + {len(p.labels) - 1} momen" if len(p.labels) > 1 else ""
        return f"{fmt_t(p.start)} · {p.end - p.start:.0f} dtk · {p.labels[0]}{extra}"

    def _row_text(self, i):
        self.clip_rows[i].info.configure(text=self._clip_text(self.plans[i]))

    def _update_count(self):
        n = sum(v.get() for v in self.keep_vars)
        self.clip_count.configure(text=f"{n}/{len(self.plans)}" if n != len(self.plans) else str(n))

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
        if play:
            self.play_sel()

    def play_sel(self):
        if self.sel is None:
            return
        p = self.plans[self.sel]
        self.player.play(p.video, p.start, p.end)

    def toggle_play(self):
        if self.player.playing:
            self.player.stop()
        else:
            self.play_sel()

    def trim(self, key, delta):
        if self.sel is None:
            return
        p = self.plans[self.sel]
        if key == "start":
            p.start = max(0.0, min(p.start + delta, p.end - 2))
            self.player.play(p.video, p.start, p.end)
        else:
            p.end = max(p.start + 2, p.end + delta)
            if p.dur:
                p.end = min(p.end, p.dur)
            self.player.play(p.video, max(p.start, p.end - 4), p.end)
        self.select_clip(self.sel)
        self._row_text(self.sel)

    def _tick_player(self):
        fr = self.player.frame
        if fr is not None and fr is not self._shown_frame:
            self._shown_frame = fr
            w = max(self.player_lbl.winfo_width() - 4, 50)
            h = max(self.player_lbl.winfo_height() - 4, 50)
            s = min(w / fr.width, h / fr.height)
            self.player_lbl.configure(image=ctk.CTkImage(fr, size=(int(fr.width * s), int(fr.height * s))), text="")
        self.play_btn.configure(text="■" if self.player.playing else "▶")
        if self.sel is not None and self.plans:
            p = self.plans[self.sel]
            self.pos_lbl.configure(text=fmt_t(self.player.pos) if self.player.frame else "--:--")
            span = max(0.1, p.end - p.start)
            self.player_prog.set(max(0, min(1, (self.player.pos - p.start) / span)))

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

    # ---- potong
    def start_cut(self):
        if not self.plans:
            inp = self._inputs()
            if not inp:
                return
            messagebox.showinfo("Nexus Cut", "Daftar klip dimuat dulu. Cek klipnya, lalu klik Potong Klip lagi.")
            self.load_clips(); return
        chosen = [p for p, v in zip(self.plans, self.keep_vars) if v.get()]
        if not chosen:
            messagebox.showinfo("Nexus Cut", "Belum ada klip yang dicentang."); return
        ff = core.find_ffmpeg()
        if not ff:
            messagebox.showerror("Nexus Cut", "ffmpeg belum terpasang.\nwinget install Gyan.FFmpeg"); return
        self.player.stop()
        self._sync_cfg()
        self.cut_btn.configure(state="disabled", text="Memotong...")
        self.prog.set(0)
        self.log.delete("1.0", "end")
        mode, out_dir = self.mode, self.out_var.get()

        def work():
            q = self.q
            try:
                q.put(("cutlog", f"{len(chosen)} klip dipilih dari {len(self.plans)}"))
                done = [0]

                def log(s):
                    q.put(("cutlog", s))
                    if s.startswith("["):
                        done[0] += 1
                        q.put(("cutprog", (done[0] - 0.5) / len(chosen)))
                outs = []
                for vid in dict.fromkeys(p_.video for p_ in chosen):
                    outs += core.cut_clips(vid, [p_ for p_ in chosen if p_.video == vid], out_dir, mode, ff, log)
                q.put(("cutlog", f"✓ Selesai: {len(outs)} klip di {out_dir}"))
                q.put(("cutdone", outs))
            except Exception as e:
                q.put(("cutlog", f"Error: {e}")); q.put(("cutdone", []))
        threading.Thread(target=work, daemon=True).start()

    # ---- klik momen di Studio
    def goto_marker(self, m):
        if self.recorder or (self.watcher and not (self.session and self.session.video)):
            self.status.set("Preview klip bisa dibuka setelah Stop Sesi.")
            return
        self.tabs.set("  Potong Klip  ")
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
            tk.Label(inner, text=title or f"★  {KIND_TEXT.get(m.kind, m.kind)}", bg="#0b0f17", fg=col,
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
        if hasattr(self, "mode_seg"):
            self.cfg["mode"] = self.mode
            self.cfg["clips_dir"] = self.out_var.get()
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
