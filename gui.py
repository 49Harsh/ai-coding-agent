"""
AI Coding Agent - GUI Launcher
Run: python gui.py
"""

import sys
import os
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import tkinter as tk
    from tkinter import ttk, scrolledtext, filedialog, messagebox
except ImportError:
    print("ERROR: tkinter not found.")
    sys.exit(1)


DEFAULT_REPO = str(Path(__file__).resolve().parent / "workspace" / "notes-app")

# ── Provider presets (API keys loaded from .env / environment variables) ────────
PROVIDERS = {
    "OpenRouter — Gemma 4 (Free  WORKING)": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemma-4-26b-a4b-it:free",
        "api_key": os.getenv("OPENROUTER_API_KEY", ""),
        "note": "Google Gemma 4 via OpenRouter — FREE & WORKING",
    },
    "OpenRouter — GPT-OSS 20B (Free)": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-oss-20b:free",
        "api_key": os.getenv("OPENROUTER_API_KEY", ""),
        "note": "OpenAI OSS model via OpenRouter — FREE",
    },
    "OpenRouter — Nemotron Nano (Free)": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "nvidia/nemotron-nano-9b-v2:free",
        "api_key": os.getenv("OPENROUTER_API_KEY", ""),
        "note": "NVIDIA Nemotron via OpenRouter — FREE",
    },
    "Gemini (Google)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.0-flash",
        "api_key": os.getenv("GEMINI_API_KEY", ""),
        "note": "15 req/min — may hit 429 rate limits",
    },
    "Groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama3-8b-8192",
        "api_key": os.getenv("GROQ_API_KEY", ""),
        "note": "30 req/min | 14,400 req/day — Groq Free Tier",
    },
}

# ── Colors ─────────────────────────────────────────────────────────────────────
BG_DARK  = "#0f172a"
BG_CARD  = "#1e293b"
BG_INPUT = "#0d1526"
ACCENT   = "#6366f1"
ACCENT2  = "#818cf8"
SUCCESS  = "#22c55e"
WARNING  = "#f59e0b"
ERROR    = "#ef4444"
TEXT     = "#f8fafc"
TEXT_DIM = "#64748b"
BORDER   = "#2d3f55"

FONT_TITLE  = ("Segoe UI", 16, "bold")
FONT_LABEL  = ("Segoe UI", 9, "bold")
FONT_NORMAL = ("Segoe UI", 10)
FONT_CODE   = ("Consolas", 9)
FONT_BTN    = ("Segoe UI", 10, "bold")
FONT_SMALL  = ("Segoe UI", 8)


def styled_entry(parent, textvariable=None, **kw):
    return tk.Entry(
        parent, textvariable=textvariable,
        font=FONT_CODE, bg=BG_INPUT, fg=TEXT,
        insertbackground=ACCENT2, relief="flat", bd=0,
        highlightbackground=BORDER, highlightthickness=1,
        **kw
    )


class AgentGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AI Coding Agent")
        self.geometry("860x720")
        self.minsize(720, 580)
        self.configure(bg=BG_DARK)
        self._running = False
        self._build_ui()

    # ── Build UI ───────────────────────────────────────────────────────────────
    def _build_ui(self):
        # === Header ===
        hdr = tk.Frame(self, bg=BG_DARK)
        hdr.pack(fill="x", padx=22, pady=(18, 0))

        tk.Label(hdr, text="AI Coding Agent", font=FONT_TITLE,
                 bg=BG_DARK, fg=ACCENT2).pack(side="left")

        self._status_lbl = tk.Label(hdr, text="● Ready",
                                    font=("Segoe UI", 9), bg=BG_DARK, fg=SUCCESS)
        self._status_lbl.pack(side="right", pady=4)

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=22, pady=10)

        # === Main card ===
        card = tk.Frame(self, bg=BG_CARD,
                        highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x", padx=22)
        inner = tk.Frame(card, bg=BG_CARD)
        inner.pack(fill="x", padx=18, pady=16)
        inner.columnconfigure(0, weight=1)

        row = 0

        # ── Provider selector ──
        tk.Label(inner, text="AI Provider", font=FONT_LABEL,
                 bg=BG_CARD, fg=TEXT).grid(row=row, column=0, sticky="w")
        row += 1

        prov_row = tk.Frame(inner, bg=BG_CARD)
        prov_row.grid(row=row, column=0, sticky="ew", pady=(4, 2))
        row += 1

        self._provider_var = tk.StringVar(value=list(PROVIDERS.keys())[0])
        prov_menu = ttk.Combobox(
            prov_row, textvariable=self._provider_var,
            values=list(PROVIDERS.keys()),
            state="readonly", font=FONT_NORMAL,
            width=36
        )
        prov_menu.pack(side="left")
        prov_menu.bind("<<ComboboxSelected>>", self._on_provider_change)

        self._prov_note = tk.Label(prov_row, text="", font=FONT_SMALL,
                                   bg=BG_CARD, fg=WARNING)
        self._prov_note.pack(side="left", padx=(12, 0), pady=2)

        style = ttk.Style()
        style.theme_use("default")
        style.configure("TCombobox",
                        fieldbackground=BG_INPUT,
                        background=BG_INPUT,
                        foreground=TEXT,
                        selectbackground=ACCENT,
                        selectforeground=TEXT)

        # ── API Key ──
        tk.Label(inner, text="API Key", font=FONT_LABEL,
                 bg=BG_CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=(10, 0))
        row += 1

        self._apikey_var = tk.StringVar()
        key_entry = styled_entry(inner, textvariable=self._apikey_var)
        key_entry.grid(row=row, column=0, sticky="ew", ipady=7, ipadx=8, pady=(4, 0))
        row += 1

        # ── Model ──
        model_row = tk.Frame(inner, bg=BG_CARD)
        model_row.grid(row=row, column=0, sticky="ew", pady=(8, 0))
        model_row.columnconfigure(1, weight=1)
        row += 1

        tk.Label(model_row, text="Model", font=FONT_LABEL,
                 bg=BG_CARD, fg=TEXT).grid(row=0, column=0, sticky="w", padx=(0, 10))
        self._model_var = tk.StringVar()
        styled_entry(model_row, textvariable=self._model_var).grid(
            row=0, column=1, sticky="ew", ipady=7, ipadx=8)

        # ── Project path ──
        tk.Label(inner, text="Project Folder Path", font=FONT_LABEL,
                 bg=BG_CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=(12, 0))
        row += 1

        path_row = tk.Frame(inner, bg=BG_CARD)
        path_row.grid(row=row, column=0, sticky="ew", pady=(4, 0))
        row += 1

        self._path_var = tk.StringVar(value=DEFAULT_REPO)
        path_entry = styled_entry(path_row, textvariable=self._path_var)
        path_entry.pack(side="left", fill="x", expand=True, ipady=7, ipadx=8)

        tk.Button(path_row, text=" Browse ", font=FONT_SMALL,
                  bg=BG_CARD, fg=ACCENT2, relief="flat", bd=0, cursor="hand2",
                  highlightbackground=BORDER, highlightthickness=1,
                  activebackground=BORDER, activeforeground=TEXT,
                  command=self._browse, padx=8, pady=5
                  ).pack(side="left", padx=(6, 0))

        # ── Prompt ──
        tk.Label(inner, text="Your Prompt  —  Tell AI what to do",
                 font=FONT_LABEL, bg=BG_CARD, fg=TEXT
                 ).grid(row=row, column=0, sticky="w", pady=(12, 0))
        row += 1

        self._prompt_text = tk.Text(
            inner, height=4, font=FONT_NORMAL,
            bg=BG_INPUT, fg=TEXT, insertbackground=ACCENT2,
            relief="flat", bd=0,
            highlightbackground=BORDER, highlightthickness=1,
            wrap="word"
        )
        self._prompt_text.grid(row=row, column=0, sticky="ew",
                               ipadx=8, ipady=8, pady=(4, 0))
        row += 1

        ph = "e.g.  Create a style.css file and link it in index.html"
        self._prompt_text.insert("1.0", ph)
        self._prompt_text.config(fg=TEXT_DIM)
        self._ph = ph

        def _clr(e):
            if self._prompt_text.get("1.0", "end-1c") == ph:
                self._prompt_text.delete("1.0", "end")
                self._prompt_text.config(fg=TEXT)
        self._prompt_text.bind("<FocusIn>", _clr)
        self._prompt_text.bind("<Return>", self._on_enter)

        # ── Buttons ──
        btn_row = tk.Frame(inner, bg=BG_CARD)
        btn_row.grid(row=row, column=0, sticky="e", pady=(12, 2))

        tk.Button(btn_row, text="Clear Log", font=FONT_NORMAL,
                  bg=BG_CARD, fg=TEXT_DIM, relief="flat", bd=0, cursor="hand2",
                  highlightbackground=BORDER, highlightthickness=1,
                  activebackground=BORDER, activeforeground=TEXT,
                  command=self._clear_log, padx=12, pady=5
                  ).pack(side="left", padx=(0, 8))

        self._run_btn = tk.Button(
            btn_row, text="  Run Agent  ", font=FONT_BTN,
            bg=ACCENT, fg=TEXT, relief="flat", bd=0, cursor="hand2",
            activebackground=ACCENT2, activeforeground=TEXT,
            command=self._run_agent, padx=16, pady=5
        )
        self._run_btn.pack(side="left")

        # === Log area ===
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=22, pady=(10, 6))

        tk.Label(self, text="Output Log", font=FONT_LABEL,
                 bg=BG_DARK, fg=TEXT).pack(anchor="w", padx=22)

        self._log_box = scrolledtext.ScrolledText(
            self, font=FONT_CODE, bg=BG_CARD, fg=TEXT_DIM,
            relief="flat", bd=0,
            highlightbackground=BORDER, highlightthickness=1,
            wrap="word", state="disabled"
        )
        self._log_box.pack(fill="both", expand=True, padx=22, pady=(4, 16))

        for tag, fg in [("info", TEXT_DIM), ("success", SUCCESS),
                         ("error", ERROR), ("warning", WARNING),
                         ("accent", ACCENT2), ("bold", TEXT)]:
            self._log_box.tag_config(tag, foreground=fg,
                                     font=FONT_CODE if tag != "bold"
                                     else ("Consolas", 9, "bold"))

        # Init provider
        self._on_provider_change()

        self._log("AI Coding Agent ready.", "accent")
        self._log(f"Default path: {DEFAULT_REPO}", "info")
        self._log("Type your prompt and click 'Run Agent'.\n", "info")

    # ── Provider change ────────────────────────────────────────────────────────
    def _on_provider_change(self, *_):
        name = self._provider_var.get()
        p = PROVIDERS[name]
        self._apikey_var.set(p["api_key"])
        self._model_var.set(p["model"])
        self._prov_note.config(text=p["note"])

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _browse(self):
        folder = filedialog.askdirectory(title="Select project folder")
        if folder:
            self._path_var.set(folder)

    def _on_enter(self, event):
        if not (event.state & 0x1):
            self._run_agent()
            return "break"

    def _log(self, msg: str, tag: str = "info"):
        self._log_box.config(state="normal")
        self._log_box.insert("end", msg + "\n", tag)
        self._log_box.see("end")
        self._log_box.config(state="disabled")

    def _clear_log(self):
        self._log_box.config(state="normal")
        self._log_box.delete("1.0", "end")
        self._log_box.config(state="disabled")

    def _set_status(self, text, colour):
        self._status_lbl.config(text=f"● {text}", fg=colour)

    # ── Run agent ─────────────────────────────────────────────────────────────
    def _run_agent(self):
        if self._running:
            messagebox.showwarning("Busy", "Agent is already running.")
            return

        repo_path = self._path_var.get().strip()
        prompt    = self._prompt_text.get("1.0", "end-1c").strip()
        api_key   = self._apikey_var.get().strip()
        base_url  = PROVIDERS[self._provider_var.get()]["base_url"]
        model     = self._model_var.get().strip()

        if not repo_path:
            messagebox.showerror("Error", "Please enter a project folder path.")
            return
        if not prompt or prompt == self._ph:
            messagebox.showerror("Error", "Please enter a prompt.")
            return
        if not api_key:
            messagebox.showerror("Error",
                "API key is empty!\n\n"
                "For Groq (free): get key at console.groq.com\n"
                "For OpenRouter (free): get key at openrouter.ai")
            return
        if not Path(repo_path).exists():
            messagebox.showerror("Error", f"Folder does not exist:\n{repo_path}")
            return

        self._running = True
        self._run_btn.config(state="disabled", text="  Running...  ", bg=BORDER)
        self._set_status("Running...", WARNING)

        self._log("\n" + "─" * 58, "info")
        self._log(f"Provider : {self._provider_var.get()}", "bold")
        self._log(f"Model    : {model}", "bold")
        self._log(f"Repo     : {repo_path}", "bold")
        self._log(f"Prompt   : {prompt}", "bold")
        self._log("─" * 58, "info")

        threading.Thread(
            target=self._agent_thread,
            args=(repo_path, prompt, api_key, base_url, model),
            daemon=True
        ).start()

    def _agent_thread(self, repo_path, prompt, api_key, base_url, model):
        import shutil, json, stat, builtins

        os.environ["GEMINI_API_KEY"] = api_key
        os.environ["GEMINI_BASE_URL"] = base_url
        os.environ["GEMINI_MODEL"]    = model

        original_print = builtins.print

        def gui_print(*args, **kwargs):
            text = " ".join(str(a) for a in args)
            tag = "info"
            if "WARNING" in text or "429" in text or "Rate limit" in text.lower():
                tag = "warning"
            elif "ERROR" in text or "failed" in text.lower() or "error" in text.lower():
                tag = "error"
            elif "done" in text.lower() or "success" in text.lower():
                tag = "success"
            self.after(0, self._log, text, tag)
            original_print(*args, **kwargs)

        builtins.print = gui_print

        try:
            from agent.config import AgentConfig
            from agent.agent import CodingAgent

            workspace = Path(__file__).resolve().parent / "workspace"
            workspace.mkdir(parents=True, exist_ok=True)
            target = workspace / "target"

            if target.exists():
                def _frm(func, path, _exc):
                    os.chmod(path, 0o777)
                    func(path)
                shutil.rmtree(target, onerror=_frm)

            # Copy repo_path to target, only skip .git and __pycache__
            ignore = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")
            shutil.copytree(repo_path, target, ignore=ignore)
            CodingAgent.snapshot_repo(target)

            cfg = AgentConfig(
                api_key=api_key,
                base_url=base_url,
                model=model,
                repo_path=str(target),
                request=prompt,
                max_steps=25,
                log_dir="logs",
                allow_deterministic_fallback=True,
            )

            agent = CodingAgent(cfg)
            report = agent.run()

            # Copy changed files back
            changed = report.get("changed_files", [])
            if changed:
                for rel in changed:
                    src = target / rel
                    dst = Path(repo_path) / rel
                    if src.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)

            mode = report.get("mode", "?")
            n    = len(changed)

            self.after(0, self._log,
                       f"\n[DONE] Mode: {mode}  |  Files changed: {n}", "bold")

            if n > 0:
                for f in changed:
                    self.after(0, self._log, f"  + {f}", "success")
                self.after(0, self._set_status, f"Done! {n} file(s) changed", SUCCESS)
            elif mode == "deterministic":
                self.after(0, self._log,
                    "\n[!] LLM call failed (rate limit or wrong key).\n"
                    "    -> Switch provider or wait 1-2 min.", "warning")
                self.after(0, self._set_status, "Rate limited / key error", WARNING)
            else:
                self.after(0, self._log, "No files changed.", "warning")
                self.after(0, self._set_status, "Done (no changes)", TEXT_DIM)

        except Exception as exc:
            import traceback
            self.after(0, self._log, f"[ERROR] {exc}", "error")
            self.after(0, self._log, traceback.format_exc(), "error")
            self.after(0, self._set_status, "Error - see log", ERROR)

        finally:
            builtins.print = original_print
            self.after(0, self._finish_run)

    def _finish_run(self):
        self._running = False
        self._run_btn.config(state="normal", text="  Run Agent  ", bg=ACCENT)


if __name__ == "__main__":
    app = AgentGUI()
    app.mainloop()
