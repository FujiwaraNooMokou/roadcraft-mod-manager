"""RoadCraft Mod Manager — Universal Desktop GUI (tkinter / ttk, zero external dependencies).

Run directly:
  python -I tools/mod_manager_gui.py
Or via RoadCraftModManager.bat in the project root.
"""
import contextlib
import io
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, simpledialog, ttk

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS_DIR)
sys.path.insert(0, TOOLS_DIR)

import mod_builder
import mod_manager
import mod_registry
import save_manager

STEAM_APP_ID = "2104890"

BG = "#15181e"
SURFACE = "#1e222b"
SURFACE_ALT = "#252b36"
BORDER = "#323a48"
FG = "#edf1f7"
FG_MUTED = "#98a2b3"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
SUCCESS = "#22c55e"
WARNING = "#f59e0b"
DANGER = "#ef4444"


class QueueWriter(io.TextIOBase):
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("log", s))
        return len(s)

    def flush(self):
        pass


class ModManagerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("RoadCraft Mod Manager")
        self.geometry("1140x750")
        self.minsize(920, 620)
        self.configure(bg=BG)

        self.settings = mod_registry.load_settings(mod_manager.DEFAULT_GAME_DIR)
        saved_game = self.settings.get("game_dir", "")
        if not saved_game or not os.path.isdir(saved_game):
            saved_game = mod_manager.DEFAULT_GAME_DIR
        self.game_dir_var = tk.StringVar(value=saved_game)
        default_save = self.settings.get("save_dir") or save_manager.find_default_save_dir()
        self.save_dir_var = tk.StringVar(value=default_save)

        self.busy = False
        self.queue = queue.Queue()
        self.ssl_paths_cache = {}
        self.last_pak_info = None

        self._configure_styles()
        self._build_ui()
        self.after(100, self._poll_queue)
        self.after(150, self.refresh_all)

    def _configure_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=SURFACE)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Card.TLabel", background=SURFACE, foreground=FG)
        style.configure("Muted.TLabel", background=BG, foreground=FG_MUTED, font=("Segoe UI", 9))
        style.configure("CardMuted.TLabel", background=SURFACE, foreground=FG_MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=FG, font=("Segoe UI", 14, "bold"))
        style.configure("Section.TLabel", background=SURFACE, foreground=FG, font=("Segoe UI", 10, "bold"))

        style.configure(
            "TEntry",
            fieldbackground=SURFACE_ALT,
            foreground=FG,
            insertcolor=FG,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=5,
        )
        style.configure(
            "TButton",
            background=SURFACE_ALT,
            foreground=FG,
            bordercolor=BORDER,
            focusthickness=0,
            padding=(10, 6),
        )
        style.map(
            "TButton",
            background=[("active", "#323a48"), ("disabled", "#1b1f27")],
            foreground=[("disabled", "#5c6473")],
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            bordercolor=ACCENT,
            font=("Segoe UI", 10, "bold"),
            padding=(14, 7),
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_HOVER), ("disabled", "#24344d")],
            foreground=[("disabled", "#7b8ca6")],
        )
        style.configure(
            "Danger.TButton",
            background="#3a2024",
            foreground="#fca5a5",
            bordercolor="#5c2830",
            padding=(12, 7),
        )
        style.map(
            "Danger.TButton",
            background=[("active", "#4f262c"), ("disabled", "#24191c")],
            foreground=[("disabled", "#6b4b50")],
        )
        style.configure(
            "Launch.TButton",
            background="#166534",
            foreground="#ffffff",
            bordercolor="#22c55e",
            font=("Segoe UI", 10, "bold"),
            padding=(14, 7),
        )
        style.map(
            "Launch.TButton",
            background=[("active", "#15803d"), ("disabled", "#1a2e22")],
            foreground=[("disabled", "#6b8a77")],
        )
        style.configure(
            "Treeview",
            background=SURFACE_ALT,
            fieldbackground=SURFACE_ALT,
            foreground=FG,
            bordercolor=BORDER,
            rowheight=26,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=SURFACE,
            foreground=FG_MUTED,
            bordercolor=BORDER,
            font=("Segoe UI", 9, "bold"),
            padding=(6, 4),
        )
        style.map("Treeview", background=[("selected", "#2d4a77")], foreground=[("selected", "#ffffff")])
        style.configure("TNotebook", background=SURFACE, bordercolor=BORDER)
        style.configure("TNotebook.Tab", background=SURFACE_ALT, foreground=FG_MUTED, padding=(12, 6))
        style.map("TNotebook.Tab", background=[("selected", SURFACE)], foreground=[("selected", FG)])
        style.configure("TPanedwindow", background=BG)
        style.configure("TProgressbar", background=ACCENT, troughcolor=SURFACE_ALT, bordercolor=BORDER)

    def _build_ui(self):
        header = ttk.Frame(self, padding=(14, 12, 14, 8))
        header.pack(fill="x")

        top_row = ttk.Frame(header)
        top_row.pack(fill="x")
        ttk.Label(top_row, text="RoadCraft Mod Manager", style="Title.TLabel").pack(side="left")

        self.proc_badge = tk.Label(
            top_row, text="● Проверка...", bg=SURFACE_ALT, fg=FG_MUTED, font=("Segoe UI", 9, "bold"), padx=10, pady=3
        )
        self.proc_badge.pack(side="right", padx=(8, 0))
        self.status_badge = tk.Label(
            top_row, text="● Проверка состояния...", bg=SURFACE_ALT, fg=FG_MUTED, font=("Segoe UI", 9, "bold"), padx=10, pady=3
        )
        self.status_badge.pack(side="right")

        path_row = ttk.Frame(header, padding=(0, 8, 0, 0))
        path_row.pack(fill="x")
        ttk.Label(path_row, text="Папка игры:", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self.game_entry = ttk.Entry(path_row, textvariable=self.game_dir_var)
        self.game_entry.pack(side="left", fill="x", expand=True)
        self.game_entry.bind("<Return>", lambda e: self._save_game_dir_and_refresh())
        ttk.Button(path_row, text="Обзор...", command=self._browse_game_dir).pack(side="left", padx=(8, 0))
        ttk.Button(path_row, text="Обновить статус", command=self.refresh_all).pack(side="left", padx=(8, 0))

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=14, pady=(2, 8))

        # Left Pane: Mod List
        left = ttk.Frame(paned, style="Card.TFrame", padding=10)
        paned.add(left, weight=3)

        ttk.Label(left, text="Список модов (порядок загрузки)", style="Section.TLabel").pack(anchor="w")

        tb = ttk.Frame(left, style="Card.TFrame", padding=(0, 8, 0, 8))
        tb.pack(fill="x")
        self.btn_add_zip = ttk.Button(tb, text="+ ZIP", command=self._import_zip)
        self.btn_add_zip.pack(side="left", padx=(0, 5))
        self.btn_add_dir = ttk.Button(tb, text="+ Папка", command=self._import_folder)
        self.btn_add_dir.pack(side="left", padx=(0, 5))
        self.btn_toggle = ttk.Button(tb, text="Вкл/Выкл", command=self._toggle_selected)
        self.btn_toggle.pack(side="left", padx=(0, 5))
        self.btn_up = ttk.Button(tb, text="↑", width=3, command=lambda: self._move_selected(-1))
        self.btn_up.pack(side="left", padx=(0, 3))
        self.btn_down = ttk.Button(tb, text="↓", width=3, command=lambda: self._move_selected(+1))
        self.btn_down.pack(side="left", padx=(0, 5))
        self.btn_del = ttk.Button(tb, text="Удалить", command=self._delete_selected)
        self.btn_del.pack(side="right")

        tree_wrap = ttk.Frame(left, style="Card.TFrame")
        tree_wrap.pack(fill="both", expand=True)
        self.mod_tree = ttk.Treeview(
            tree_wrap,
            columns=("enabled", "name", "kind", "note"),
            show="headings",
            selectmode="browse",
        )
        self.mod_tree.heading("enabled", text="Вкл")
        self.mod_tree.heading("name", text="Мод")
        self.mod_tree.heading("kind", text="Тип")
        self.mod_tree.heading("note", text="Статус")
        self.mod_tree.column("enabled", width=44, anchor="center", stretch=False)
        self.mod_tree.column("name", width=210, anchor="w")
        self.mod_tree.column("kind", width=78, anchor="center", stretch=False)
        self.mod_tree.column("note", width=180, anchor="w")
        self.mod_tree.tag_configure("disabled", foreground=FG_MUTED)
        self.mod_tree.tag_configure("installed", foreground=SUCCESS)
        self.mod_tree.tag_configure("pending", foreground="#60a5fa")
        self.mod_tree.tag_configure("conflict", foreground=WARNING)

        sb_mod = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.mod_tree.yview)
        self.mod_tree.configure(yscrollcommand=sb_mod.set)
        self.mod_tree.pack(side="left", fill="both", expand=True)
        sb_mod.pack(side="right", fill="y")

        self.mod_tree.bind("<<TreeviewSelect>>", lambda e: self._refresh_selected_files())
        self.mod_tree.bind("<Double-1>", lambda e: self._toggle_selected())
        self.mod_tree.bind("<space>", lambda e: self._toggle_selected())

        ttk.Label(
            left,
            text="Ниже в списке = выше приоритет при конфликте файлов. SSL/патч-моды всегда применяются поверх файловых.",
            style="CardMuted.TLabel",
            wraplength=460,
        ).pack(anchor="w", pady=(8, 0))

        # Right Pane: Notebook
        right = ttk.Frame(paned, style="Card.TFrame", padding=10)
        paned.add(right, weight=4)

        self.notebook = ttk.Notebook(right)
        self.notebook.pack(fill="both", expand=True)

        # Tab 1: Conflicts & Files
        tab_conf = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        self.notebook.add(tab_conf, text="Конфликты и файлы")

        self.conflict_summary = ttk.Label(tab_conf, text="Конфликтов не обнаружено.", style="Card.TLabel")
        self.conflict_summary.pack(anchor="w", pady=(0, 6))

        conf_wrap = ttk.Frame(tab_conf, style="Card.TFrame")
        conf_wrap.pack(fill="both", expand=True)
        self.conf_tree = ttk.Treeview(conf_wrap, columns=("path", "mods", "winner"), show="headings", height=7)
        self.conf_tree.heading("path", text="Файл / путь")
        self.conf_tree.heading("mods", text="Моды")
        self.conf_tree.heading("winner", text="Итог")
        self.conf_tree.column("path", width=230)
        self.conf_tree.column("mods", width=160)
        self.conf_tree.column("winner", width=180)
        self.conf_tree.tag_configure("conflict", foreground=WARNING)
        self.conf_tree.tag_configure("auto_merge", foreground=SUCCESS)
        sb_c = ttk.Scrollbar(conf_wrap, orient="vertical", command=self.conf_tree.yview)
        self.conf_tree.configure(yscrollcommand=sb_c.set)
        self.conf_tree.pack(side="left", fill="both", expand=True)
        sb_c.pack(side="right", fill="y")

        ttk.Label(tab_conf, text="Файлы выбранного мода:", style="CardMuted.TLabel").pack(anchor="w", pady=(10, 4))
        files_wrap = ttk.Frame(tab_conf, style="Card.TFrame")
        files_wrap.pack(fill="both", expand=True)
        self.files_list = tk.Listbox(
            files_wrap,
            bg=SURFACE_ALT,
            fg=FG,
            selectbackground="#2d4a77",
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            font=("Consolas", 9),
        )
        sb_f = ttk.Scrollbar(files_wrap, orient="vertical", command=self.files_list.yview)
        self.files_list.configure(yscrollcommand=sb_f.set)
        self.files_list.pack(side="left", fill="both", expand=True)
        sb_f.pack(side="right", fill="y")

        # Tab 2: Pak Status
        tab_paks = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        self.notebook.add(tab_paks, text="Состояние .pak файлов")

        self.pak_tree = ttk.Treeview(tab_paks, columns=("pak", "state", "size", "backup"), show="headings", height=6)
        self.pak_tree.heading("pak", text="Архив")
        self.pak_tree.heading("state", text="Состояние в игре")
        self.pak_tree.heading("size", text="Размер")
        self.pak_tree.heading("backup", text="Backup")
        self.pak_tree.column("pak", width=140, stretch=False)
        self.pak_tree.column("state", width=210)
        self.pak_tree.column("size", width=95, anchor="e", stretch=False)
        self.pak_tree.column("backup", width=130)
        self.pak_tree.tag_configure("ok", foreground=SUCCESS)
        self.pak_tree.tag_configure("warn", foreground=WARNING)
        self.pak_tree.tag_configure("modded", foreground="#93c5fd")
        self.pak_tree.tag_configure("err", foreground=DANGER)
        self.pak_tree.pack(fill="x", pady=(0, 10))

        self.state_meta_label = ttk.Label(tab_paks, text="", style="CardMuted.TLabel", justify="left")
        self.state_meta_label.pack(anchor="w")

        # Tab 3: Saves & Backups
        tab_saves = ttk.Frame(self.notebook, style="Card.TFrame", padding=8)
        self.notebook.add(tab_saves, text="Сейвы и бэкапы")

        s_path_row = ttk.Frame(tab_saves, style="Card.TFrame")
        s_path_row.pack(fill="x", pady=(0, 8))
        ttk.Label(s_path_row, text="Сейвы:", style="CardMuted.TLabel").pack(side="left", padx=(0, 6))
        self.save_entry = ttk.Entry(s_path_row, textvariable=self.save_dir_var)
        self.save_entry.pack(side="left", fill="x", expand=True)
        self.save_entry.bind("<Return>", lambda e: self._save_save_dir_and_refresh())
        ttk.Button(s_path_row, text="Обзор...", command=self._browse_save_dir).pack(side="left", padx=(6, 0))
        ttk.Button(s_path_row, text="Папка", command=self._open_save_dir).pack(side="left", padx=(4, 0))

        live_hdr = ttk.Frame(tab_saves, style="Card.TFrame")
        live_hdr.pack(fill="x", pady=(0, 4))
        ttk.Label(live_hdr, text="Текущие слоты в игре:", style="Section.TLabel").pack(side="left")
        self.btn_bk_all = ttk.Button(live_hdr, text="+ Бэкап всех слотов", command=self._backup_all_slots)
        self.btn_bk_all.pack(side="right")
        self.btn_bk_one = ttk.Button(live_hdr, text="+ Бэкап слота", command=self._backup_selected_slot)
        self.btn_bk_one.pack(side="right", padx=(0, 6))

        self.live_slots_tree = ttk.Treeview(
            tab_saves, columns=("slot", "files", "size", "mtime"), show="headings", height=4, selectmode="browse"
        )
        self.live_slots_tree.heading("slot", text="Слот")
        self.live_slots_tree.heading("files", text="Файлов")
        self.live_slots_tree.heading("size", text="Размер")
        self.live_slots_tree.heading("mtime", text="Изменён")
        self.live_slots_tree.column("slot", width=90, stretch=False)
        self.live_slots_tree.column("files", width=70, anchor="center", stretch=False)
        self.live_slots_tree.column("size", width=90, anchor="e", stretch=False)
        self.live_slots_tree.column("mtime", width=150)
        self.live_slots_tree.pack(fill="x", pady=(0, 10))

        bk_hdr = ttk.Frame(tab_saves, style="Card.TFrame")
        bk_hdr.pack(fill="x", pady=(0, 4))
        ttk.Label(bk_hdr, text="Сохранённые бэкапы:", style="Section.TLabel").pack(side="left")
        self.btn_bk_del = ttk.Button(bk_hdr, text="Удалить", command=self._delete_save_backup)
        self.btn_bk_del.pack(side="right")
        self.btn_bk_ren = ttk.Button(bk_hdr, text="Метка", command=self._rename_save_backup)
        self.btn_bk_ren.pack(side="right", padx=(0, 5))
        self.btn_bk_rest = ttk.Button(bk_hdr, text="Восстановить", command=self._restore_save_backup)
        self.btn_bk_rest.pack(side="right", padx=(0, 5))
        ttk.Button(bk_hdr, text="Папка бэкапов", command=self._open_backups_dir).pack(side="right", padx=(0, 5))

        bk_wrap = ttk.Frame(tab_saves, style="Card.TFrame")
        bk_wrap.pack(fill="both", expand=True)
        self.bk_tree = ttk.Treeview(
            bk_wrap, columns=("date", "label", "slots", "size", "mods"), show="headings", height=6, selectmode="browse"
        )
        self.bk_tree.heading("date", text="Дата")
        self.bk_tree.heading("label", text="Описание")
        self.bk_tree.heading("slots", text="Слоты")
        self.bk_tree.heading("size", text="ZIP")
        self.bk_tree.heading("mods", text="Моды на момент бэкапа")
        self.bk_tree.column("date", width=128, stretch=False)
        self.bk_tree.column("label", width=165)
        self.bk_tree.column("slots", width=95)
        self.bk_tree.column("size", width=68, anchor="e", stretch=False)
        self.bk_tree.column("mods", width=130)
        sb_bk = ttk.Scrollbar(bk_wrap, orient="vertical", command=self.bk_tree.yview)
        self.bk_tree.configure(yscrollcommand=sb_bk.set)
        self.bk_tree.pack(side="left", fill="both", expand=True)
        sb_bk.pack(side="right", fill="y")

        # --- Action Bar ---
        actions = ttk.Frame(self, padding=(14, 4, 14, 8))
        actions.pack(fill="x")

        self.btn_check = ttk.Button(actions, text="Проверить и собрать (без установки)", command=self._run_check)
        self.btn_check.pack(side="left", padx=(0, 8))
        self.btn_install = ttk.Button(actions, text="Применить в игру", style="Accent.TButton", command=self._run_install)
        self.btn_install.pack(side="left", padx=(0, 8))
        self.btn_uninstall = ttk.Button(actions, text="Вернуть оригиналы", style="Danger.TButton", command=self._run_uninstall)
        self.btn_uninstall.pack(side="left", padx=(0, 12))
        self.btn_launch = ttk.Button(actions, text="▶ Запустить RoadCraft", style="Launch.TButton", command=self._launch_game)
        self.btn_launch.pack(side="left")

        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=160)
        self.progress.pack(side="right")

        # --- Log Console ---
        log_frame = ttk.Frame(self, style="Card.TFrame", padding=(10, 6, 10, 8))
        log_frame.pack(fill="x", padx=14, pady=(0, 12))

        log_hdr = ttk.Frame(log_frame, style="Card.TFrame")
        log_hdr.pack(fill="x", pady=(0, 4))
        ttk.Label(log_hdr, text="Журнал операций", style="CardMuted.TLabel").pack(side="left")
        ttk.Button(log_hdr, text="Очистить", command=self._clear_log).pack(side="right")
        ttk.Button(log_hdr, text="Копировать лог", command=self._copy_log).pack(side="right", padx=(0, 6))

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            height=9,
            bg="#0f1116",
            fg="#d5dde8",
            insertbackground=FG,
            borderwidth=0,
            font=("Consolas", 9),
            state="disabled",
        )
        self.log_text.pack(fill="x")
        self.log_text.bind("<Button-3>", self._show_log_menu)

        self.log_menu = tk.Menu(self, tearoff=0, bg=SURFACE_ALT, fg=FG, activebackground=ACCENT, activeforeground="#ffffff")
        self.log_menu.add_command(label="Копировать выделенное", command=self._copy_log_selection)
        self.log_menu.add_command(label="Копировать весь лог", command=self._copy_log)
        self.log_menu.add_separator()
        self.log_menu.add_command(label="Очистить", command=self._clear_log)

    # --- Helpers ---
    def _append_log(self, text):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _copy_log(self):
        text = self.log_text.get("1.0", "end-1c")
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()

    def _copy_log_selection(self):
        try:
            text = self.log_text.get("sel.first", "sel.last")
        except tk.TclError:
            text = self.log_text.get("1.0", "end-1c")
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()

    def _show_log_menu(self, event):
        self.log_menu.tk_popup(event.x_root, event.y_root)

    def _set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for btn in (
            self.btn_add_zip, self.btn_add_dir, self.btn_toggle, self.btn_up, self.btn_down, self.btn_del,
            self.btn_check, self.btn_install, self.btn_uninstall, self.btn_launch,
            self.btn_bk_all, self.btn_bk_one, self.btn_bk_rest, self.btn_bk_ren, self.btn_bk_del,
        ):
            btn.configure(state=state)
        if busy:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _browse_game_dir(self):
        chosen = filedialog.askdirectory(initialdir=self.game_dir_var.get(), title="Выберите папку RoadCraft")
        if chosen:
            self.game_dir_var.set(os.path.normpath(chosen))
            self._save_game_dir_and_refresh()

    def _save_game_dir_and_refresh(self):
        self.settings["game_dir"] = self.game_dir_var.get().strip()
        mod_registry.save_settings(self.settings)
        self.ssl_paths_cache.clear()
        self.refresh_all()

    def _best_other_pak(self):
        bp = os.path.join(mod_manager.BACKUP_DIR, "default_other.pak")
        if os.path.isfile(bp):
            return bp
        gp = mod_manager.game_pak_path(self.game_dir_var.get().strip(), "default_other.pak")
        return gp if os.path.isfile(gp) else None

    def _ssl_patch_paths_map(self):
        orig_other = self._best_other_pak()
        out = {}
        for m in mod_registry.list_mods():
            if not m["enabled"] or m["type"] != "ssl_patch":
                continue
            mid = m["id"]
            if mid not in self.ssl_paths_cache:
                try:
                    self.ssl_paths_cache[mid] = mod_builder.predict_ssl_patch_paths(orig_other, m)
                except Exception:
                    self.ssl_paths_cache[mid] = []
            out[m["name"]] = self.ssl_paths_cache[mid]
        return out

    # --- Refresh UI ---
    def refresh_all(self):
        if self.busy:
            return
        self._refresh_mod_list()
        self._refresh_conflicts()
        self._refresh_selected_files()
        self._refresh_saves()
        game_dir = self.game_dir_var.get().strip()
        threading.Thread(target=self._bg_inspect, args=(game_dir,), daemon=True).start()

    def _bg_inspect(self, game_dir):
        running = mod_manager.is_game_running()
        if not os.path.isdir(game_dir):
            self.queue.put(("inspect_done", (running, None, {})))
            return
        info = mod_manager.inspect_all(game_dir)
        state = mod_manager.load_state()
        self.queue.put(("inspect_done", (running, info, state)))

    def _apply_inspect(self, running, info, state):
        self.last_pak_info = info
        if running:
            self.proc_badge.configure(text="● RoadCraft ЗАПУЩЕН", bg="#3f1d22", fg="#fca5a5")
        else:
            self.proc_badge.configure(text="● Игра закрыта", bg=SURFACE_ALT, fg=FG_MUTED)

        for iid in self.pak_tree.get_children():
            self.pak_tree.delete(iid)

        if info is None:
            self.status_badge.configure(text="● Папка игры не найдена", bg="#3f1d22", fg="#fca5a5")
            self.state_meta_label.configure(text="Укажите корректный путь к папке RoadCraft.")
            return

        modded_flags = [d["game_modded"] for d in info.values()]
        for name, d in info.items():
            size_mb = f"{d['game_size'] / (1024 * 1024):.2f} МБ" if d["game_exists"] else "—"
            if not d["game_exists"]:
                st_txt, tag = "Отсутствует", "err"
            elif d["game_modded"]:
                st_txt = "Моды установлены" + (" (актуально)" if d["game_matches_build"] else " (отличается от build/)")
                tag = "modded"
            elif d["game_matches_backup"]:
                st_txt, tag = "Оригинал (совпадает с backup/)", "ok"
            elif d["backup_exists"]:
                st_txt, tag = "Оригинал (ИГРА ОБНОВИЛАСЬ!)", "warn"
            else:
                st_txt, tag = "Оригинал (нет backup/)", "warn"
            bk_txt = "OK" if (d["backup_exists"] and not d["backup_modded"]) else ("ПОВРЕЖДЁН" if d["backup_modded"] else "нет")
            self.pak_tree.insert("", "end", values=(name, st_txt, size_mb, bk_txt), tags=(tag,))

        if any(x is None for x in modded_flags):
            self.status_badge.configure(text="● Не все файлы найдены", bg="#3f1d22", fg="#fca5a5")
        elif any(modded_flags):
            partial = any((not d["game_modded"] and not d["game_matches_backup"]) for d in info.values())
            if partial:
                self.status_badge.configure(text="● Смешанное состояние!", bg="#3f1d22", fg="#fca5a5")
            else:
                self.status_badge.configure(text="● Моды установлены", bg="#1e3a5f", fg="#93c5fd")
        else:
            if all(d["game_matches_backup"] for d in info.values()):
                self.status_badge.configure(text="● Оригиналы (backup актуален)", bg="#183625", fg="#86efac")
            else:
                self.status_badge.configure(text="● Первый запуск / обновление игры", bg="#423112", fg="#fcd34d")

        meta_lines = []
        if state.get("backup_updated_at"):
            meta_lines.append(f"Последнее обновление backup/: {state['backup_updated_at']}")
        if state.get("build_updated_at"):
            meta_lines.append(f"Последняя сборка build/: {state['build_updated_at']}")
        if state.get("installed_at"):
            meta_lines.append(f"Последняя установка в игру: {state['installed_at']}")
        if state.get("installed_game_files"):
            meta_lines.append(f"Установлено внешних файлов в root/: {len(state['installed_game_files'])}")
        self.state_meta_label.configure(text="\n".join(meta_lines) if meta_lines else "История установок пока пуста.")
        self._refresh_mod_list()

    def _refresh_mod_list(self):
        selected = self.mod_tree.selection()
        sel_id = selected[0] if selected else None

        for iid in self.mod_tree.get_children():
            self.mod_tree.delete(iid)

        mods = mod_registry.list_mods()
        conflicts = mod_registry.analyze_conflicts(self._ssl_patch_paths_map())
        conflicted_names = {m for c in conflicts if c["kind"] == "conflict" for m in c["mods"]}

        state = mod_manager.load_state()
        game_has_mods = bool(
            (self.last_pak_info and any(d.get("game_modded") for d in self.last_pak_info.values()))
            or state.get("installed_game_files")
        )
        installed_ids = set(state.get("installed_mods", [])) if game_has_mods else set()

        for m in mods:
            chk = "✓" if m["enabled"] else "☐"
            kind_txt = "SSL/патч" if m["type"] == "ssl_patch" else f"{mod_registry.count_mod_files(m)} ф."
            in_game = m["id"] in installed_ids
            if m["enabled"]:
                if m["name"] in conflicted_names:
                    tags = ("conflict",)
                    note = "Установлен (конфликт)" if in_game else "Конфликт (ожидает)"
                elif in_game:
                    tags = ("installed",)
                    note = "Установлен в игру"
                else:
                    tags = ("pending",)
                    note = "Ожидает применения"
            else:
                if in_game:
                    tags = ("conflict",)
                    note = "Будет отключён при применении"
                else:
                    tags = ("disabled",)
                    note = "Выключен"
            self.mod_tree.insert("", "end", iid=m["id"], values=(chk, m["name"], kind_txt, note), tags=tags)

        if sel_id and self.mod_tree.exists(sel_id):
            self.mod_tree.selection_set(sel_id)
        elif mods:
            self.mod_tree.selection_set(mods[0]["id"])

    def _refresh_conflicts(self):
        for iid in self.conf_tree.get_children():
            self.conf_tree.delete(iid)

        report = mod_registry.analyze_conflicts(self._ssl_patch_paths_map())
        hard = [c for c in report if c["kind"] == "conflict"]
        auto = [c for c in report if c["kind"] == "auto_merge"]

        if not report:
            self.conflict_summary.configure(text="Конфликтов между включёнными модами нет.")
        else:
            self.conflict_summary.configure(
                text=f"Перезаписей между файловыми модами: {len(hard)}  |  Совместимых наложений с SSL-модами: {len(auto)}"
            )
        for c in report:
            self.conf_tree.insert("", "end", values=(c["path"], ", ".join(c["mods"]), c["winner"]), tags=(c["kind"],))

    def _refresh_selected_files(self):
        self.files_list.delete(0, "end")
        sel = self.mod_tree.selection()
        if not sel:
            return
        meta = mod_registry.get_mod_meta(sel[0])
        if not meta:
            return
        if meta["type"] == "ssl_patch":
            for rel in meta.get("new_modules", []):
                self.files_list.insert("end", f"[SSL новый] ssl/{rel}")
            for h in meta.get("entry_hooks", []):
                self.files_list.insert("end", f"[SSL хук]   ssl/{h['target']} :: {h['function']}()")
            orig_other = self._best_other_pak()
            for p in mod_builder.predict_ssl_patch_paths(orig_other, meta):
                self.files_list.insert("end", f"[патч]      {p}")
        else:
            pak_map = mod_registry.get_mod_pak_files(meta)
            for pak_name in ("default_ssl.pak", "resources.pak", "default_other.pak"):
                for p in pak_map.get(pak_name, []):
                    self.files_list.insert("end", f"[{pak_name}] {p}")
            for pak_name, rels in pak_map.items():
                if pak_name not in ("default_ssl.pak", "resources.pak", "default_other.pak"):
                    for p in rels:
                        self.files_list.insert("end", f"[{pak_name}] {p}")
            for p in mod_registry.get_mod_game_files(meta):
                self.files_list.insert("end", f"[root] {p}")

    # --- Mod Actions ---
    def _import_zip(self):
        path = filedialog.askopenfilename(title="Выберите ZIP-архив мода", filetypes=[("ZIP archives", "*.zip")])
        if not path:
            return
        pak_hint = self._best_other_pak()

        def task():
            meta = mod_registry.import_mod_from_zip(path, pak_path=pak_hint)
            cnt = mod_registry.count_mod_files(meta)
            print(f"Импортирован мод '{meta['name']}' (тип: {meta['type']}, файлов: {cnt}).")
            self.ssl_paths_cache.clear()

        self._run_bg("Импорт ZIP-мода", task)

    def _import_folder(self):
        path = filedialog.askdirectory(title="Выберите папку мода")
        if not path:
            return
        pak_hint = self._best_other_pak()

        def task():
            meta = mod_registry.import_mod_from_folder(path, pak_path=pak_hint)
            cnt = mod_registry.count_mod_files(meta)
            print(f"Импортирован мод '{meta['name']}' (тип: {meta['type']}, файлов: {cnt}).")
            self.ssl_paths_cache.clear()

        self._run_bg("Импорт папки мода", task)

    def _toggle_selected(self):
        sel = self.mod_tree.selection()
        if not sel:
            return
        mid = sel[0]
        cur = next((m["enabled"] for m in mod_registry.list_mods() if m["id"] == mid), False)
        mod_registry.set_mod_enabled(mid, not cur)
        self._refresh_mod_list()
        self._refresh_conflicts()

    def _move_selected(self, delta):
        sel = self.mod_tree.selection()
        if not sel:
            return
        if mod_registry.move_mod(sel[0], delta):
            self._refresh_mod_list()
            self._refresh_conflicts()

    def _delete_selected(self):
        sel = self.mod_tree.selection()
        if not sel:
            return
        mid = sel[0]
        meta = mod_registry.get_mod_meta(mid)
        name = meta["name"] if meta else mid
        if messagebox.askyesno("Удалить мод", f"Удалить мод '{name}' из библиотеки менеджера?"):
            mod_registry.delete_mod(mid)
            self.ssl_paths_cache.pop(mid, None)
            self._append_log(f"Удалён мод '{name}'.\n")
            self.refresh_all()

    # --- Saves & Launch Actions ---
    def _browse_save_dir(self):
        chosen = filedialog.askdirectory(initialdir=self.save_dir_var.get(), title="Выберите папку Main\\save")
        if chosen:
            self.save_dir_var.set(os.path.normpath(chosen))
            self._save_save_dir_and_refresh()

    def _save_save_dir_and_refresh(self):
        self.settings["save_dir"] = self.save_dir_var.get().strip()
        mod_registry.save_settings(self.settings)
        self._refresh_saves()

    def _open_save_dir(self):
        p = self.save_dir_var.get().strip()
        if p and os.path.isdir(p):
            os.startfile(p)
        else:
            messagebox.showwarning("Папка не найдена", f"Папка сохранений не найдена:\n{p}")

    def _open_backups_dir(self):
        os.makedirs(save_manager.SAVE_BACKUPS_DIR, exist_ok=True)
        os.startfile(save_manager.SAVE_BACKUPS_DIR)

    def _active_mod_names(self):
        return [m["name"] for m in mod_registry.list_mods() if m["enabled"]]

    def _refresh_saves(self):
        for iid in self.live_slots_tree.get_children():
            self.live_slots_tree.delete(iid)
        for s in save_manager.list_live_slots(self.save_dir_var.get().strip()):
            mb = f"{s['size'] / (1024 * 1024):.2f} МБ"
            self.live_slots_tree.insert("", "end", iid=s["name"], values=(s["name"], s["files"], mb, s["mtime_str"]))

        for iid in self.bk_tree.get_children():
            self.bk_tree.delete(iid)
        for b in save_manager.list_backups():
            mb = f"{b.get('zip_size', 0) / (1024 * 1024):.2f} МБ"
            slots_str = ", ".join(b.get("slots", []))
            mods_str = ", ".join(b.get("active_mods", [])) or "оригинал"
            self.bk_tree.insert("", "end", iid=b["id"], values=(b.get("created_at", ""), b.get("label", ""), slots_str, mb, mods_str))

    def _do_create_backup(self, slots=None):
        save_dir = self.save_dir_var.get().strip()
        if not save_dir or not os.path.isdir(save_dir):
            messagebox.showerror("Ошибка", "Укажите существующую папку сохранений (Main\\save).")
            return
        if mod_manager.is_game_running():
            if not messagebox.askyesno("Игра запущена", "RoadCraft сейчас запущен. Всё равно сделать бэкап?"):
                return
        default_lbl = f"Слоты: {', '.join(slots)}" if slots else "Все слоты"
        label = simpledialog.askstring("Бэкап сохранений", "Описание / метка бэкапа:", initialvalue=default_lbl, parent=self)
        if label is None:
            return
        active = self._active_mod_names()

        def task():
            rec = save_manager.create_backup(save_dir, slots=slots, label=label, active_mods=active)
            print(f"Создан бэкап '{rec['label']}': {', '.join(rec['slots'])} ({rec['file_count']} файлов, {rec['zip_size']/(1024*1024):.2f} МБ)")

        self._run_bg("Создание бэкапа сейвов", task)

    def _backup_all_slots(self):
        self._do_create_backup(slots=None)

    def _backup_selected_slot(self):
        sel = self.live_slots_tree.selection()
        if not sel:
            messagebox.showinfo("Выберите слот", "Сначала выберите слот (например, SLOT_0) в списке выше.")
            return
        self._do_create_backup(slots=[sel[0]])

    def _restore_save_backup(self):
        sel = self.bk_tree.selection()
        if not sel:
            messagebox.showinfo("Выберите бэкап", "Выберите бэкап в списке для восстановления.")
            return
        if mod_manager.is_game_running():
            messagebox.showerror("Игра запущена", "Сначала закройте RoadCraft перед восстановлением сохранений!")
            return
        bid = sel[0]
        rec = next((b for b in save_manager.list_backups() if b["id"] == bid), None)
        if not rec:
            return
        if not messagebox.askyesno(
            "Восстановить сохранения",
            f"Восстановить бэкап '{rec['label']}' ({', '.join(rec['slots'])})?\n\n"
            "Перед перезаписью текущих слотов автоматически будет создан страховочный бэкап.",
        ):
            return
        save_dir = self.save_dir_var.get().strip()
        active = self._active_mod_names()

        def task():
            r, cnt, safety = save_manager.restore_backup(bid, save_dir, auto_safety_backup=True, active_mods=active)
            if safety:
                print(f"Создан страховочный авто-бэкап: {safety['label']} ({safety['zip_file']})")
            print(f"Восстановлен бэкап '{r['label']}': слоты {', '.join(r['slots'])} ({cnt} файлов).")

        self._run_bg("Восстановление сохранений", task)

    def _rename_save_backup(self):
        sel = self.bk_tree.selection()
        if not sel:
            return
        bid = sel[0]
        rec = next((b for b in save_manager.list_backups() if b["id"] == bid), None)
        if not rec:
            return
        new_lbl = simpledialog.askstring("Переименовать бэкап", "Новое описание:", initialvalue=rec["label"], parent=self)
        if new_lbl is not None and save_manager.rename_backup(bid, new_lbl):
            self._refresh_saves()

    def _delete_save_backup(self):
        sel = self.bk_tree.selection()
        if not sel:
            return
        bid = sel[0]
        rec = next((b for b in save_manager.list_backups() if b["id"] == bid), None)
        if not rec:
            return
        if messagebox.askyesno("Удалить бэкап", f"Удалить архив бэкапа '{rec['label']}'?"):
            save_manager.delete_backup(bid)
            self._append_log(f"Удалён бэкап сейвов '{rec['label']}'.\n")
            self._refresh_saves()

    def _launch_game(self):
        if mod_manager.is_game_running():
            messagebox.showinfo("Игра уже запущена", "RoadCraft уже запущен.")
            return
        try:
            os.startfile(f"steam://rungameid/{STEAM_APP_ID}")
            self._append_log(f"Запуск RoadCraft через Steam (AppID {STEAM_APP_ID})...\n")
            self.after(3000, self.refresh_all)
        except Exception as e:
            exe = os.path.join(self.game_dir_var.get().strip(), "root", "bin", "pc", "Roadcraft - Retail.exe")
            if os.path.isfile(exe):
                os.startfile(exe)
                self._append_log(f"Запуск {exe}...\n")
            else:
                messagebox.showerror("Ошибка запуска", f"Не удалось запустить RoadCraft: {e}")

    # --- Background Actions ---
    def _run_bg(self, label, fn):
        if self.busy:
            return
        self._set_busy(True)
        self._append_log(f"\n=== {label} ===\n")

        def worker():
            writer = QueueWriter(self.queue)
            ok = True
            err_msg = None
            with contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                try:
                    fn()
                except SystemExit as e:
                    if e.code not in (0, None):
                        ok = False
                        err_msg = str(e.code)
                        print(err_msg)
                except Exception as e:
                    ok = False
                    err_msg = f"Непредвиденная ошибка: {e}"
                    print(err_msg)
            self.queue.put(("task_done", (label, ok, err_msg)))

        threading.Thread(target=worker, daemon=True).start()

    def _run_check(self):
        game_dir = self.game_dir_var.get().strip()
        self._run_bg("Проверка и сборка (без установки)", lambda: mod_manager.cmd_check(game_dir))

    def _run_install(self):
        game_dir = self.game_dir_var.get().strip()
        self._run_bg("Применение модов в игру", lambda: mod_manager.cmd_install(game_dir))

    def _run_uninstall(self):
        if not messagebox.askyesno("Вернуть оригиналы", "Восстановить оригинальные файлы игры из backup/ (если моды установлены)?"):
            return
        game_dir = self.game_dir_var.get().strip()
        self._run_bg("Восстановление оригиналов", lambda: mod_manager.cmd_uninstall(game_dir))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "inspect_done":
                    self._apply_inspect(*payload)
                elif kind == "task_done":
                    label, ok, err_msg = payload
                    self._set_busy(False)
                    self.ssl_paths_cache.clear()
                    self.refresh_all()
                    if not ok and err_msg:
                        messagebox.showerror(label, err_msg)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)


def main():
    app = ModManagerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
