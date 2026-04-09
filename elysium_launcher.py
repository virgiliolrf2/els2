"""
Elysium Launcher - Minimal Apple/Tesla Inspired Design
Downloads and configures the entire environment automatically.
Non-technical users: just double-click the .exe.
"""

import os
import sys
import re
import shutil
import subprocess
import threading
import time
import json
import hashlib
import zipfile
import platform
from pathlib import Path

if getattr(sys, 'frozen', False):
    EXEC_DIR = Path(sys.executable).parent
else:
    EXEC_DIR = Path(__file__).parent

sys.path.insert(0, str(EXEC_DIR))

CONFIG_FILE = EXEC_DIR / "elysium_config.json"
FIRST_RUN_FILE = EXEC_DIR / ".first_run_complete"
RUNTIME_DIR = EXEC_DIR / "elysium_runtime"
MASTER_URL_DEFAULT = "http://127.0.0.1:5000"
LOGO_PATH = EXEC_DIR / "images" / "els_logo_cropped.png"

# Python installer — full install (not embeddable) avoids CUDA DLL issues
PYTHON_INSTALLER_URL = "https://www.python.org/ftp/python/3.10.11/python-3.10.11-amd64.exe"
# Fallback: embeddable zip (lighter but has DLL limitations with CUDA)
PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.10.11/python-3.10.11-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"

# Packages installed into the embedded runtime (NOT system Python)
RUNTIME_PACKAGES = [
    "PyQt5",
    "pynvml",
    "cryptography",
    "transformers",
    "accelerate",
    "datasets",
    "peft",
    "trl",
    "requests",
    "psutil",
    "dill",
]

# Minimal color palette
COLORS = {
    'bg': '#FFFFFF',
    'card': '#F5F5F7',
    'primary': '#10B981',
    'primary_dark': '#059669',
    'text': '#1D1D1F',
    'muted': '#86868B',
    'border': '#E5E5E5',
    'success': '#34C759',
    'error': '#FF3B30',
}


def load_config():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, 'r') as f:
            return json.load(f)
    return {}


def save_config(config):
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f, indent=2)


# ─── NVIDIA-SMI HELPER ──────────────────────────────────────────────

def _find_nvidia_smi():
    """Find nvidia-smi, checking common Windows paths."""
    if shutil.which("nvidia-smi"):
        return "nvidia-smi"
    candidates = [
        r"C:\Windows\System32\nvidia-smi.exe",
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        os.path.join(os.environ.get("ProgramFiles", ""), "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def detect_gpu():
    """Detect GPU and estimate monthly earnings."""
    gpu_name = "CPU Only"
    estimate_min, estimate_max = 15, 40

    nvsmi = _find_nvidia_smi()
    if not nvsmi:
        return gpu_name, estimate_min, estimate_max

    try:
        result = subprocess.run(
            [nvsmi, '--query-gpu=name', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0:
            gpu_name = result.stdout.strip().split('\n')[0]
            gpu = gpu_name.upper()

            if any(x in gpu for x in ['H100', 'H200', 'B100']):
                estimate_min, estimate_max = 2500, 4500
            elif any(x in gpu for x in ['A100', 'A6000', 'L40']):
                estimate_min, estimate_max = 1500, 2500
            elif '5090' in gpu: estimate_min, estimate_max = 1200, 2000
            elif '5080' in gpu: estimate_min, estimate_max = 700, 1200
            elif '5070' in gpu: estimate_min, estimate_max = 450, 800
            elif '4090' in gpu: estimate_min, estimate_max = 800, 1500
            elif '4080' in gpu: estimate_min, estimate_max = 500, 900
            elif '4070' in gpu: estimate_min, estimate_max = 350, 650
            elif '4060' in gpu: estimate_min, estimate_max = 200, 400
            elif '3090' in gpu: estimate_min, estimate_max = 350, 650
            elif '3080' in gpu: estimate_min, estimate_max = 280, 500
            elif '3070' in gpu: estimate_min, estimate_max = 220, 400
            elif '3060' in gpu: estimate_min, estimate_max = 150, 300
            elif any(x in gpu for x in ['2080', '2070']): estimate_min, estimate_max = 100, 200
            elif any(x in gpu for x in ['1080', '1660', '1070']): estimate_min, estimate_max = 50, 120
            elif any(x in gpu for x in ['7900', 'RX 79']): estimate_min, estimate_max = 400, 750
            elif any(x in gpu for x in ['7800', '7700']): estimate_min, estimate_max = 200, 400
            else: estimate_min, estimate_max = 40, 100
    except Exception:
        pass

    return gpu_name, estimate_min, estimate_max


def check_cuda():
    """Check CUDA/NVIDIA installation details."""
    cuda_info = {
        "has_gpu": False,
        "gpu_name": "No GPU detected",
        "cuda_version": None,
        "driver_version": None
    }

    nvsmi = _find_nvidia_smi()
    if not nvsmi:
        return cuda_info

    try:
        result = subprocess.run(
            [nvsmi, '--query-gpu=name,driver_version', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0:
            parts = result.stdout.strip().split(',')
            cuda_info["has_gpu"] = True
            cuda_info["gpu_name"] = parts[0].strip()
            cuda_info["driver_version"] = parts[1].strip() if len(parts) > 1 else "Unknown"

        result2 = subprocess.run(
            [nvsmi], capture_output=True, text=True, timeout=5
        )
        if result2.returncode == 0:
            match = re.search(r'CUDA Version:\s*([\d.]+)', result2.stdout)
            if match:
                cuda_info["cuda_version"] = match.group(1)
    except Exception:
        pass

    return cuda_info


# ─── EMBEDDED RUNTIME SETUP ─────────────────────────────────────────
# This is the core installer. Downloads Python embeddable → pip → PyTorch → deps
# all into RUNTIME_DIR. The elysium_node.py RuntimeManager will find it ready.

def _download_file(url, dest_path, progress_cb=None, retries=3):
    """Download with retry, progress callback, and cleanup on failure."""
    import requests as req

    for attempt in range(1, retries + 1):
        try:
            if progress_cb:
                progress_cb(f"Downloading {Path(dest_path).name}...")
            with req.get(url, stream=True, timeout=30) as r:
                r.raise_for_status()
                total = int(r.headers.get('content-length', 0))
                downloaded = 0
                with open(dest_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0 and progress_cb:
                            pct = int(downloaded / total * 100)
                            mb_done = downloaded // (1024 * 1024)
                            mb_total = total // (1024 * 1024)
                            progress_cb(f"Downloading {Path(dest_path).name}... {pct}% ({mb_done}/{mb_total} MB)")
            return True
        except Exception as e:
            if os.path.exists(dest_path):
                try: os.remove(dest_path)
                except OSError: pass
            if attempt == retries:
                raise
            time.sleep(2 * attempt)
    return False


def _detect_cuda_version():
    """Detect CUDA version string for PyTorch index URL selection."""
    nvsmi = _find_nvidia_smi()
    if not nvsmi:
        return None

    try:
        result = subprocess.run([nvsmi], capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            return None
        match = re.search(r'CUDA Version:\s*(\d+)\.(\d+)', result.stdout)
        if not match:
            return None

        major = int(match.group(1))
        minor = int(match.group(2))

        cuda_ver = major * 10 + minor  # e.g. 13.1 → 131, 12.8 → 128
        if cuda_ver >= 128:
            return "cu128"   # Blackwell (RTX 50xx) / CUDA 12.8+
        elif cuda_ver >= 124:
            return "cu124"   # Ada Lovelace (RTX 40xx) / CUDA 12.4+
        elif cuda_ver >= 121:
            return "cu121"   # Ampere (RTX 30xx) / CUDA 12.1+
        elif cuda_ver >= 118:
            return "cu118"   # Turing (RTX 20xx) / CUDA 11.8+
        else:
            return "cu118"   # Safe fallback
    except Exception:
        return None


def setup_embedded_runtime(progress_cb=None):
    """
    Full runtime setup for Windows — called by the GUI installer.
    Downloads Python embeddable, installs pip, PyTorch (CUDA or CPU), and ML deps.
    Returns (success: bool, python_exe: str, error: str|None).
    """
    if platform.system() != "Windows":
        return True, sys.executable, None

    python_exe = RUNTIME_DIR / "python.exe"

    # Already set up?
    setup_marker = RUNTIME_DIR / ".setup_complete"
    if python_exe.exists() and setup_marker.exists():
        if progress_cb: progress_cb("Runtime already configured")
        return True, str(python_exe), None

    # Clean up any previous failed attempt
    if RUNTIME_DIR.exists() and not setup_marker.exists():
        shutil.rmtree(RUNTIME_DIR, ignore_errors=True)

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

    try:
        # Step 1: Install full Python into elysium_runtime/
        # Using the full installer (not embeddable zip) avoids CUDA DLL issues
        if progress_cb: progress_cb("Downloading Python runtime...")
        installer_path = RUNTIME_DIR / "python_installer.exe"
        _download_file(PYTHON_INSTALLER_URL, installer_path, progress_cb)

        if progress_cb: progress_cb("Installing Python (this takes a moment)...")
        install_cmd = [
            str(installer_path),
            "/quiet",                          # Silent install
            "InstallAllUsers=0",               # Per-user (no admin)
            f"TargetDir={str(RUNTIME_DIR)}",   # Install into our folder
            "Include_launcher=0",              # Don't register py launcher
            "Include_test=0",                  # Skip test suite
            "Include_doc=0",                   # Skip docs
            "Include_tcltk=0",                 # Skip tkinter (we have PyQt5)
            "AssociateFiles=0",                # Don't associate .py files
            "Shortcuts=0",                     # No Start Menu shortcuts
            "Include_pip=1",                   # Include pip
            "CompileAll=0",                    # Don't precompile
        ]
        result = subprocess.run(install_cmd, capture_output=True, text=True, timeout=300)

        # Clean up installer
        try: os.remove(installer_path)
        except OSError: pass

        if not python_exe.exists():
            # Fallback: try embeddable zip if full installer failed
            if progress_cb: progress_cb("Full install failed, trying lightweight mode...")
            zip_path = RUNTIME_DIR / "python.zip"
            _download_file(PYTHON_EMBED_URL, zip_path, progress_cb)
            with zipfile.ZipFile(zip_path, 'r') as zf:
                zf.extractall(RUNTIME_DIR)
            os.remove(zip_path)
            # Enable 'import site' in ._pth (required for pip)
            for pth in RUNTIME_DIR.glob("*._pth"):
                content = pth.read_text()
                if "#import site" in content:
                    pth.write_text(content.replace("#import site", "import site"))
                break
            # Install pip manually for embeddable
            if progress_cb: progress_cb("Installing package manager...")
            get_pip = RUNTIME_DIR / "get-pip.py"
            _download_file(GET_PIP_URL, get_pip, progress_cb)
            result = subprocess.run(
                [str(python_exe), str(get_pip)],
                capture_output=True, text=True, timeout=120
            )
            if result.returncode != 0:
                return False, None, f"pip install failed: {result.stderr[-300:]}"

        # Step 4: Detect GPU and install PyTorch
        cuda_tag = _detect_cuda_version()
        if cuda_tag:
            if progress_cb: progress_cb(f"Installing PyTorch CUDA ({cuda_tag})... this may take a few minutes")
            torch_cmd = [
                str(python_exe), "-m", "pip", "install",
                "torch", "torchvision", "torchaudio",
                "--index-url", f"https://download.pytorch.org/whl/{cuda_tag}"
            ]
        else:
            if progress_cb: progress_cb("Installing PyTorch CPU...")
            torch_cmd = [
                str(python_exe), "-m", "pip", "install",
                "torch", "torchvision", "torchaudio",
                "--index-url", "https://download.pytorch.org/whl/cpu"
            ]

        result = subprocess.run(torch_cmd, capture_output=True, text=True, timeout=900)
        if result.returncode != 0:
            # If CUDA failed, try CPU as fallback
            if cuda_tag:
                if progress_cb: progress_cb("GPU setup failed, falling back to CPU mode...")
                cpu_cmd = [
                    str(python_exe), "-m", "pip", "install",
                    "torch", "torchvision", "torchaudio",
                    "--index-url", "https://download.pytorch.org/whl/cpu"
                ]
                result = subprocess.run(cpu_cmd, capture_output=True, text=True, timeout=600)
                if result.returncode != 0:
                    return False, None, f"PyTorch install failed: {result.stderr[-300:]}"
            else:
                return False, None, f"PyTorch install failed: {result.stderr[-300:]}"

        # Step 5: Install remaining ML packages
        if progress_cb: progress_cb("Installing ML dependencies...")
        for pkg in RUNTIME_PACKAGES:
            if progress_cb: progress_cb(f"Installing {pkg}...")
            subprocess.run(
                [str(python_exe), "-m", "pip", "install", pkg],
                capture_output=True, timeout=300
            )

        # Step 6: Mark as complete so node's RuntimeManager skips setup
        setup_marker.touch()

        if progress_cb: progress_cb("Runtime ready!")
        return True, str(python_exe), None

    except Exception as e:
        # Clean up broken install
        if RUNTIME_DIR.exists():
            marker = RUNTIME_DIR / ".setup_complete"
            if not marker.exists():
                shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
        return False, None, str(e)


# ─── SHORTCUTS ───────────────────────────────────────────────────────

def create_shortcuts():
    """Create Windows shortcuts for Desktop and Start Menu."""
    shortcuts_created = []

    try:
        # In frozen mode, the shortcut should point to the .exe directly
        if getattr(sys, 'frozen', False):
            target_path = str(Path(sys.executable))
            arguments = ""
        else:
            target_path = sys.executable
            arguments = f'"{EXEC_DIR / "elysium_launcher.py"}"'

        icon_path = str(LOGO_PATH) if LOGO_PATH.exists() else ""

        desktop = Path.home() / "Desktop" / "Elysium.lnk"
        start_menu = Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Elysium.lnk"

        # Escape backslashes for PowerShell
        ps_script = f'''
$WshShell = New-Object -ComObject WScript.Shell

$Shortcut = $WshShell.CreateShortcut("{desktop}")
$Shortcut.TargetPath = "{target_path}"
$Shortcut.Arguments = '{arguments}'
$Shortcut.WorkingDirectory = "{EXEC_DIR}"
$Shortcut.Description = "Elysium Node - Compute Network"
$Shortcut.Save()

$Shortcut2 = $WshShell.CreateShortcut("{start_menu}")
$Shortcut2.TargetPath = "{target_path}"
$Shortcut2.Arguments = '{arguments}'
$Shortcut2.WorkingDirectory = "{EXEC_DIR}"
$Shortcut2.Description = "Elysium Node - Compute Network"
$Shortcut2.Save()
'''
        subprocess.run(
            ["powershell", "-Command", ps_script],
            capture_output=True, text=True, timeout=30
        )

        if desktop.exists():
            shortcuts_created.append("Desktop")
        if start_menu.exists():
            shortcuts_created.append("Menu Iniciar")

    except Exception as e:
        print(f"[SHORTCUT ERROR] {e}")

    return shortcuts_created


# ─── GUI INSTALLER ───────────────────────────────────────────────────

class Installer:
    def __init__(self):
        import tkinter as tk

        # Set Windows AppUserModelID for taskbar icon
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Elysium.Launcher.1.0")
        except Exception:
            pass

        self.root = tk.Tk()
        self.root.title("Elysium")
        self.root.geometry("460x640")
        self.root.configure(bg=COLORS['bg'])
        self.root.resizable(False, False)
        self.root.eval('tk::PlaceWindow . center')

        # Set icon
        self.logo = None
        self.icon = None
        if LOGO_PATH.exists():
            try:
                from PIL import Image, ImageTk
                img = Image.open(LOGO_PATH)
                self.logo = ImageTk.PhotoImage(img.resize((50, 50), Image.Resampling.LANCZOS))
                self.icon = ImageTk.PhotoImage(img.resize((32, 32), Image.Resampling.LANCZOS))
                self.root.iconphoto(True, self.icon)
            except Exception:
                pass

        self.gpu_name, self.est_min, self.est_max = detect_gpu()
        self.email = tk.StringVar()
        self.password = tk.StringVar()
        self.step = 0
        self.result = {"accepted": False}

        self.content = tk.Frame(self.root, bg=COLORS['bg'])
        self.content.pack(fill='both', expand=True, padx=45, pady=35)

        self._show(0)

    def _clear(self):
        for w in self.content.winfo_children():
            w.destroy()

    def _show(self, step):
        self.step = step
        self._clear()

        if step == 0: self._welcome()
        elif step == 1: self._features()
        elif step == 2: self._signup()
        elif step == 3: self._setup()

    def _btn(self, parent, text, cmd, primary=True, **kw):
        import tkinter as tk

        if primary:
            b = tk.Button(parent, text=text, command=cmd,
                font=("Segoe UI", 12, "bold"), bg=COLORS['primary'], fg='white',
                activebackground=COLORS['primary'], activeforeground='white',
                relief='flat', cursor='hand2', bd=0, highlightthickness=0, **kw)
            b.bind("<Enter>", lambda e: b.config(bg=COLORS['primary_dark']))
            b.bind("<Leave>", lambda e: b.config(bg=COLORS['primary']))
        else:
            b = tk.Button(parent, text=text, command=cmd,
                font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted'],
                activebackground=COLORS['bg'], relief='flat', cursor='hand2',
                bd=0, highlightthickness=0, **kw)
        return b

    def _welcome(self):
        import tkinter as tk

        if self.logo:
            tk.Label(self.content, image=self.logo, bg=COLORS['bg']).pack(pady=(20, 10))

        tk.Label(self.content, text="Elysium",
            font=("Segoe UI", 26, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack()

        tk.Label(self.content, text="Seu computador trabalhando para voce.",
            font=("Segoe UI", 11), bg=COLORS['bg'], fg=COLORS['muted']
        ).pack(pady=(5, 25))

        # GPU Card
        card = tk.Frame(self.content, bg=COLORS['card'], padx=22, pady=16)
        card.pack(fill='x', pady=(0, 10))

        tk.Label(card, text="HARDWARE DETECTED", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        tk.Label(card, text=self.gpu_name, font=("Segoe UI", 12, "bold"),
            bg=COLORS['card'], fg=COLORS['text']).pack(anchor='w', pady=(3, 0))

        # Earnings Card
        card2 = tk.Frame(self.content, bg=COLORS['card'], padx=22, pady=16)
        card2.pack(fill='x')

        tk.Label(card2, text="MONTHLY ESTIMATE", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        tk.Label(card2, text=f"R$ {self.est_min} - {self.est_max}",
            font=("Segoe UI", 22, "bold"), bg=COLORS['card'], fg=COLORS['success']
        ).pack(anchor='w', pady=(3, 0))

        self._btn(self.content, "Comecar", lambda: self._show(1), pady=14).pack(fill='x', pady=(35, 0))

    def _features(self):
        import tkinter as tk

        tk.Label(self.content, text="Como funciona",
            font=("Segoe UI", 22, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack(pady=(15, 25))

        steps = [
            ("1", "Processamento distribuido", "Usamos sua GPU/CPU para treinar modelos de IA"),
            ("2", "Ganhos automaticos", "Pagamentos semanais via PIX ou crypto"),
            ("3", "Seguro e leve", "Roda em segundo plano sem afetar seu uso"),
        ]

        for num, title, desc in steps:
            row = tk.Frame(self.content, bg=COLORS['card'], padx=18, pady=14)
            row.pack(fill='x', pady=5)

            badge = tk.Label(row, text=num, font=("Segoe UI", 11, "bold"),
                bg=COLORS['primary'], fg='white', width=2, height=1)
            badge.pack(side='left', padx=(0, 12))

            txt = tk.Frame(row, bg=COLORS['card'])
            txt.pack(side='left', fill='x', expand=True)

            tk.Label(txt, text=title, font=("Segoe UI", 11, "bold"),
                bg=COLORS['card'], fg=COLORS['text'], anchor='w').pack(anchor='w')
            tk.Label(txt, text=desc, font=("Segoe UI", 10),
                bg=COLORS['card'], fg=COLORS['muted'], anchor='w').pack(anchor='w')

        btns = tk.Frame(self.content, bg=COLORS['bg'])
        btns.pack(pady=(30, 0))

        self._btn(btns, "Voltar", lambda: self._show(0), primary=False).pack(side='left', padx=8)
        self._btn(btns, "Continuar", lambda: self._show(2), pady=12, padx=35).pack(side='left', padx=8)

    def _signup(self):
        import tkinter as tk
        from tkinter import messagebox

        if self.logo:
            tk.Label(self.content, image=self.logo, bg=COLORS['bg']).pack(pady=(10, 12))

        tk.Label(self.content, text="Criar conta",
            font=("Segoe UI", 22, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack()

        tk.Label(self.content, text="Preencha os campos abaixo",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted']
        ).pack(pady=(5, 18))

        tk.Label(self.content, text="Email", font=("Segoe UI", 10, "bold"),
            bg=COLORS['bg'], fg=COLORS['text']).pack(anchor='w', pady=(0, 5))

        inp = tk.Frame(self.content, bg=COLORS['border'], padx=2, pady=2)
        inp.pack(fill='x')

        entry = tk.Entry(inp, textvariable=self.email, font=("Segoe UI", 13),
            bg='white', fg=COLORS['text'], relief='flat', insertbackground=COLORS['primary'],
            highlightthickness=0, bd=0)
        entry.pack(fill='x', ipady=12, ipadx=14)
        entry.focus()

        tk.Label(self.content, text="Senha", font=("Segoe UI", 10, "bold"),
            bg=COLORS['bg'], fg=COLORS['text']).pack(anchor='w', pady=(15, 5))

        inp2 = tk.Frame(self.content, bg=COLORS['border'], padx=2, pady=2)
        inp2.pack(fill='x')

        pwd_entry = tk.Entry(inp2, textvariable=self.password, font=("Segoe UI", 13),
            bg='white', fg=COLORS['text'], relief='flat', insertbackground=COLORS['primary'],
            show="*", highlightthickness=0, bd=0)
        pwd_entry.pack(fill='x', ipady=12, ipadx=14)

        tk.Label(self.content, text="Minimo 8 caracteres, 1 maiuscula, 1 numero",
            font=("Segoe UI", 9), bg=COLORS['bg'], fg=COLORS['muted']).pack(anchor='w', pady=(3, 0))

        def validate_password(pwd):
            if len(pwd) < 8:
                return False, "Senha deve ter no minimo 8 caracteres"
            if not any(c.isupper() for c in pwd):
                return False, "Senha deve ter pelo menos 1 letra maiuscula"
            if not any(c.islower() for c in pwd):
                return False, "Senha deve ter pelo menos 1 letra minuscula"
            if not any(c.isdigit() for c in pwd):
                return False, "Senha deve ter pelo menos 1 numero"
            return True, ""

        def submit():
            email = self.email.get().strip()
            pwd = self.password.get()

            if not email or '@' not in email:
                messagebox.showerror("Erro", "Email invalido")
                return

            valid, msg = validate_password(pwd)
            if not valid:
                messagebox.showerror("Senha invalida", msg)
                return

            self.result['email'] = email
            self.result['password'] = pwd
            self._show(3)

        self._btn(self.content, "Criar conta", submit, pady=13).pack(fill='x', pady=(20, 0))
        self._btn(self.content, "Voltar", lambda: self._show(1), primary=False).pack(pady=(10, 0))

    def _setup(self):
        import tkinter as tk

        tk.Label(self.content, text="Installing...",
            font=("Segoe UI", 22, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack(pady=(15, 10))

        tk.Label(self.content, text="Configurando o ambiente automaticamente.\n"
            "This may take a few minutes on first run.",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted'],
            justify='center'
        ).pack(pady=(0, 15))

        # Progress bar
        prog_bg = tk.Frame(self.content, bg=COLORS['border'], height=6)
        prog_bg.pack(fill='x', padx=15)
        prog_bg.pack_propagate(False)

        self.prog = tk.Frame(prog_bg, bg=COLORS['primary'], width=0)
        self.prog.pack(side='left', fill='y')

        self.status = tk.Label(self.content, text="Preparando...",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted'],
            wraplength=350, justify='center')
        self.status.pack(pady=(12, 12))

        # Installation steps
        self.checks = [
            "Criando conta",
            "Downloading Python runtime",
            "Installing package manager",
            "Detectando GPU/CUDA",
            "Installing PyTorch",
            "Installing ML dependencies",
            "Connecting to server",
            "Criando atalhos"
        ]
        self.check_lbls = []

        for t in self.checks:
            lbl = tk.Label(self.content, text=f"○  {t}",
                font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted'], anchor='w')
            lbl.pack(anchor='w', padx=25, pady=1)
            self.check_lbls.append(lbl)

        self.root.after(400, self._run_setup)

    def _run_setup(self):
        import requests

        def progress_cb(msg):
            """Called from background thread to update status text."""
            self.root.after(0, lambda: self.status.config(text=msg))

        def work():
            email = self.result.get('email', '')
            password = self.result.get('password', '')

            # Step 0: Create account identity
            self._upd(0, 3, "Criando conta...")
            import uuid
            seed = hashlib.sha256(f"elysium:{email}:{uuid.getnode()}".encode()).hexdigest()
            wallet = f"ELY_{seed[:32]}"
            password_hash = hashlib.sha256(password.encode()).hexdigest()
            time.sleep(0.3)

            # Step 1: Download Python embeddable
            self._upd(1, 8, "Downloading Python runtime...")
            python_exe = RUNTIME_DIR / "python.exe"
            setup_marker = RUNTIME_DIR / ".setup_complete"

            # Skip runtime setup if already done (re-run scenario)
            if python_exe.exists() and setup_marker.exists():
                self._upd(1, 8, "Python already installed")
                self._upd(2, 15, "pip already installed")
                self._upd(3, 20, "GPU already detected")
                self._upd(4, 55, "PyTorch already installed")
                self._upd(5, 70, "Dependencies already installed")
                time.sleep(0.5)
            else:
                # Clean up any previous failed attempt
                if RUNTIME_DIR.exists() and not setup_marker.exists():
                    shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
                RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

                try:
                    # Download and install full Python (not embeddable — avoids CUDA DLL issues)
                    installer_path = RUNTIME_DIR / "python_installer.exe"
                    _download_file(PYTHON_INSTALLER_URL, installer_path, progress_cb)
                    progress_cb("Installing Python runtime...")
                    install_cmd = [
                        str(installer_path), "/quiet",
                        "InstallAllUsers=0", f"TargetDir={str(RUNTIME_DIR)}",
                        "Include_launcher=0", "Include_test=0", "Include_doc=0",
                        "Include_tcltk=0", "AssociateFiles=0", "Shortcuts=0",
                        "Include_pip=1", "CompileAll=0",
                    ]
                    subprocess.run(install_cmd, capture_output=True, text=True, timeout=300)
                    try: os.remove(installer_path)
                    except OSError: pass

                    if not python_exe.exists():
                        # Fallback to embeddable zip
                        progress_cb("Trying lightweight Python mode...")
                        zip_path = RUNTIME_DIR / "python.zip"
                        _download_file(PYTHON_EMBED_URL, zip_path, progress_cb)
                        with zipfile.ZipFile(zip_path, 'r') as zf:
                            zf.extractall(RUNTIME_DIR)
                        os.remove(zip_path)
                        for pth in RUNTIME_DIR.glob("*._pth"):
                            content = pth.read_text()
                            if "#import site" in content:
                                pth.write_text(content.replace("#import site", "import site"))
                            break
                        get_pip = RUNTIME_DIR / "get-pip.py"
                        _download_file(GET_PIP_URL, get_pip, progress_cb)
                        subprocess.run([str(python_exe), str(get_pip)],
                                       capture_output=True, text=True, timeout=120)

                    self._upd(1, 12, "Python installed")

                except Exception as e:
                    self._upd_error(1, f"Failed to download Python: {e}")
                    return

                # Step 2: Install pip
                self._upd(2, 15, "Installing package manager...")
                try:
                    get_pip = RUNTIME_DIR / "get-pip.py"
                    _download_file(GET_PIP_URL, get_pip, progress_cb)
                    result = subprocess.run(
                        [str(python_exe), str(get_pip)],
                        capture_output=True, text=True, timeout=120
                    )
                    if result.returncode != 0:
                        self._upd_error(2, "Failed to install pip")
                        return
                    self._upd(2, 18, "pip installed")
                except Exception as e:
                    self._upd_error(2, f"Failed to install pip: {e}")
                    return

                # Step 3: Detect GPU/CUDA
                self._upd(3, 20, "Detecting GPU/CUDA...")
                cuda_tag = _detect_cuda_version()
                cuda_info = check_cuda()
                if cuda_info["has_gpu"]:
                    self._upd(3, 22, f"GPU detected: {cuda_info['gpu_name']}")
                else:
                    self._upd(3, 22, "No NVIDIA GPU detected (using CPU)")
                time.sleep(0.3)

                # Step 4: Install PyTorch
                self._upd(4, 25, "Installing PyTorch...")
                try:
                    if cuda_tag:
                        progress_cb(f"Installing PyTorch CUDA ({cuda_tag})... this may take a few minutes")
                        torch_cmd = [
                            str(python_exe), "-m", "pip", "install",
                            "torch", "torchvision", "torchaudio",
                            "--index-url", f"https://download.pytorch.org/whl/{cuda_tag}"
                        ]
                    else:
                        progress_cb("Installing PyTorch CPU...")
                        torch_cmd = [
                            str(python_exe), "-m", "pip", "install",
                            "torch", "torchvision", "torchaudio",
                            "--index-url", "https://download.pytorch.org/whl/cpu"
                        ]

                    result = subprocess.run(torch_cmd, capture_output=True, text=True, timeout=900)

                    if result.returncode != 0 and cuda_tag:
                        # CUDA failed, try CPU fallback
                        progress_cb("GPU setup failed, trying CPU mode...")
                        cpu_cmd = [
                            str(python_exe), "-m", "pip", "install",
                            "torch", "torchvision", "torchaudio",
                            "--index-url", "https://download.pytorch.org/whl/cpu"
                        ]
                        result = subprocess.run(cpu_cmd, capture_output=True, text=True, timeout=600)

                    if result.returncode != 0:
                        self._upd_error(4, "Failed to install PyTorch")
                        return

                    self._upd(4, 55, "PyTorch installed")
                except Exception as e:
                    self._upd_error(4, f"Failed to install PyTorch: {e}")
                    return

                # Step 5: Install ML dependencies
                self._upd(5, 58, "Installing ML dependencies...")
                total_pkgs = len(RUNTIME_PACKAGES)
                for i, pkg in enumerate(RUNTIME_PACKAGES):
                    pct = 58 + int((i / total_pkgs) * 17)
                    progress_cb(f"Installing {pkg}...")
                    self._upd(5, pct, f"Installing {pkg}...")
                    subprocess.run(
                        [str(python_exe), "-m", "pip", "install", pkg],
                        capture_output=True, timeout=300
                    )

                # Mark setup complete — node's RuntimeManager will skip setup
                setup_marker.touch()
                self._upd(5, 75, "Dependencies installed")

            # Step 6: Connect to server
            self._upd(6, 78, "Connecting to server...")
            try:
                requests.post(f"{MASTER_URL_DEFAULT}/api/auth/auto_register",
                    json={
                        "email": email,
                        "wallet_id": wallet,
                        "password_hash": password_hash,
                        "gpu": cuda_info.get("gpu_name", self.gpu_name) if 'cuda_info' in dir() else self.gpu_name
                    }, timeout=5)
            except Exception:
                pass  # Server might not be running yet, that's OK
            self._upd(6, 85, "Servidor notificado")
            time.sleep(0.3)

            # Step 7: Create shortcuts
            self._upd(7, 88, "Criando atalhos...")
            shortcuts = create_shortcuts()
            self._upd(7, 95, "Atalhos criados")
            time.sleep(0.3)

            # Done!
            self._upd(8, 100, "Instalacao completa!")

            # Check CUDA info for config
            _cuda_info = check_cuda()

            save_config({
                "email": email,
                "user_email": email,
                "wallet_id": wallet,
                "password_hash": password_hash,
                "master_url": MASTER_URL_DEFAULT,
                "setup_complete": True,
                "gpu": _cuda_info.get("gpu_name", self.gpu_name),
                "cuda_version": _cuda_info.get("cuda_version"),
                "shortcuts_created": shortcuts,
                "runtime_dir": str(RUNTIME_DIR),
            })
            FIRST_RUN_FILE.touch()

            self.result['accepted'] = True
            self.result['wallet_id'] = wallet

            self.root.after(800, self._success)

        threading.Thread(target=work, daemon=True).start()

    def _upd(self, step, pct, msg):
        """Update progress bar and step checkmarks on the GUI thread."""
        def u():
            self.prog.config(width=int(pct / 100 * 330))
            self.status.config(text=msg, fg=COLORS['muted'])
            for i, l in enumerate(self.check_lbls):
                if i < step:
                    l.config(text=f"✓  {self.checks[i]}", fg=COLORS['success'])
                elif i == step:
                    l.config(text=f"●  {self.checks[i]}", fg=COLORS['primary'])
        self.root.after(0, u)

    def _upd_error(self, step, msg):
        """Show error state on a step."""
        def u():
            self.status.config(text=msg, fg=COLORS['error'])
            if step < len(self.check_lbls):
                self.check_lbls[step].config(
                    text=f"✗  {self.checks[step]}",
                    fg=COLORS['error']
                )
        self.root.after(0, u)

    def _success(self):
        import tkinter as tk

        self._clear()

        tk.Label(self.content, text="✓", font=("Segoe UI", 44, "bold"),
            bg=COLORS['bg'], fg=COLORS['success']).pack(pady=(35, 10))

        tk.Label(self.content, text="All set",
            font=("Segoe UI", 24, "bold"), bg=COLORS['bg'], fg=COLORS['text']).pack()

        tk.Label(self.content, text="Your account has been created successfully",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted']).pack(pady=(5, 25))

        info = tk.Frame(self.content, bg=COLORS['card'], padx=20, pady=16)
        info.pack(fill='x')

        tk.Label(info, text="CARTEIRA", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')

        wallet = self.result.get('wallet_id', '')[:18] + "..."
        tk.Label(info, text=wallet, font=("Consolas", 10),
            bg=COLORS['card'], fg=COLORS['primary']).pack(anchor='w', pady=(2, 8))

        tk.Label(info, text="MONTHLY ESTIMATE", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        tk.Label(info, text=f"R$ {self.est_min} - {self.est_max}",
            font=("Segoe UI", 18, "bold"), bg=COLORS['card'], fg=COLORS['success']).pack(anchor='w')

        self._btn(self.content, "Open Elysium", self._finish, pady=13).pack(fill='x', pady=(30, 0))

    def _finish(self):
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        return self.result


# ─── APP LAUNCHER ────────────────────────────────────────────────────

def launch_app():
    app = EXEC_DIR / "elysium_app.py"
    if not app.exists():
        print("[LAUNCHER] elysium_app.py not found.")
        return

    print("[LAUNCHER] Opening Elysium...")

    if getattr(sys, 'frozen', False):
        # Frozen mode: use the embedded runtime we just set up
        embedded_python = RUNTIME_DIR / "python.exe"
        if embedded_python.exists():
            subprocess.Popen([str(embedded_python), str(app)], cwd=str(EXEC_DIR))
        else:
            system_python = shutil.which("python") or shutil.which("python3")
            if system_python:
                subprocess.Popen([system_python, str(app)], cwd=str(EXEC_DIR))
            else:
                print("[LAUNCHER] No Python found. Please run the installer again.")
    else:
        subprocess.Popen([sys.executable, str(app)], cwd=str(EXEC_DIR))


# ─── MAIN ────────────────────────────────────────────────────────────

def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--autostart", action="store_true",
                        help="Auto-start mode (skip installer, launch app directly)")
    cmd_args = parser.parse_args()

    print("=" * 50)
    print("  ELYSIUM LAUNCHER")
    print("=" * 50)

    config = load_config()

    # --autostart: skip wizard, launch app immediately if already configured
    if cmd_args.autostart:
        if FIRST_RUN_FILE.exists() and config.get("email"):
            print("[AUTOSTART] Launching Elysium...")
            launch_app()
            return
        else:
            print("[AUTOSTART] Not configured yet, showing installer...")

    if cmd_args.reset:
        print("[RESET] Resetting...")
        if FIRST_RUN_FILE.exists(): FIRST_RUN_FILE.unlink()
        if CONFIG_FILE.exists(): CONFIG_FILE.unlink()
        # Also clean up runtime
        if RUNTIME_DIR.exists():
            print("[RESET] Removing runtime...")
            shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
        config = {}

    if not FIRST_RUN_FILE.exists() or not config.get("email"):
        print("[SETUP] Opening installer...")
        installer = Installer()
        result = installer.run()

        if not result.get("accepted"):
            print("[SETUP] Cancelled.")
            sys.exit(0)

        config = load_config()
        print(f"[SETUP] Account created: {config.get('email')}")
        launch_app()
    else:
        print(f"[LAUNCHER] Already configured: {config.get('email')}")
        print("[LAUNCHER] Use --reset to reconfigure")
        launch_app()


if __name__ == "__main__":
    main()
