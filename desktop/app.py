"""PDF Merger Pro - desktop version (Windows/Mac/Linux)."""
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pdfcore

SETTINGS = os.path.join(os.path.expanduser("~"), ".pdfmergerpro.json")


def load_settings():
    try:
        with open(SETTINGS, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def open_file(path):
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PDF Merger Pro")
        self.geometry("760x640")
        self.minsize(680, 600)
        st = load_settings()
        self.q = queue.Queue()
        self.busy = False
        self.last_out = None
        self.mode = tk.StringVar(value=st.get("mode", "merge"))
        self.level = tk.StringVar(value=st.get("level", "Medium"))
        self.numbers = tk.BooleanVar(value=bool(st.get("numbers", False)))
        self.blank = tk.BooleanVar(value=bool(st.get("blank", True)))
        for v in (self.mode, self.level, self.numbers, self.blank):
            v.trace_add("write", self.persist)
        self.build_ui()
        self.refresh_level_state()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll)

    # ---------- UI ----------
    def build_ui(self):
        pad = {"padx": 12, "pady": 6}
        ttk.Label(self, text="PDF Merger Pro", font=("Segoe UI", 20, "bold")).pack(anchor="w", **pad)
        ttk.Label(self, text="Merge many PDFs, add blank pages for double-side printing, clean scan ink.").pack(anchor="w", padx=12)

        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, **pad)
        self.listbox = tk.Listbox(mid, selectmode=tk.EXTENDED, activestyle="none")
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        btns = ttk.Frame(mid)
        btns.pack(side="left", fill="y", padx=(10, 0))
        self.btn_widgets = []
        for text, cmd in (("+ Add PDFs", self.add_files), ("Move Up", self.move_up),
                          ("Move Down", self.move_down), ("Remove", self.remove_sel), ("Clear all", self.clear_all)):
            b = ttk.Button(btns, text=text, command=cmd, width=14)
            b.pack(pady=3)
            self.btn_widgets.append(b)
        self.count_lbl = ttk.Label(self, text="0 files selected")
        self.count_lbl.pack(anchor="w", padx=12)

        opt = ttk.LabelFrame(self, text="Options")
        opt.pack(fill="x", **pad)
        r1 = ttk.Frame(opt)
        r1.pack(fill="x", padx=8, pady=4)
        ttk.Radiobutton(r1, text="Merge PDF", variable=self.mode, value="merge",
                        command=self.refresh_level_state).pack(side="left")
        ttk.Radiobutton(r1, text="Merge PDF with Carbon Black", variable=self.mode, value="carbon",
                        command=self.refresh_level_state).pack(side="left", padx=16)
        ttk.Label(r1, text="Cleaning:").pack(side="left", padx=(16, 4))
        self.level_box = ttk.Combobox(r1, textvariable=self.level, values=list(pdfcore.LEVELS), width=9, state="readonly")
        self.level_box.pack(side="left")
        ttk.Checkbutton(opt, text="Add a blank page at the end of PDFs with an odd number of pages",
                        variable=self.blank).pack(anchor="w", padx=8, pady=2)
        ttk.Checkbutton(opt, text="Add page numbers (top right of every page)",
                        variable=self.numbers).pack(anchor="w", padx=8, pady=2)

        self.merge_btn = ttk.Button(self, text="Merge & Save", command=self.start)
        self.merge_btn.pack(fill="x", padx=12, pady=(8, 4), ipady=8)
        self.progress = ttk.Progressbar(self, maximum=100)
        self.progress.pack(fill="x", padx=12, pady=4)
        self.status = ttk.Label(self, text="Add PDFs to begin.", wraplength=700)
        self.status.pack(anchor="w", padx=12)
        self.open_btn = ttk.Button(self, text="Open PDF", command=self.open_result)
        ttk.Label(self, text="Your files are processed on this computer only. Nothing is uploaded.",
                  foreground="#555").pack(side="bottom", anchor="w", padx=12, pady=6)

    def refresh_level_state(self):
        self.level_box.configure(state="readonly" if self.mode.get() == "carbon" else "disabled")

    def persist(self, *_):
        try:
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump({"mode": self.mode.get(), "level": self.level.get(),
                           "numbers": self.numbers.get(), "blank": self.blank.get()}, f)
        except Exception:
            pass

    def on_close(self):
        self.persist()
        self.destroy()

    # ---------- file list ----------
    files = property(lambda self: list(self.listbox.get(0, tk.END)))

    def update_count(self):
        n = self.listbox.size()
        self.count_lbl.configure(text=f"{n} file{'s' if n != 1 else ''} selected")

    def add_files(self):
        paths = filedialog.askopenfilenames(title="Select PDF files", filetypes=[("PDF files", "*.pdf")])
        for p in paths:
            self.listbox.insert(tk.END, p)
        self.update_count()

    def move_up(self):
        for i in self.listbox.curselection():
            if i == 0:
                return
        for i in self.listbox.curselection():
            t = self.listbox.get(i)
            self.listbox.delete(i)
            self.listbox.insert(i - 1, t)
            self.listbox.selection_set(i - 1)

    def move_down(self):
        sel = list(self.listbox.curselection())
        if sel and sel[-1] >= self.listbox.size() - 1:
            return
        for i in reversed(sel):
            t = self.listbox.get(i)
            self.listbox.delete(i)
            self.listbox.insert(i + 1, t)
            self.listbox.selection_set(i + 1)

    def remove_sel(self):
        for i in reversed(self.listbox.curselection()):
            self.listbox.delete(i)
        self.update_count()

    def clear_all(self):
        self.listbox.delete(0, tk.END)
        self.update_count()

    # ---------- merge ----------
    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.merge_btn.configure(state=state)
        for b in self.btn_widgets:
            b.configure(state=state)

    def start(self):
        files = self.files
        if not files:
            messagebox.showinfo("PDF Merger Pro", "Please add at least one PDF first.")
            return
        out = filedialog.asksaveasfilename(title="Save merged PDF", defaultextension=".pdf",
                                           initialfile="merged.pdf", filetypes=[("PDF files", "*.pdf")])
        if not out:
            return
        if out in files:
            messagebox.showerror("PDF Merger Pro", "Please choose a different file name than the input files.")
            return
        carbon = self.mode.get() == "carbon"
        level = self.level.get() if carbon else None
        blank, numbers = self.blank.get(), self.numbers.get()
        self.open_btn.pack_forget()
        self.progress["value"] = 0
        self.status.configure(text="Processing...")
        self.set_busy(True)

        def worker():
            try:
                notes = pdfcore.build(files, out, level, blank, numbers, lambda f: self.q.put(("p", f)))
                self.q.put(("done", (out, notes)))
            except pdfcore.PdfError as e:
                self.q.put(("err", str(e)))
            except Exception as e:  # noqa
                self.q.put(("err", f"{type(e).__name__}: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "p":
                    self.progress["value"] = val * 100
                elif kind == "done":
                    path, notes = val
                    self.last_out = path
                    self.progress["value"] = 100
                    msg = f"Saved successfully ✓\n{path}"
                    if notes:
                        msg += "\nNote: some damaged PDFs were fixed automatically: " + ", ".join(notes)
                    self.status.configure(text=msg)
                    self.open_btn.pack(anchor="w", padx=12, pady=6)
                    self.set_busy(False)
                elif kind == "err":
                    self.status.configure(text=f"Error: {val}")
                    self.set_busy(False)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def open_result(self):
        if self.last_out and os.path.exists(self.last_out):
            open_file(self.last_out)


if __name__ == "__main__":
    App().mainloop()
