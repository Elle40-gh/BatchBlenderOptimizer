"""
XR Model Optimizer — GUI Launcher
==================================
Standalone Python tkinter app that:
  1. Browses and selects 3D model files
  2. Shows poly count estimates per file (file size based)
  3. Sets per-model target tris (with global default)
  4. Configures pipeline steps
  5. Launches Blender headless with JSON config
  6. Shows real-time progress

Requirements: Python 3.8+, Blender installed
Run: python xr_optimizer_gui.py
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import os
import sys
import json
import subprocess
import threading
import winreg
import glob
from pathlib import Path
from datetime import datetime

SUPPORTED_FORMATS = {".fbx", ".obj", ".glb", ".gltf"}
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BLENDER_SCRIPT = os.path.join(SCRIPT_DIR, "xr_optimizer_blender.py")
CONFIG_FILE = os.path.join(SCRIPT_DIR, "xr_optimizer_settings.json")


# ============================================================
# BLENDER AUTO-DETECTION
# ============================================================
def find_blender():
    """Try to find Blender executable on Windows."""
    candidates = []

    # 1. Check PATH
    import shutil
    path_blender = shutil.which("blender")
    if path_blender:
        candidates.append(path_blender)

    # 2. Check common install locations
    program_dirs = [
        os.environ.get("PROGRAMFILES", "C:\\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", "C:\\Program Files (x86)"),
    ]
    for pdir in program_dirs:
        bf_dir = os.path.join(pdir, "Blender Foundation")
        if os.path.isdir(bf_dir):
            for folder in sorted(os.listdir(bf_dir), reverse=True):
                exe = os.path.join(bf_dir, folder, "blender.exe")
                if os.path.isfile(exe):
                    candidates.append(exe)

    # 3. Check Windows Registry
    try:
        for hive in [winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER]:
            try:
                key = winreg.OpenKey(hive, r"SOFTWARE\BlenderFoundation")
                val, _ = winreg.QueryValueEx(key, "Install_Dir")
                exe = os.path.join(val, "blender.exe")
                if os.path.isfile(exe):
                    candidates.append(exe)
                winreg.CloseKey(key)
            except (FileNotFoundError, OSError):
                pass
    except Exception:
        pass

    # 4. Steam common location
    steam_blender = os.path.expandvars(
        r"%PROGRAMFILES(X86)%\Steam\steamapps\common\Blender\blender.exe")
    if os.path.isfile(steam_blender):
        candidates.append(steam_blender)

    # Return first valid candidate
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


# ============================================================
# SETTINGS PERSISTENCE
# ============================================================
def load_settings():
    defaults = {
        "blender_path": find_blender(),
        "last_browse_dir": "",
        "target_tris": 20000,
        "min_tris_skip": 5000,
        "backup": True,
        "pipeline": {
            "clean_topology": True,
            "remove_small_parts": True,
            "remove_small_parts_threshold": 0.01,
            "merge_by_material": True,
            "decimate": True,
            "auto_smooth": True,
            "auto_smooth_angle": 30,
            "texture_downscale": True,
            "texture_max_size": 2048,
        }
    }
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r') as f:
                saved = json.load(f)
            # Merge with defaults (in case new keys were added)
            for k, v in defaults.items():
                if k not in saved:
                    saved[k] = v
                elif k == "pipeline":
                    for pk, pv in v.items():
                        if pk not in saved["pipeline"]:
                            saved["pipeline"][pk] = pv
            return saved
        except Exception:
            pass
    return defaults


def save_settings(settings):
    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump(settings, f, indent=2)
    except Exception:
        pass


# ============================================================
# MAIN APPLICATION
# ============================================================
class XROptimizerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("XR Model Optimizer")
        self.root.geometry("950x700")
        self.root.minsize(800, 600)

        self.settings = load_settings()
        self.model_list = []  # List of dicts: {path, filename, size_mb, target_tris, selected}
        self.process = None
        self.is_running = False

        self.build_ui()

    def build_ui(self):
        # Main container
        main_frame = ttk.Frame(self.root, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # ---- TOP: Blender path ----
        blender_frame = ttk.LabelFrame(main_frame, text="Blender", padding=5)
        blender_frame.pack(fill=tk.X, pady=(0, 5))

        ttk.Label(blender_frame, text="Path:").pack(side=tk.LEFT)
        self.blender_var = tk.StringVar(value=self.settings["blender_path"])
        blender_entry = ttk.Entry(blender_frame, textvariable=self.blender_var, width=60)
        blender_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        ttk.Button(blender_frame, text="Browse", command=self.browse_blender).pack(side=tk.LEFT)

        if self.settings["blender_path"]:
            status_text = f"✓ Found"
        else:
            status_text = "✗ Not found"
        self.blender_status = ttk.Label(blender_frame, text=status_text)
        self.blender_status.pack(side=tk.LEFT, padx=(10, 0))

        # ---- MIDDLE: Split into left (file list) and right (settings) ----
        middle_frame = ttk.Frame(main_frame)
        middle_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Left panel: File list
        left_frame = ttk.LabelFrame(middle_frame, text="Models", padding=5)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 5))

        # File list toolbar
        toolbar = ttk.Frame(left_frame)
        toolbar.pack(fill=tk.X, pady=(0, 5))

        ttk.Button(toolbar, text="Add Files", command=self.add_files).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Add Folder", command=self.add_folder).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Remove Selected", command=self.remove_selected).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="Clear All", command=self.clear_all).pack(side=tk.LEFT, padx=2)

        # Treeview for file list
        columns = ("selected", "filename", "size", "target")
        self.tree = ttk.Treeview(left_frame, columns=columns, show="headings",
                                  selectmode="extended")
        self.tree.heading("selected", text="✓", anchor=tk.CENTER)
        self.tree.heading("filename", text="Filename")
        self.tree.heading("size", text="Size (MB)")
        self.tree.heading("target", text="Target Tris")

        self.tree.column("selected", width=30, anchor=tk.CENTER, stretch=False)
        self.tree.column("filename", width=250)
        self.tree.column("size", width=80, anchor=tk.CENTER)
        self.tree.column("target", width=100, anchor=tk.CENTER)

        scrollbar = ttk.Scrollbar(left_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Double-click to toggle selection, right-click for target override
        self.tree.bind("<Double-1>", self.toggle_selection)
        self.tree.bind("<Button-3>", self.show_context_menu)

        # File count label
        self.file_count_var = tk.StringVar(value="0 models")
        ttk.Label(left_frame, textvariable=self.file_count_var).pack(pady=(5, 0))

        # Right panel: Settings (scrollable)
        right_outer = ttk.Frame(middle_frame, width=280)
        right_outer.pack(side=tk.RIGHT, fill=tk.BOTH)
        right_outer.pack_propagate(False)

        right_canvas = tk.Canvas(right_outer, width=265, highlightthickness=0)
        right_scrollbar = ttk.Scrollbar(right_outer, orient=tk.VERTICAL, command=right_canvas.yview)
        right_frame = ttk.Frame(right_canvas)

        right_frame.bind("<Configure>",
            lambda e: right_canvas.configure(scrollregion=right_canvas.bbox("all")))
        right_canvas.create_window((0, 0), window=right_frame, anchor="nw", width=260)
        right_canvas.configure(yscrollcommand=right_scrollbar.set)

        right_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        right_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Mousewheel scrolling only when hovering over settings panel
        def _on_settings_mousewheel(event):
            right_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        def _bind_settings_scroll(event):
            right_canvas.bind_all("<MouseWheel>", _on_settings_mousewheel)
        def _unbind_settings_scroll(event):
            right_canvas.unbind_all("<MouseWheel>")
        right_canvas.bind("<Enter>", _bind_settings_scroll)
        right_canvas.bind("<Leave>", _unbind_settings_scroll)
        right_frame.bind("<Enter>", _bind_settings_scroll)
        right_frame.bind("<Leave>", _unbind_settings_scroll)

        # Global settings
        global_frame = ttk.LabelFrame(right_frame, text="Decimation", padding=5)
        global_frame.pack(fill=tk.X, pady=(0, 5))

        # Decimation mode selector
        ttk.Label(global_frame, text="Mode:").grid(row=0, column=0, sticky=tk.W)
        self.decimate_mode_var = tk.StringVar(value=self.settings.get("decimate_mode", "target_tris"))
        mode_combo = ttk.Combobox(global_frame, textvariable=self.decimate_mode_var,
                                   values=["target_tris", "ratio", "per_object_max"], 
                                   width=14, state="readonly")
        mode_combo.grid(row=0, column=1, padx=5)
        mode_combo.bind("<<ComboboxSelected>>", self._on_decimate_mode_change)

        ttk.Label(global_frame, text="Target tris (total):").grid(row=1, column=0, sticky=tk.W)
        self.target_var = tk.IntVar(value=self.settings["target_tris"])
        self.target_entry = ttk.Entry(global_frame, textvariable=self.target_var, width=10)
        self.target_entry.grid(row=1, column=1, padx=5)

        ttk.Label(global_frame, text="Ratio (%):").grid(row=2, column=0, sticky=tk.W)
        self.ratio_var = tk.IntVar(value=self.settings.get("ratio_percent", 50))
        self.ratio_entry = ttk.Entry(global_frame, textvariable=self.ratio_var, width=10)
        self.ratio_entry.grid(row=2, column=1, padx=5)

        ttk.Label(global_frame, text="Per-object max:").grid(row=3, column=0, sticky=tk.W)
        self.per_object_max_var = tk.IntVar(value=self.settings.get("per_object_max", 5000))
        self.per_object_entry = ttk.Entry(global_frame, textvariable=self.per_object_max_var, width=10)
        self.per_object_entry.grid(row=3, column=1, padx=5)

        ttk.Label(global_frame, text="Min tris skip:").grid(row=4, column=0, sticky=tk.W)
        self.min_skip_var = tk.IntVar(value=self.settings["min_tris_skip"])
        ttk.Entry(global_frame, textvariable=self.min_skip_var, width=10).grid(row=4, column=1, padx=5)

        self.backup_var = tk.BooleanVar(value=self.settings["backup"])
        ttk.Checkbutton(global_frame, text="Create .bak backups",
                        variable=self.backup_var).grid(row=5, column=0, columnspan=2, sticky=tk.W, pady=5)

        # Highlight active mode fields
        self._on_decimate_mode_change()

        # Pipeline settings
        pipe_frame = ttk.LabelFrame(right_frame, text="Pipeline Steps", padding=5)
        pipe_frame.pack(fill=tk.X, pady=(0, 5))

        pipeline = self.settings["pipeline"]
        self.pipe_vars = {}

        steps = [
            ("clean_topology", "Clean topology (merge verts)"),
            ("remove_small_parts", "Remove small detached parts"),
            ("merge_all", "Merge ALL into one mesh"),
            ("merge_by_material", "Merge objects by material"),
            ("decimate", "Decimate (reduce polys)"),
            ("auto_smooth", "Auto-smooth normals"),
            ("texture_downscale", "Downscale textures"),
        ]

        for i, (key, label) in enumerate(steps):
            default_val = pipeline.get(key, False if key == "merge_all" else True)
            var = tk.BooleanVar(value=default_val)
            self.pipe_vars[key] = var
            ttk.Checkbutton(pipe_frame, text=label, variable=var).grid(
                row=i, column=0, sticky=tk.W, pady=1)

        # Parameters
        row_after_steps = len(steps)
        ttk.Separator(pipe_frame, orient=tk.HORIZONTAL).grid(
            row=row_after_steps, column=0, sticky=tk.EW, pady=5)

        # FBX export option
        self.pipe_vars["bake_anim"] = tk.BooleanVar(
            value=pipeline.get("bake_anim", False))
        ttk.Checkbutton(pipe_frame, text="Bake animations (FBX export)",
                        variable=self.pipe_vars["bake_anim"]).grid(
            row=row_after_steps + 1, column=0, sticky=tk.W, pady=1)

        param_start = row_after_steps + 2
        ttk.Label(pipe_frame, text="Max texture px:").grid(row=param_start, column=0, sticky=tk.W, pady=(5, 0))
        self.tex_size_var = tk.IntVar(value=pipeline.get("texture_max_size", 2048))
        tex_combo = ttk.Combobox(pipe_frame, textvariable=self.tex_size_var,
                                  values=[512, 1024, 2048, 4096], width=8, state="readonly")
        tex_combo.grid(row=param_start + 1, column=0, sticky=tk.W, padx=20)

        ttk.Label(pipe_frame, text="Smooth angle (°):").grid(row=param_start + 2, column=0, sticky=tk.W, pady=(5, 0))
        self.smooth_angle_var = tk.IntVar(value=pipeline.get("auto_smooth_angle", 30))
        ttk.Entry(pipe_frame, textvariable=self.smooth_angle_var, width=8).grid(
            row=param_start + 3, column=0, sticky=tk.W, padx=20)

        ttk.Label(pipe_frame, text="Small parts (% of largest):").grid(row=param_start + 4, column=0, sticky=tk.W, pady=(5, 0))
        self.small_parts_var = tk.DoubleVar(value=pipeline.get("remove_small_parts_threshold", 0.01) * 100)
        ttk.Entry(pipe_frame, textvariable=self.small_parts_var, width=8).grid(
            row=param_start + 5, column=0, sticky=tk.W, padx=20)

        # Apply target to selected button
        ttk.Button(right_frame, text="Apply Global Target to All",
                   command=self.apply_global_target).pack(fill=tk.X, pady=5)

        # ---- BOTTOM: Progress and Run ----
        bottom_frame = ttk.Frame(main_frame)
        bottom_frame.pack(fill=tk.X, pady=(5, 0))

        # Progress
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(bottom_frame, variable=self.progress_var,
                                             maximum=100, mode='determinate')
        self.progress_bar.pack(fill=tk.X, pady=(0, 5))

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(bottom_frame, textvariable=self.status_var).pack(side=tk.LEFT)

        # Run / Stop buttons
        btn_frame = ttk.Frame(bottom_frame)
        btn_frame.pack(side=tk.RIGHT)

        self.run_btn = ttk.Button(btn_frame, text="▶  Run Optimization", command=self.run_optimization)
        self.run_btn.pack(side=tk.LEFT, padx=5)

        self.stop_btn = ttk.Button(btn_frame, text="■  Stop", command=self.stop_optimization,
                                    state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT)

        # Log area (expandable)
        log_frame = ttk.LabelFrame(main_frame, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(5, 0))

        self.log_text = tk.Text(log_frame, height=10, wrap=tk.WORD, state=tk.DISABLED,
                                 font=("Consolas", 9))
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Log file setup
        log_dir = os.path.join(SCRIPT_DIR, "logs")
        os.makedirs(log_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_file_path = os.path.join(log_dir, f"xr_optimizer_{timestamp}.log")
        self.log_file = open(self.log_file_path, 'w', encoding='utf-8')

        # Context menu for treeview
        self.context_menu = tk.Menu(self.root, tearoff=0)
        self.context_menu.add_command(label="Set Decimation Value...", command=self.set_target_for_selected)
        self.context_menu.add_command(label="Reset to Global Default", command=self.reset_target_selected)
        self.context_menu.add_separator()
        self.context_menu.add_command(label="Toggle Merge All", command=self.toggle_merge_selected)
        self.context_menu.add_separator()
        self.context_menu.add_command(label="Select All", command=self.select_all)
        self.context_menu.add_command(label="Deselect All", command=self.deselect_all)

    def _on_decimate_mode_change(self, event=None):
        """Enable/disable fields based on active decimation mode."""
        mode = self.decimate_mode_var.get()
        self.target_entry.configure(state="normal" if mode == "target_tris" else "disabled")
        self.ratio_entry.configure(state="normal" if mode == "ratio" else "disabled")
        self.per_object_entry.configure(state="normal" if mode == "per_object_max" else "disabled")

    # ============================================================
    # FILE MANAGEMENT
    # ============================================================
    def add_files(self):
        initial_dir = self.settings.get("last_browse_dir", "")
        files = filedialog.askopenfilenames(
            title="Select 3D Models",
            initialdir=initial_dir,
            filetypes=[
                ("3D Models", "*.fbx *.obj *.glb *.gltf"),
                ("FBX", "*.fbx"),
                ("OBJ", "*.obj"),
                ("glTF/GLB", "*.glb *.gltf"),
                ("All files", "*.*"),
            ])

        if files:
            self.settings["last_browse_dir"] = os.path.dirname(files[0])
            save_settings(self.settings)
            for f in files:
                self._add_model(f)
            self._update_file_count()

    def add_folder(self):
        initial_dir = self.settings.get("last_browse_dir", "")
        folder = filedialog.askdirectory(title="Select Folder with Models",
                                          initialdir=initial_dir)
        if folder:
            self.settings["last_browse_dir"] = folder
            save_settings(self.settings)

            count = 0
            for root, dirs, files in os.walk(folder):
                for f in files:
                    ext = Path(f).suffix.lower()
                    if ext in SUPPORTED_FORMATS:
                        self._add_model(os.path.join(root, f))
                        count += 1

            self.log(f"Added {count} models from {folder}")
            self._update_file_count()

    def _add_model(self, filepath):
        # Check for duplicates
        for m in self.model_list:
            if m["path"] == filepath:
                return

        size_mb = os.path.getsize(filepath) / (1024 * 1024)
        display = self._get_global_display()

        model = {
            "path": filepath,
            "filename": os.path.basename(filepath),
            "size_mb": size_mb,
            "selected": True,
        }
        self.model_list.append(model)

        iid = self.tree.insert("", tk.END, values=(
            "☑" if model["selected"] else "☐",
            model["filename"],
            f"{size_mb:.1f}",
            display,
        ))
        model["iid"] = iid

    def remove_selected(self):
        selected = self.tree.selection()
        for iid in selected:
            self.tree.delete(iid)
            self.model_list = [m for m in self.model_list if m.get("iid") != iid]
        self._update_file_count()

    def clear_all(self):
        self.tree.delete(*self.tree.get_children())
        self.model_list.clear()
        self._update_file_count()

    def _update_file_count(self):
        total = len(self.model_list)
        selected = sum(1 for m in self.model_list if m["selected"])
        self.file_count_var.set(f"{selected}/{total} models selected")

    def toggle_selection(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        for m in self.model_list:
            if m.get("iid") == iid:
                m["selected"] = not m["selected"]
                self.tree.set(iid, "selected", "☑" if m["selected"] else "☐")
                break
        self._update_file_count()

    def show_context_menu(self, event):
        self.context_menu.post(event.x_root, event.y_root)

    def set_target_for_selected(self):
        selected_iids = self.tree.selection()
        if not selected_iids:
            return

        mode = self.decimate_mode_var.get()

        dialog = tk.Toplevel(self.root)
        dialog.title("Set Decimation Value")
        dialog.geometry("280x130")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        if mode == "target_tris":
            label_text = "Target tris (total):"
            default_val = self.target_var.get()
        elif mode == "ratio":
            label_text = "Ratio (%):"
            default_val = self.ratio_var.get()
        else:
            label_text = "Per-object max tris:"
            default_val = self.per_object_max_var.get()

        ttk.Label(dialog, text=f"Mode: {mode}").pack(pady=(10, 2))
        ttk.Label(dialog, text=label_text).pack(pady=(0, 5))
        var = tk.IntVar(value=default_val)
        entry = ttk.Entry(dialog, textvariable=var, width=15)
        entry.pack()
        entry.focus_set()
        entry.select_range(0, tk.END)

        def apply():
            val = var.get()
            display = f"{val:,}" if mode != "ratio" else f"{val}%"
            for iid in selected_iids:
                for m in self.model_list:
                    if m.get("iid") == iid:
                        m["decimate_value"] = val
                        m["decimate_mode"] = mode
                        self.tree.set(iid, "target", display)
            dialog.destroy()

        ttk.Button(dialog, text="Apply", command=apply).pack(pady=10)
        dialog.bind("<Return>", lambda e: apply())

    def toggle_merge_selected(self):
        """Toggle merge_all override for selected models."""
        for iid in self.tree.selection():
            for m in self.model_list:
                if m.get("iid") == iid:
                    current = m.get("merge_all", False)
                    m["merge_all"] = not current
                    # Visual indicator
                    name = m["filename"]
                    if not current:
                        name = "⊕ " + name.lstrip("⊕ ")
                    else:
                        name = name.lstrip("⊕ ")
                    self.tree.set(iid, "filename", name)

    def reset_target_selected(self):
        for iid in self.tree.selection():
            for m in self.model_list:
                if m.get("iid") == iid:
                    m.pop("decimate_value", None)
                    m.pop("decimate_mode", None)
                    m.pop("merge_all", None)
                    display = self._get_global_display()
                    self.tree.set(iid, "target", display)
                    self.tree.set(iid, "filename", m["filename"])

    def apply_global_target(self):
        display = self._get_global_display()
        for m in self.model_list:
            m.pop("decimate_value", None)
            m.pop("decimate_mode", None)
            self.tree.set(m["iid"], "target", display)

    def _get_global_display(self):
        mode = self.decimate_mode_var.get()
        if mode == "target_tris":
            return f"{self.target_var.get():,}"
        elif mode == "ratio":
            return f"{self.ratio_var.get()}%"
        else:
            return f"≤{self.per_object_max_var.get():,}/obj"

    def select_all(self):
        for m in self.model_list:
            m["selected"] = True
            self.tree.set(m["iid"], "selected", "☑")
        self._update_file_count()

    def deselect_all(self):
        for m in self.model_list:
            m["selected"] = False
            self.tree.set(m["iid"], "selected", "☐")
        self._update_file_count()

    # ============================================================
    # LOGGING
    # ============================================================
    def log(self, message):
        self.log_text.configure(state=tk.NORMAL)
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}\n"
        self.log_text.insert(tk.END, line)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)
        # Write to log file
        try:
            self.log_file.write(line)
            self.log_file.flush()
        except Exception:
            pass

    # ============================================================
    # OPTIMIZATION EXECUTION
    # ============================================================
    def run_optimization(self):
        # Validate
        blender_path = self.blender_var.get().strip()
        if not blender_path or not os.path.isfile(blender_path):
            messagebox.showerror("Error", "Blender executable not found. Set the correct path.")
            return

        if not os.path.isfile(BLENDER_SCRIPT):
            messagebox.showerror("Error",
                f"Blender pipeline script not found:\n{BLENDER_SCRIPT}\n\n"
                "Place xr_optimizer_blender.py next to this file.")
            return

        selected_models = [m for m in self.model_list if m["selected"]]
        if not selected_models:
            messagebox.showwarning("Warning", "No models selected.")
            return

        # Build config JSON
        mode = self.decimate_mode_var.get()
        
        # Global decimation settings based on mode
        global_decimate = {}
        if mode == "target_tris":
            global_decimate["target_tris"] = self.target_var.get()
        elif mode == "ratio":
            global_decimate["ratio"] = self.ratio_var.get() / 100.0
        elif mode == "per_object_max":
            global_decimate["per_object_max"] = self.per_object_max_var.get()

        config = {
            "global_settings": {
                **global_decimate,
                "min_tris_skip": self.min_skip_var.get(),
                "backup": self.backup_var.get(),
                "pipeline": {
                    "clean_topology": self.pipe_vars["clean_topology"].get(),
                    "remove_small_parts": self.pipe_vars["remove_small_parts"].get(),
                    "remove_small_parts_threshold": self.small_parts_var.get() / 100.0,
                    "merge_all": self.pipe_vars["merge_all"].get(),
                    "merge_by_material": self.pipe_vars["merge_by_material"].get(),
                    "decimate": self.pipe_vars["decimate"].get(),
                    "auto_smooth": self.pipe_vars["auto_smooth"].get(),
                    "auto_smooth_angle": self.smooth_angle_var.get(),
                    "texture_downscale": self.pipe_vars["texture_downscale"].get(),
                    "texture_max_size": self.tex_size_var.get(),
                    "bake_anim": self.pipe_vars["bake_anim"].get(),
                }
            },
            "models": []
        }
        
        # Build per-model entries with overrides
        for m in selected_models:
            entry = {"path": m["path"]}
            
            # Per-model decimation override
            if "decimate_value" in m and "decimate_mode" in m:
                m_mode = m["decimate_mode"]
                m_val = m["decimate_value"]
                if m_mode == "target_tris":
                    entry["target_tris"] = m_val
                elif m_mode == "ratio":
                    entry["ratio"] = m_val / 100.0
                elif m_mode == "per_object_max":
                    entry["per_object_max"] = m_val
            
            # Per-model merge_all override
            if m.get("merge_all"):
                entry["pipeline"] = {"merge_all": True}
            
            config["models"].append(entry)

        # Save config to temp file
        config_path = os.path.join(SCRIPT_DIR, "xr_optimizer_job.json")
        with open(config_path, 'w') as f:
            json.dump(config, f, indent=2)

        # Save settings for next session
        self.settings["blender_path"] = blender_path
        self.settings["target_tris"] = self.target_var.get()
        self.settings["min_tris_skip"] = self.min_skip_var.get()
        self.settings["backup"] = self.backup_var.get()
        self.settings["decimate_mode"] = self.decimate_mode_var.get()
        self.settings["ratio_percent"] = self.ratio_var.get()
        self.settings["per_object_max"] = self.per_object_max_var.get()
        self.settings["pipeline"] = config["global_settings"]["pipeline"]
        save_settings(self.settings)

        # Update UI state
        self.is_running = True
        self.run_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.progress_var.set(0)
        self.log(f"Starting optimization of {len(selected_models)} models...")

        # Launch Blender in background thread
        cmd = [
            blender_path,
            "--background",
            "--python", BLENDER_SCRIPT,
            "--",
            "--config", config_path,
        ]

        self.log(f"Command: {' '.join(cmd)}")

        thread = threading.Thread(target=self._run_blender, args=(cmd,), daemon=True)
        thread.start()

    def _run_blender(self, cmd):
        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )

            for line in self.process.stdout:
                line = line.strip()
                if not line:
                    continue

                # Parse progress messages
                if line.startswith("PROGRESS:"):
                    self._parse_progress(line)
                elif line.startswith("RESULT:"):
                    self._parse_result(line)
                else:
                    # Regular log output
                    self.root.after(0, self.log, line)

            self.process.wait()
            exit_code = self.process.returncode

            if exit_code == 0:
                self.root.after(0, self._on_complete, "Optimization complete!")
            else:
                self.root.after(0, self._on_complete, f"Blender exited with code {exit_code}")

        except Exception as e:
            self.root.after(0, self._on_complete, f"Error: {e}")

    def _parse_progress(self, line):
        # Format: PROGRESS:pct|current/total|model_name|step
        try:
            parts = line.replace("PROGRESS:", "").split("|")
            pct = int(parts[0])
            progress_text = parts[1]
            model = parts[2] if len(parts) > 2 else ""
            step = parts[3] if len(parts) > 3 else ""

            status = f"{progress_text} — {model}"
            if step:
                status += f" [{step}]"

            self.root.after(0, self._update_progress, pct, status)
        except Exception:
            pass

    def _parse_result(self, line):
        # Format: RESULT:path|status|orig_tris|final_tris|time|details
        try:
            parts = line.replace("RESULT:", "").split("|")
            path = parts[0]
            status = parts[1]
            orig = int(parts[2])
            final = int(parts[3])
            time_s = parts[4]

            filename = os.path.basename(path)
            if status == "OK":
                reduction = (1 - final / max(orig, 1)) * 100
                msg = f"✓ {filename}: {orig:,} → {final:,} tris ({reduction:.0f}% reduction) [{time_s}s]"
            else:
                msg = f"✗ {filename}: {status}"

            self.root.after(0, self.log, msg)
        except Exception:
            pass

    def _update_progress(self, pct, status):
        self.progress_var.set(pct)
        self.status_var.set(status)

    def _on_complete(self, message):
        self.is_running = False
        self.process = None
        self.run_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        self.progress_var.set(100)
        self.status_var.set(message)
        self.log(message)
        self.log(f"Log saved to: {self.log_file_path}")

    def stop_optimization(self):
        if self.process:
            self.process.terminate()
            self.log("Optimization stopped by user")
            self._on_complete("Stopped")

    def browse_blender(self):
        path = filedialog.askopenfilename(
            title="Select Blender Executable",
            filetypes=[("Blender", "blender.exe"), ("All", "*.*")])
        if path:
            self.blender_var.set(path)
            self.blender_status.configure(text="✓ Set")


# ============================================================
# ENTRY POINT
# ============================================================
def main():
    root = tk.Tk()
    app = XROptimizerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
