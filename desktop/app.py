"""PDF Merger Pro - desktop version. Same login and wallet as the Android app."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import qrcode
from PIL import ImageTk

import backend
import fbconfig
import pdfcore
from appversion import VERSION

SETTINGS = os.path.join(os.path.expanduser("~"), ".pdfmergerpro.json")
SEEN_FILE = os.path.join(os.path.expanduser("~"), ".pdfmergerpro_seen.json")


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


def load_seen():
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_seen(d):
    try:
        with open(SEEN_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass


def beep():
    try:
        import winsound
        winsound.MessageBeep()
    except Exception:
        pass


def direct_link(url):
    """Turn a Google Drive share link into a direct download link."""
    import re
    m = re.search(r"/file/d/([^/?]+)", url) or re.search(r"[?&]id=([^&]+)", url)
    if "drive.google.com" in url and m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    return url


def fmt_time(ms):
    try:
        return time.strftime("%d %b %Y, %I:%M %p", time.localtime(int(ms) / 1000)) if ms else ""
    except Exception:
        return ""


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PDF Merger Pro")
        self.geometry("800x720")
        self.minsize(720, 660)
        st = load_settings()
        self.q = queue.Queue()
        self.busy = False
        self.last_out = None
        self.s = backend.Session()
        self.mode = tk.StringVar(value=st.get("mode", "merge"))
        self.level = tk.StringVar(value=st.get("level", "Medium"))
        self.numbers = tk.BooleanVar(value=bool(st.get("numbers", False)))
        self.blank = tk.BooleanVar(value=bool(st.get("blank", True)))
        for v in (self.mode, self.level, self.numbers, self.blank):
            v.trace_add("write", self.persist)
        self.login_frame = ttk.Frame(self)
        self.main_frame = ttk.Frame(self)
        self.update_frame = ttk.Frame(self)
        self.notify_busy = False
        self.update_checked = False
        self.build_login()
        self.build_main()
        self.refresh_level_state()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll)
        self.after(60000, self.notify_tick)
        self.show_login()
        if not backend.configured():
            self.login_msg.configure(text="Setup required: paste your Firebase Web API Key in fbconfig.py and rebuild.")
        else:
            self.login_msg.configure(text="Checking saved login...", foreground="#555")
            self.run_async(self.s.try_resume, self.after_resume, lambda e: self.after_resume(False))

    # ---------- helpers ----------
    def run_async(self, fn, ok=None, err=None):
        def w():
            try:
                r = fn()
            except Exception as e:  # noqa
                if err:
                    self.q.put(("cb", lambda e=e: err(e)))
                return
            if ok:
                self.q.put(("cb", lambda r=r: ok(r)))
        threading.Thread(target=w, daemon=True).start()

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

    # ---------- login ----------
    def build_login(self):
        box = ttk.Frame(self.login_frame)
        box.place(relx=0.5, rely=0.45, anchor="center")
        ttk.Label(box, text="PDF Merger Pro", font=("Segoe UI", 24, "bold")).pack(pady=(0, 4))
        ttk.Label(box, text="Login with the same email and password as the mobile app.").pack(pady=(0, 14))
        ttk.Label(box, text="Email (User ID)").pack(anchor="w")
        self.email_var = tk.StringVar()
        ttk.Entry(box, textvariable=self.email_var, width=42).pack(pady=(0, 8))
        ttk.Label(box, text="Password").pack(anchor="w")
        self.pw_var = tk.StringVar()
        pw = ttk.Entry(box, textvariable=self.pw_var, show="*", width=42)
        pw.pack(pady=(0, 12))
        pw.bind("<Return>", lambda e: self.do_login())
        self.login_btn = ttk.Button(box, text="Login", command=self.do_login)
        self.login_btn.pack(fill="x", ipady=5)
        row = ttk.Frame(box)
        row.pack(fill="x", pady=8)
        self.signup_btn = ttk.Button(row, text="Create new account", command=self.do_signup)
        self.signup_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.forgot_btn = ttk.Button(row, text="Forgot password?", command=self.do_forgot)
        self.forgot_btn.pack(side="left", expand=True, fill="x", padx=(4, 0))
        self.login_msg = ttk.Label(box, text="", wraplength=360, foreground="#b00020")
        self.login_msg.pack(pady=6)

    def show_login(self):
        self.main_frame.pack_forget()
        self.update_frame.pack_forget()
        self.login_frame.pack(fill="both", expand=True)

    def show_main(self):
        self.login_frame.pack_forget()
        self.main_frame.pack(fill="both", expand=True)
        self.pw_var.set("")
        self.user_lbl.configure(text=self.s.email)
        if self.s.is_admin():
            self.admin_btn.pack(side="right", padx=2)
        else:
            self.admin_btn.pack_forget()
        self.refresh_wallet()
        self.notify_now()
        if not self.update_checked:
            self.update_checked = True
            self.run_async(self.s.desktop_update, self.on_update_info, lambda e: None)

    # ---------- update + notifications ----------
    def on_update_info(self, info):
        if not info or not info.get("url") or int(info.get("version", 0)) <= VERSION:
            return
        if info.get("mandatory") and not self.s.is_admin():
            self.show_update_block(info)
            return
        text = (info.get("message") or "A new version of PDF Merger Pro is available.") + "\n\nOpen the download page now?"
        if messagebox.askyesno("Update available", text):
            webbrowser.open(direct_link(info["url"]))

    def show_update_block(self, info):
        self.main_frame.pack_forget()
        for w in self.update_frame.winfo_children():
            w.destroy()
        box = ttk.Frame(self.update_frame)
        box.place(relx=0.5, rely=0.45, anchor="center")
        ttk.Label(box, text="Update required", font=("Segoe UI", 22, "bold")).pack(pady=6)
        ttk.Label(box, text=info.get("message") or "A new version is available. Please update to continue.",
                  wraplength=420, justify="center").pack(pady=6)
        ttk.Button(box, text="Download update", command=lambda: webbrowser.open(direct_link(info["url"]))
                   ).pack(fill="x", ipady=6, pady=6)
        ttk.Label(box, text="Close this app, then run the new PDFMergerPro.exe you downloaded.",
                  foreground="#555").pack(pady=4)
        ttk.Button(box, text="Logout", command=self.logout).pack(pady=6)
        self.update_frame.pack(fill="both", expand=True)

    def notify_tick(self):
        if self.s.uid and self.main_frame.winfo_ismapped():
            self.notify_now()
        self.after(60000, self.notify_tick)

    def notify_now(self):
        if self.notify_busy or not self.s.uid:
            return
        self.notify_busy = True
        all_seen = load_seen()
        mine = all_seen.setdefault(self.s.email.lower(), {})

        def done(ev):
            self.notify_busy = False
            save_seen(all_seen)
            self.show_events(ev)

        def failed(e):
            self.notify_busy = False

        self.run_async(lambda: self.s.check_events(mine), done, failed)

    def popup_window(self, title, size):
        win = tk.Toplevel(self)
        win.title(title)
        win.geometry(size)
        win.attributes("-topmost", True)
        win.lift()
        return win

    def show_events(self, events):
        reqs = [e["row"] for e in events if e["type"] == "request"]
        results = [e["row"] for e in events if e["type"] == "result"]
        if reqs:
            beep()
            if len(reqs) <= 3:
                for r in reqs:
                    self.popup_request(r)
            else:
                self.popup_info("New recharge requests", f"{len(reqs)} new recharge requests are waiting.\nOpen Admin to approve or reject them.")
        for r in results:
            beep()
            if r["status"] == "approved":
                self.popup_info("Recharge approved ✓", f"₹{r['amount']} has been added to your wallet.")
            else:
                self.popup_info("Recharge rejected", f"Your ₹{r['amount']} request (UTR {r['utr']}) was rejected.\nPlease contact support.")
        if results:
            self.refresh_wallet()

    def popup_info(self, title, text):
        win = self.popup_window(title, "380x170")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=title, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(f, text=text, wraplength=340, justify="left").pack(anchor="w", pady=8)
        ttk.Button(f, text="OK", command=win.destroy).pack(anchor="e")

    def popup_request(self, row):
        win = self.popup_window("New recharge request", "400x220")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="📩 New recharge request", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(f, text=f"{row['email']}\n₹{row['amount']}    UTR {row['utr']}", justify="left").pack(anchor="w", pady=8)
        status = tk.StringVar()
        bar = ttk.Frame(f)
        bar.pack(anchor="w")
        buttons = []

        def decide(approve):
            for b in buttons:
                b.configure(state="disabled")
            status.set("Please wait...")

            def ok(_):
                status.set("Approved ✓" if approve else "Rejected")
                win.after(1500, win.destroy)

            def err(e):
                status.set(f"Error: {e}")
                for b in buttons:
                    b.configure(state="normal")

            self.run_async(lambda: self.s.decide(row, approve), ok, err)

        for text, flag in (("Approve", True), ("Reject", False)):
            b = ttk.Button(bar, text=text, command=lambda flag=flag: decide(flag))
            b.pack(side="left", padx=(0, 6))
            buttons.append(b)
        ttk.Label(f, textvariable=status, foreground="#1b5e20", wraplength=360).pack(anchor="w", pady=8)
        ttk.Label(f, text="Tap Approve only after matching the UTR in your bank/UPI app.", foreground="#555",
                  wraplength=360).pack(anchor="w")

    def after_resume(self, ok):
        if ok:
            self.show_main()
        else:
            self.login_msg.configure(text="", foreground="#b00020")

    def set_login_busy(self, busy):
        st = "disabled" if busy else "normal"
        for b in (self.login_btn, self.signup_btn, self.forgot_btn):
            b.configure(state=st)

    def _auth(self, fn):
        if not backend.configured():
            self.login_msg.configure(text="Setup required: paste your Firebase Web API Key in fbconfig.py.")
            return
        self.login_msg.configure(text="Please wait...", foreground="#555")
        self.set_login_busy(True)

        def ok(_):
            self.set_login_busy(False)
            self.login_msg.configure(text="")
            self.show_main()

        def err(e):
            self.set_login_busy(False)
            self.login_msg.configure(text=str(e), foreground="#b00020")

        self.run_async(fn, ok, err)

    def do_login(self):
        email, pw = self.email_var.get(), self.pw_var.get()
        if not email.strip() or not pw:
            self.login_msg.configure(text="Enter your email and password.", foreground="#b00020")
            return
        self._auth(lambda: self.s.sign_in(email, pw))

    def do_signup(self):
        email, pw = self.email_var.get(), self.pw_var.get()
        if not email.strip() or not pw:
            self.login_msg.configure(text="Enter an email and a password for the new account.", foreground="#b00020")
            return
        if len(pw) < 6:
            self.login_msg.configure(text="Password must be at least 6 characters.", foreground="#b00020")
            return
        self._auth(lambda: self.s.sign_up(email, pw))

    def do_forgot(self):
        email = self.email_var.get()
        if not email.strip():
            self.login_msg.configure(text="Type your email above first.", foreground="#b00020")
            return
        self.login_msg.configure(text="Please wait...", foreground="#555")
        self.run_async(lambda: self.s.reset_password(email),
                       lambda _: self.login_msg.configure(
                           text="Password reset link sent to your email. Please check your spam folder too.",
                           foreground="#1b5e20"),
                       lambda e: self.login_msg.configure(text=str(e), foreground="#b00020"))

    def logout(self):
        self.s.sign_out()
        self.email_var.set("")
        self.set_notice("")
        self.show_login()
        self.login_msg.configure(text="")

    # ---------- main screen ----------
    def build_main(self):
        mf = self.main_frame
        pad = {"padx": 12, "pady": 6}
        self.top_bar = ttk.Frame(mf)
        self.top_bar.pack(fill="x", padx=12, pady=(10, 0))
        left = ttk.Frame(self.top_bar)
        left.pack(side="left")
        self.wallet_lbl = ttk.Label(left, text="Wallet: -", font=("Segoe UI", 13, "bold"))
        self.wallet_lbl.pack(anchor="w")
        self.user_lbl = ttk.Label(left, text="", foreground="#555")
        self.user_lbl.pack(anchor="w")
        ttk.Button(self.top_bar, text="Logout", command=self.logout).pack(side="right", padx=2)
        ttk.Button(self.top_bar, text="Support", command=self.open_support).pack(side="right", padx=2)
        ttk.Button(self.top_bar, text="History", command=self.open_history).pack(side="right", padx=2)
        ttk.Button(self.top_bar, text="Recharge", command=self.open_recharge).pack(side="right", padx=2)
        ttk.Button(self.top_bar, text="↻", width=3, command=self.refresh_wallet).pack(side="right", padx=2)
        self.admin_btn = ttk.Button(self.top_bar, text="Admin", command=self.open_admin)

        self.notice_frame = tk.Frame(mf, background="#fff3cd", highlightbackground="#e0c97a", highlightthickness=1)
        self.notice_lbl = tk.Label(self.notice_frame, text="", background="#fff3cd", justify="left",
                                   wraplength=720, anchor="w")
        self.notice_lbl.pack(fill="x", padx=10, pady=8)

        ttk.Label(mf, text="PDF Merger Pro", font=("Segoe UI", 20, "bold")).pack(anchor="w", **pad)
        ttk.Label(mf, text="Merge many PDFs, add blank pages for double-side printing, clean scan ink. "
                           "₹1 is deducted from your wallet for each merge.").pack(anchor="w", padx=12)

        mid = ttk.Frame(mf)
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
        self.count_lbl = ttk.Label(mf, text="0 files selected")
        self.count_lbl.pack(anchor="w", padx=12)

        opt = ttk.LabelFrame(mf, text="Options")
        opt.pack(fill="x", **pad)
        r1 = ttk.Frame(opt)
        r1.pack(fill="x", padx=8, pady=4)
        ttk.Radiobutton(r1, text="Merge PDF", variable=self.mode, value="merge",
                        command=self.refresh_level_state).pack(side="left")
        ttk.Radiobutton(r1, text="Merge PDF with Carbon Black", variable=self.mode, value="carbon",
                        command=self.refresh_level_state).pack(side="left", padx=16)
        ttk.Label(r1, text="Cleaning:").pack(side="left", padx=(16, 4))
        self.level_box = ttk.Combobox(r1, textvariable=self.level, values=list(pdfcore.LEVELS), width=9,
                                      state="readonly")
        self.level_box.pack(side="left")
        ttk.Checkbutton(opt, text="Add a blank page at the end of PDFs with an odd number of pages",
                        variable=self.blank).pack(anchor="w", padx=8, pady=2)
        ttk.Checkbutton(opt, text="Add page numbers (top right of every page)",
                        variable=self.numbers).pack(anchor="w", padx=8, pady=2)

        self.merge_btn = ttk.Button(mf, text="Merge & Save (₹1)", command=self.start)
        self.merge_btn.pack(fill="x", padx=12, pady=(8, 4), ipady=8)
        self.progress = ttk.Progressbar(mf, maximum=100)
        self.progress.pack(fill="x", padx=12, pady=4)
        self.status = ttk.Label(mf, text="Add PDFs to begin.", wraplength=740)
        self.status.pack(anchor="w", padx=12)
        self.open_btn = ttk.Button(mf, text="Open PDF", command=self.open_result)
        ttk.Label(mf, text="Your files are processed on this computer only. Nothing is uploaded.",
                  foreground="#555").pack(side="bottom", anchor="w", padx=12, pady=6)

    def refresh_level_state(self):
        self.level_box.configure(state="readonly" if self.mode.get() == "carbon" else "disabled")

    def set_notice(self, text):
        text = (text or "").strip()
        if text:
            self.notice_lbl.configure(text="📢 " + text)
            self.notice_frame.pack(fill="x", padx=12, pady=(8, 0), after=self.top_bar)
        else:
            self.notice_frame.pack_forget()

    def refresh_wallet(self):
        self.run_async(self.s.balance, lambda b: self.wallet_lbl.configure(text=f"Wallet: ₹{b}"),
                       lambda e: self.wallet_lbl.configure(text="Wallet: -"))
        self.run_async(self.s.notice, self.set_notice, lambda e: None)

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
        sel = list(self.listbox.curselection())
        if not sel or sel[0] == 0:
            return
        for i in sel:
            t = self.listbox.get(i)
            self.listbox.delete(i)
            self.listbox.insert(i - 1, t)
            self.listbox.selection_set(i - 1)

    def move_down(self):
        sel = list(self.listbox.curselection())
        if not sel or sel[-1] >= self.listbox.size() - 1:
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
        if os.path.normcase(out) in [os.path.normcase(f) for f in files]:
            messagebox.showerror("PDF Merger Pro", "Please choose a different file name than the input files.")
            return
        carbon = self.mode.get() == "carbon"
        level = self.level.get() if carbon else None
        blank, numbers = self.blank.get(), self.numbers.get()
        note = "Merge PDF with Carbon Black" if carbon else "Merge PDF"
        self.open_btn.pack_forget()
        self.progress["value"] = 0
        self.status.configure(text="Checking wallet...")
        self.set_busy(True)

        def worker():
            try:
                if self.s.balance() < 1:
                    raise backend.ApiError("Insufficient balance. Please recharge your wallet first.")
                self.q.put(("status", "Processing..."))
                notes = pdfcore.build(files, out, level, blank, numbers, lambda f: self.q.put(("p", f)))
                charge_err = ""
                try:
                    self.s.charge(note)  # Rs 1 is deducted only after a successful merge
                except Exception as e:  # noqa
                    charge_err = str(e)
                self.q.put(("done", (out, notes, charge_err)))
            except (pdfcore.PdfError, backend.ApiError) as e:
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
                elif kind == "status":
                    self.status.configure(text=val)
                elif kind == "cb":
                    val()
                elif kind == "done":
                    path, notes, charge_err = val
                    self.last_out = path
                    self.progress["value"] = 100
                    msg = f"Saved successfully ✓ (₹1 deducted from wallet)\n{path}"
                    if charge_err:
                        msg = f"Saved successfully ✓\n{path}\nBut ₹1 could not be deducted: {charge_err}"
                    if notes:
                        msg += "\nNote: some damaged PDFs were fixed automatically: " + ", ".join(notes)
                    self.status.configure(text=msg)
                    self.open_btn.pack(anchor="w", padx=12, pady=6)
                    self.set_busy(False)
                    self.refresh_wallet()
                elif kind == "err":
                    self.status.configure(text=f"Error: {val}")
                    self.set_busy(False)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def open_result(self):
        if self.last_out and os.path.exists(self.last_out):
            open_file(self.last_out)

    # ---------- dialogs ----------
    def new_window(self, title, size):
        win = tk.Toplevel(self)
        win.title(title)
        win.geometry(size)
        win.transient(self)
        return win

    def open_recharge(self):
        win = self.new_window("Wallet recharge", "470x720")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        amount, utr, msg = tk.StringVar(), tk.StringVar(), tk.StringVar()
        upi = {"id": fbconfig.UPI_ID}
        ttk.Label(f, text="1. Choose amount (minimum ₹1)").pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=4)
        for v in (10, 20, 50, 100):
            ttk.Button(row, text=f"₹{v}", width=6, command=lambda v=v: amount.set(str(v))).pack(side="left", padx=2)
        ttk.Entry(f, textvariable=amount, width=14).pack(anchor="w")
        ttk.Label(f, text="2. Pay using UPI").pack(anchor="w", pady=(12, 0))
        upi_lbl = ttk.Label(f, text=f"UPI ID: {upi['id']}", font=("Segoe UI", 11, "bold"))
        upi_lbl.pack(anchor="w", pady=2)
        qr_lbl = ttk.Label(f)

        def copy_id():
            self.clipboard_clear()
            self.clipboard_append(upi["id"])
            msg.set("UPI ID copied")

        def show_qr():
            a = amount.get().strip()
            if not a.isdigit() or int(a) < 1:
                msg.set("Enter the amount first")
                return
            uri = (f"upi://pay?pa={urllib.parse.quote(upi['id'], safe='@')}"
                   f"&pn={urllib.parse.quote(fbconfig.PAYEE_NAME)}&am={a}&cu=INR&tn=Wallet+recharge")
            img = qrcode.make(uri).get_image().convert("RGB").resize((230, 230))
            photo = ImageTk.PhotoImage(img)
            qr_lbl.configure(image=photo)
            qr_lbl.image = photo
            msg.set("Scan the QR with GPay, PhonePe, Paytm or any UPI app.")

        brow = ttk.Frame(f)
        brow.pack(anchor="w", pady=4)
        ttk.Button(brow, text="Copy UPI ID", command=copy_id).pack(side="left", padx=(0, 6))
        ttk.Button(brow, text="Show QR code", command=show_qr).pack(side="left")
        qr_lbl.pack(pady=6)
        ttk.Label(f, text="3. After paying, enter the 12-digit UTR / Transaction ID").pack(anchor="w", pady=(8, 0))

        def only_digits(*_):
            d = "".join(c for c in utr.get() if c.isdigit())[:12]
            if d != utr.get():
                utr.set(d)

        utr.trace_add("write", only_digits)
        ttk.Entry(f, textvariable=utr, width=22).pack(anchor="w", pady=4)
        submit = ttk.Button(f, text="Submit request")

        def send():
            a = amount.get().strip()
            if not a.isdigit() or int(a) < 1:
                msg.set("Enter at least ₹1")
                return
            if len(utr.get()) != 12:
                msg.set("UTR must be 12 digits")
                return
            submit.configure(state="disabled")
            msg.set("Sending...")
            self.run_async(lambda: self.s.request_topup(int(a), utr.get()),
                           lambda _: msg.set("Request sent ✓ Your balance will be added once the admin approves it."),
                           lambda e: (msg.set(str(e)), submit.configure(state="normal")))

        submit.configure(command=send)
        submit.pack(anchor="w", pady=6)
        ttk.Label(f, textvariable=msg, wraplength=420, foreground="#1b5e20").pack(anchor="w", pady=6)

        def got_upi(u):
            upi["id"] = u
            upi_lbl.configure(text=f"UPI ID: {u}")

        self.run_async(self.s.upi, got_upi, lambda e: None)

    def open_history(self):
        win = self.new_window("Wallet history", "720x620")
        f = ttk.Frame(win, padding=10)
        f.pack(fill="both", expand=True)
        msg = tk.StringVar(value="Loading...")
        ttk.Label(f, text="Recharge requests", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        t1 = ttk.Treeview(f, columns=("date", "amount", "utr", "status"), show="headings", height=6)
        for c, t, w in (("date", "Date", 170), ("amount", "Amount", 80), ("utr", "UTR", 160), ("status", "Status", 100)):
            t1.heading(c, text=t)
            t1.column(c, width=w)
        t1.pack(fill="x", pady=(2, 10))
        ttk.Label(f, text="Transactions", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        t2 = ttk.Treeview(f, columns=("date", "note", "amount"), show="headings", height=12)
        for c, t, w in (("date", "Date", 170), ("note", "Description", 330), ("amount", "Amount", 90)):
            t2.heading(c, text=t)
            t2.column(c, width=w)
        t2.pack(fill="both", expand=True, pady=2)
        ttk.Label(f, textvariable=msg).pack(anchor="w")

        def fill(res):
            reqs, txns = res
            for r in reqs:
                t1.insert("", "end", values=(fmt_time(r["at"]), f"₹{r['amount']}", r["utr"], r["status"].capitalize()))
            for t in txns:
                amt = f"+₹{t['amount']}" if t["amount"] > 0 else f"-₹{-t['amount']}"
                t2.insert("", "end", values=(fmt_time(t["at"]), t["note"], amt))
            msg.set("" if (reqs or txns) else "No transactions yet")

        self.run_async(lambda: (self.s.my_topups(), self.s.history()), fill, lambda e: msg.set(f"Error: {e}"))

    def open_support(self):
        win = self.new_window("Support", "420x300")
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Support", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        body = ttk.Frame(f)
        body.pack(fill="both", expand=True, pady=8)
        ttk.Label(body, text="Loading...").pack(anchor="w")

        def show(d):
            for w in body.winfo_children():
                w.destroy()
            if not any(d.values()):
                ttk.Label(body, text="Support details are not available yet.").pack(anchor="w")
            if d["phone"]:
                ttk.Label(body, text=f"Call: {d['phone']}", font=("Segoe UI", 11)).pack(anchor="w", pady=4)
            if d["whatsapp"]:
                digits = "".join(c for c in d["whatsapp"] if c.isdigit())
                full = "91" + digits if len(digits) == 10 else digits
                r = ttk.Frame(body)
                r.pack(anchor="w", pady=4)
                ttk.Label(r, text=f"WhatsApp: {d['whatsapp']}", font=("Segoe UI", 11)).pack(side="left")
                ttk.Button(r, text="Open WhatsApp", command=lambda: webbrowser.open(f"https://wa.me/{full}")).pack(side="left", padx=8)
            if d["email"]:
                r = ttk.Frame(body)
                r.pack(anchor="w", pady=4)
                ttk.Label(r, text=f"Email: {d['email']}", font=("Segoe UI", 11)).pack(side="left")
                ttk.Button(r, text="Send email", command=lambda: webbrowser.open(f"mailto:{d['email']}")).pack(side="left", padx=8)

        def fail(e):
            for w in body.winfo_children():
                w.destroy()
            ttk.Label(body, text=f"Error: {e}").pack(anchor="w")

        self.run_async(self.s.support, show, fail)

    def open_admin(self):
        win = self.new_window("Admin", "760x600")
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=8, pady=8)

        # --- recharge requests ---
        t1 = ttk.Frame(nb, padding=10)
        nb.add(t1, text="Recharge requests")
        ttk.Label(t1, text="Tap Approve only after matching the UTR in your bank/UPI app.").pack(anchor="w")
        tree = ttk.Treeview(t1, columns=("email", "amount", "utr", "date"), show="headings", height=14,
                            selectmode="browse")
        for c, t, w in (("email", "User", 230), ("amount", "Amount", 80), ("utr", "UTR", 150), ("date", "Date", 190)):
            tree.heading(c, text=t)
            tree.column(c, width=w)
        tree.pack(fill="both", expand=True, pady=6)
        rows, info, res = {}, tk.StringVar(), tk.StringVar()

        def show(items):
            tree.delete(*tree.get_children())
            rows.clear()
            for r in items:
                iid = tree.insert("", "end", values=(r["email"], f"₹{r['amount']}", r["utr"], fmt_time(r["at"])))
                rows[iid] = r
            info.set("" if items else "No pending requests")

        def load():
            info.set("Loading...")
            self.run_async(self.s.pending_topups, show, lambda e: info.set(f"Error: {e}"))

        def decide(approve):
            sel = tree.selection()
            if not sel:
                res.set("Select a request first.")
                return
            row = rows[sel[0]]
            res.set("Please wait...")
            self.run_async(lambda: self.s.decide(row, approve),
                           lambda _: (res.set("Approved ✓" if approve else "Rejected"), load()),
                           lambda e: res.set(f"Error: {e}"))

        bar = ttk.Frame(t1)
        bar.pack(anchor="w")
        ttk.Button(bar, text="Approve", command=lambda: decide(True)).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Reject", command=lambda: decide(False)).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Refresh", command=load).pack(side="left")
        ttk.Label(t1, textvariable=info).pack(anchor="w")
        ttk.Label(t1, textvariable=res, foreground="#1b5e20").pack(anchor="w")
        load()

        # --- notice + support ---
        t2 = ttk.Frame(nb, padding=10)
        nb.add(t2, text="Notice & Support")
        ttk.Label(t2, text="Notice board (shown on top of the home screen; leave empty to hide)").pack(anchor="w")
        notice_txt = tk.Text(t2, height=4, width=80, wrap="word")
        notice_txt.pack(anchor="w", pady=4)
        res2 = tk.StringVar()
        ttk.Button(t2, text="Save notice",
                   command=lambda: self.run_async(lambda: self.s.set_notice(notice_txt.get("1.0", "end")),
                                                  lambda _: res2.set("Notice saved ✓"),
                                                  lambda e: res2.set(f"Error: {e}"))).pack(anchor="w")
        ttk.Label(t2, text="Support details (leave a field empty to hide it)").pack(anchor="w", pady=(14, 2))
        sv = {k: tk.StringVar() for k in ("phone", "whatsapp", "email")}
        for k, label in (("phone", "Mobile number"), ("whatsapp", "WhatsApp number"), ("email", "Support email")):
            r = ttk.Frame(t2)
            r.pack(anchor="w", pady=2)
            ttk.Label(r, text=label, width=18).pack(side="left")
            ttk.Entry(r, textvariable=sv[k], width=36).pack(side="left")
        ttk.Button(t2, text="Save support details",
                   command=lambda: self.run_async(
                       lambda: self.s.set_support(sv["phone"].get(), sv["whatsapp"].get(), sv["email"].get()),
                       lambda _: res2.set("Support details saved ✓"),
                       lambda e: res2.set(f"Error: {e}"))).pack(anchor="w", pady=6)
        ttk.Label(t2, textvariable=res2, foreground="#1b5e20").pack(anchor="w")

        def fill2(r):
            n, s = r
            notice_txt.insert("1.0", n)
            for k in sv:
                sv[k].set(s[k])

        self.run_async(lambda: (self.s.notice(), self.s.support()), fill2, lambda e: res2.set(f"Error: {e}"))

        # --- UPI ---
        t3 = ttk.Frame(nb, padding=10)
        nb.add(t3, text="UPI ID")
        ttk.Label(t3, text="Recharge UPI ID (shown to users)").pack(anchor="w")
        upi_var, res3 = tk.StringVar(), tk.StringVar()
        ttk.Entry(t3, textvariable=upi_var, width=40).pack(anchor="w", pady=4)

        def save_upi():
            u = upi_var.get().strip()
            if "@" not in u:
                res3.set("Enter a valid UPI ID (like name@bank).")
                return
            self.run_async(lambda: self.s.set_upi(u), lambda _: res3.set("UPI ID updated ✓"),
                           lambda e: res3.set(f"Error: {e}"))

        ttk.Button(t3, text="Save UPI ID", command=save_upi).pack(anchor="w")
        ttk.Label(t3, textvariable=res3, foreground="#1b5e20").pack(anchor="w", pady=6)
        self.run_async(self.s.upi, upi_var.set, lambda e: None)

        # --- desktop update ---
        t4 = ttk.Frame(nb, padding=10)
        nb.add(t4, text="Desktop update")
        ttk.Label(t4, text=f"This app's version number: {VERSION}", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(t4, text="Latest version number (the # of the newest 'Build Windows EXE' run on GitHub)").pack(anchor="w", pady=(8, 0))
        ver, url4, mand = tk.StringVar(), tk.StringVar(), tk.BooleanVar()
        ver.trace_add("write", lambda *_: ver.set("".join(c for c in ver.get() if c.isdigit())[:9]))
        ttk.Entry(t4, textvariable=ver, width=12).pack(anchor="w", pady=4)
        ttk.Label(t4, text="Download link of the new .exe (Google Drive share link etc.)").pack(anchor="w")
        ttk.Entry(t4, textvariable=url4, width=70).pack(anchor="w", pady=4)
        ttk.Checkbutton(t4, text="Mandatory update (users cannot use the app until they update)",
                        variable=mand).pack(anchor="w", pady=4)
        ttk.Label(t4, text="Message for users (optional)").pack(anchor="w")
        msg_txt = tk.Text(t4, height=3, width=70, wrap="word")
        msg_txt.pack(anchor="w", pady=4)
        res4 = tk.StringVar()

        def save_update():
            if not ver.get() or not url4.get().strip().startswith("http"):
                res4.set("Enter the version number and a valid http link.")
                return
            res4.set("Saving...")
            self.run_async(lambda: self.s.set_desktop_update(int(ver.get()), url4.get(), mand.get(),
                                                             msg_txt.get("1.0", "end")),
                           lambda _: res4.set("Update info saved ✓"), lambda e: res4.set(f"Error: {e}"))

        ttk.Button(t4, text="Save", command=save_update).pack(anchor="w", pady=6)
        ttk.Label(t4, textvariable=res4, foreground="#1b5e20").pack(anchor="w")
        ttk.Label(t4, text="Admin accounts are never blocked by a mandatory update. "
                           "To remove an update notice, set the version number equal to the installed version.",
                  wraplength=640, foreground="#555").pack(anchor="w", pady=6)

        def fill4(d):
            ver.set(str(d["version"]) if d["version"] else "")
            url4.set(d["url"])
            mand.set(d["mandatory"])
            msg_txt.insert("1.0", d["message"])

        self.run_async(self.s.desktop_update, fill4, lambda e: res4.set(f"Error: {e}"))


if __name__ == "__main__":
    App().mainloop()
