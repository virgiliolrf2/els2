"""
Elysium Launcher - Minimal Apple/Tesla Inspired Design
"""

import os
import sys
import threading
import time
import json
import hashlib
from pathlib import Path

if getattr(sys, 'frozen', False):
    EXEC_DIR = Path(sys.executable).parent
else:
    EXEC_DIR = Path(__file__).parent

sys.path.insert(0, str(EXEC_DIR))

CONFIG_FILE = EXEC_DIR / "elysium_config.json"
FIRST_RUN_FILE = EXEC_DIR / ".first_run_complete"
MASTER_URL_DEFAULT = "http://127.0.0.1:5000"
LOGO_PATH = EXEC_DIR / "images" / "els_logo_cropped.png"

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
}


def load_config():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, 'r') as f:
            return json.load(f)
    return {}


def save_config(config):
    with open(CONFIG_FILE, 'w') as f:
        json.dump(config, f, indent=2)


# --- REAL INSTALLATION FUNCTIONS ---

REQUIRED_PACKAGES = [
    "torch",
    "transformers",
    "accelerate",
    "requests",
    "Pillow",
    "PyQt5",
    "psutil",
    "datasets",
    "peft",
]

def check_package_installed(package):
    """Check if a pip package is installed."""
    import subprocess
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "show", package],
            capture_output=True, text=True, timeout=10
        )
        return result.returncode == 0
    except:
        return False


def install_package(package, callback=None):
    """Install a pip package."""
    import subprocess
    
    # Special case for torch with CUDA
    if package == "torch":
        # Detect CUDA version for proper PyTorch installation
        cuda_ver = None
        try:
            result = subprocess.run(
                ['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                # Get CUDA version from nvidia-smi
                result2 = subprocess.run(['nvidia-smi'], capture_output=True, text=True, timeout=5)
                if "CUDA Version:" in result2.stdout:
                    for line in result2.stdout.split('\n'):
                        if "CUDA Version:" in line:
                            cuda_ver = line.split("CUDA Version:")[1].strip().split()[0]
                            break
        except:
            pass
        
        # Choose the right CUDA version for PyTorch
        if cuda_ver:
            major = int(cuda_ver.split('.')[0])
            if major >= 12:
                index_url = "https://download.pytorch.org/whl/cu121"
            elif major >= 11:
                index_url = "https://download.pytorch.org/whl/cu118"
            else:
                index_url = "https://download.pytorch.org/whl/cu117"
        else:
            # Fallback to CPU version if no CUDA
            index_url = "https://download.pytorch.org/whl/cpu"
        
        cmd = [sys.executable, "-m", "pip", "install", "torch", "torchvision", "torchaudio", "--index-url", index_url]
    else:
        cmd = [sys.executable, "-m", "pip", "install", package]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        return result.returncode == 0
    except Exception as e:
        if callback:
            callback(f"Erro ao instalar {package}: {e}")
        return False


def install_dependencies(progress_callback=None):
    """Install all required packages."""
    installed = 0
    total = len(REQUIRED_PACKAGES)
    
    for i, pkg in enumerate(REQUIRED_PACKAGES):
        if progress_callback:
            progress_callback(f"Verificando {pkg}...", int((i / total) * 100))
        
        if not check_package_installed(pkg):
            if progress_callback:
                progress_callback(f"Instalando {pkg}...", int((i / total) * 100))
            install_package(pkg)
            installed += 1
        
    return installed


def check_cuda():
    """Check CUDA/NVIDIA installation."""
    import subprocess
    
    cuda_info = {
        "has_gpu": False,
        "gpu_name": "Nenhuma GPU detectada",
        "cuda_version": None,
        "driver_version": None
    }
    
    try:
        result = subprocess.run(
            ['nvidia-smi', '--query-gpu=name,driver_version', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0:
            parts = result.stdout.strip().split(',')
            cuda_info["has_gpu"] = True
            cuda_info["gpu_name"] = parts[0].strip()
            cuda_info["driver_version"] = parts[1].strip() if len(parts) > 1 else "Unknown"
        
        # Check CUDA version
        result2 = subprocess.run(
            ['nvidia-smi', '--query-gpu=cuda_version', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=5
        )
        if result2.returncode == 0:
            cuda_info["cuda_version"] = result2.stdout.strip()
    except:
        pass
    
    return cuda_info


def create_shortcuts():
    """Create Windows shortcuts for Desktop and Start Menu."""
    shortcuts_created = []
    
    try:
        import subprocess
        
        # Paths
        app_path = str(EXEC_DIR / "elysium_app.py")
        icon_path = str(LOGO_PATH) if LOGO_PATH.exists() else ""
        python_exe = sys.executable
        
        # PowerShell commands to create shortcuts
        desktop = Path.home() / "Desktop" / "Elysium.lnk"
        start_menu = Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Elysium.lnk"
        
        ps_script = f'''
$WshShell = New-Object -ComObject WScript.Shell

# Desktop shortcut
$Shortcut = $WshShell.CreateShortcut("{desktop}")
$Shortcut.TargetPath = "{python_exe}"
$Shortcut.Arguments = '"{app_path}"'
$Shortcut.WorkingDirectory = "{EXEC_DIR}"
$Shortcut.Description = "Elysium Node - Compute Network"
$Shortcut.Save()

# Start Menu shortcut
$Shortcut2 = $WshShell.CreateShortcut("{start_menu}")
$Shortcut2.TargetPath = "{python_exe}"
$Shortcut2.Arguments = '"{app_path}"'
$Shortcut2.WorkingDirectory = "{EXEC_DIR}"
$Shortcut2.Description = "Elysium Node - Compute Network"
$Shortcut2.Save()
'''
        
        result = subprocess.run(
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


def detect_gpu():
    """Detect GPU and estimate monthly earnings."""
    gpu_name = "CPU Only"
    estimate_min, estimate_max = 15, 40
    
    try:
        import subprocess
        result = subprocess.run(
            ['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'],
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
    except:
        pass
    
    return gpu_name, estimate_min, estimate_max


class Installer:
    def __init__(self):
        import tkinter as tk
        
        # IMPORTANT: Set Windows AppUserModelID FIRST for taskbar icon
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Elysium.Launcher.1.0")
        except:
            pass
        
        self.root = tk.Tk()
        self.root.title("Elysium")
        self.root.geometry("460x600")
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
            except:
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
        
        # Logo + Title
        if self.logo:
            tk.Label(self.content, image=self.logo, bg=COLORS['bg']).pack(pady=(20, 10))
        
        tk.Label(self.content, text="Elysium",
            font=("Segoe UI", 26, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack()
        
        tk.Label(self.content, text="Seu computador trabalhando para você.",
            font=("Segoe UI", 11), bg=COLORS['bg'], fg=COLORS['muted']
        ).pack(pady=(5, 25))
        
        # GPU Card
        card = tk.Frame(self.content, bg=COLORS['card'], padx=22, pady=16)
        card.pack(fill='x', pady=(0, 10))
        
        tk.Label(card, text="HARDWARE DETECTADO", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        tk.Label(card, text=self.gpu_name, font=("Segoe UI", 12, "bold"),
            bg=COLORS['card'], fg=COLORS['text']).pack(anchor='w', pady=(3, 0))
        
        # Earnings Card
        card2 = tk.Frame(self.content, bg=COLORS['card'], padx=22, pady=16)
        card2.pack(fill='x')
        
        tk.Label(card2, text="ESTIMATIVA MENSAL", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        tk.Label(card2, text=f"R$ {self.est_min} – {self.est_max}",
            font=("Segoe UI", 22, "bold"), bg=COLORS['card'], fg=COLORS['success']
        ).pack(anchor='w', pady=(3, 0))
        
        self._btn(self.content, "Começar", lambda: self._show(1), pady=14).pack(fill='x', pady=(35, 0))
    
    def _features(self):
        import tkinter as tk
        
        tk.Label(self.content, text="Como funciona",
            font=("Segoe UI", 22, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack(pady=(15, 25))
        
        steps = [
            ("1", "Processamento distribuído", "Usamos sua GPU/CPU para treinar modelos de IA"),
            ("2", "Ganhos automáticos", "Pagamentos semanais via PIX ou crypto"),
            ("3", "Seguro e leve", "Roda em segundo plano sem afetar seu uso"),
        ]
        
        for num, title, desc in steps:
            row = tk.Frame(self.content, bg=COLORS['card'], padx=18, pady=14)
            row.pack(fill='x', pady=5)
            
            # Number badge
            badge = tk.Label(row, text=num, font=("Segoe UI", 11, "bold"),
                bg=COLORS['primary'], fg='white', width=2, height=1)
            badge.pack(side='left', padx=(0, 12))
            
            # Text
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
        
        # Email label
        tk.Label(self.content, text="Email", font=("Segoe UI", 10, "bold"),
            bg=COLORS['bg'], fg=COLORS['text']).pack(anchor='w', pady=(0, 5))
        
        # Email input
        inp = tk.Frame(self.content, bg=COLORS['border'], padx=2, pady=2)
        inp.pack(fill='x')
        
        entry = tk.Entry(inp, textvariable=self.email, font=("Segoe UI", 13),
            bg='white', fg=COLORS['text'], relief='flat', insertbackground=COLORS['primary'],
            highlightthickness=0, bd=0)
        entry.pack(fill='x', ipady=12, ipadx=14)
        entry.focus()
        
        # Password input
        tk.Label(self.content, text="Senha", font=("Segoe UI", 10, "bold"),
            bg=COLORS['bg'], fg=COLORS['text']).pack(anchor='w', pady=(15, 5))
        
        inp2 = tk.Frame(self.content, bg=COLORS['border'], padx=2, pady=2)
        inp2.pack(fill='x')
        
        pwd_entry = tk.Entry(inp2, textvariable=self.password, font=("Segoe UI", 13),
            bg='white', fg=COLORS['text'], relief='flat', insertbackground=COLORS['primary'],
            show="●", highlightthickness=0, bd=0)
        pwd_entry.pack(fill='x', ipady=12, ipadx=14)
        
        # Password hint
        tk.Label(self.content, text="Mínimo 8 caracteres, 1 maiúscula, 1 número",
            font=("Segoe UI", 9), bg=COLORS['bg'], fg=COLORS['muted']).pack(anchor='w', pady=(3, 0))
        
        def validate_password(pwd):
            if len(pwd) < 8:
                return False, "Senha deve ter no mínimo 8 caracteres"
            if not any(c.isupper() for c in pwd):
                return False, "Senha deve ter pelo menos 1 letra maiúscula"
            if not any(c.islower() for c in pwd):
                return False, "Senha deve ter pelo menos 1 letra minúscula"
            if not any(c.isdigit() for c in pwd):
                return False, "Senha deve ter pelo menos 1 número"
            return True, ""
        
        def submit():
            email = self.email.get().strip()
            pwd = self.password.get()
            
            if not email or '@' not in email:
                messagebox.showerror("Erro", "Email inválido")
                return
            
            valid, msg = validate_password(pwd)
            if not valid:
                messagebox.showerror("Senha inválida", msg)
                return
            
            self.result['email'] = email
            self.result['password'] = pwd
            self._show(3)
        
        self._btn(self.content, "Criar conta", submit, pady=13).pack(fill='x', pady=(20, 0))
        self._btn(self.content, "Voltar", lambda: self._show(1), primary=False).pack(pady=(10, 0))
    
    def _setup(self):
        import tkinter as tk
        
        tk.Label(self.content, text="Instalando...",
            font=("Segoe UI", 22, "bold"), bg=COLORS['bg'], fg=COLORS['text']
        ).pack(pady=(25, 15))
        
        tk.Label(self.content, text="Isso pode levar alguns minutos",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted']
        ).pack(pady=(0, 20))
        
        # Progress
        prog_bg = tk.Frame(self.content, bg=COLORS['border'], height=6)
        prog_bg.pack(fill='x', padx=15)
        prog_bg.pack_propagate(False)
        
        self.prog = tk.Frame(prog_bg, bg=COLORS['primary'], width=0)
        self.prog.pack(side='left', fill='y')
        
        self.status = tk.Label(self.content, text="Preparando...",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted'])
        self.status.pack(pady=(15, 15))
        
        # Installation steps
        self.checks = [
            "Criando conta",
            "Verificando dependências", 
            "Instalando pacotes",
            "Verificando GPU/CUDA",
            "Conectando ao servidor",
            "Criando atalhos"
        ]
        self.check_lbls = []
        
        for t in self.checks:
            lbl = tk.Label(self.content, text=f"○  {t}",
                font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted'], anchor='w')
            lbl.pack(anchor='w', padx=25, pady=2)
            self.check_lbls.append(lbl)
        
        self.root.after(400, self._run_setup)
    
    def _run_setup(self):
        import requests
        
        def work():
            email = self.result.get('email', '')
            password = self.result.get('password', '')
            
            # Step 0: Create account
            self._upd(0, 5, "Criando conta...")
            import uuid
            seed = hashlib.sha256(f"elysium:{email}:{uuid.getnode()}".encode()).hexdigest()
            wallet = f"ELY_{seed[:32]}"
            password_hash = hashlib.sha256(password.encode()).hexdigest()
            time.sleep(0.3)
            
            # Step 1: Check dependencies
            self._upd(1, 15, "Verificando dependências...")
            missing = []
            for pkg in REQUIRED_PACKAGES:
                if not check_package_installed(pkg):
                    missing.append(pkg)
            
            # Step 2: Install missing packages
            if missing:
                total_missing = len(missing)
                for i, pkg in enumerate(missing):
                    pct = 15 + int((i / total_missing) * 50)
                    self._upd(2, pct, f"Instalando {pkg}...")
                    install_package(pkg)
            else:
                self._upd(2, 65, "Pacotes já instalados")
                time.sleep(0.3)
            
            # Step 3: Check CUDA
            self._upd(3, 70, "Verificando GPU/CUDA...")
            cuda_info = check_cuda()
            time.sleep(0.3)
            
            # Step 4: Connect to server
            self._upd(4, 80, "Conectando ao servidor...")
            try:
                requests.post(f"{MASTER_URL_DEFAULT}/api/auth/auto_register",
                    json={
                        "email": email, 
                        "wallet_id": wallet,
                        "password_hash": password_hash,
                        "gpu": cuda_info.get("gpu_name", "Unknown")
                    }, timeout=5)
            except: pass
            time.sleep(0.3)
            
            # Step 5: Create shortcuts
            self._upd(5, 90, "Criando atalhos...")
            shortcuts = create_shortcuts()
            time.sleep(0.3)
            
            # Done
            self._upd(6, 100, "Instalação completa!")
            
            save_config({
                "email": email, 
                "user_email": email,
                "wallet_id": wallet, 
                "password_hash": password_hash,
                "master_url": MASTER_URL_DEFAULT,
                "setup_complete": True, 
                "gpu": cuda_info.get("gpu_name", self.gpu_name),
                "cuda_version": cuda_info.get("cuda_version"),
                "shortcuts_created": shortcuts
            })
            FIRST_RUN_FILE.touch()
            
            self.result['accepted'] = True
            self.result['wallet_id'] = wallet
            
            self.root.after(800, self._success)
        
        threading.Thread(target=work, daemon=True).start()
    
    def _upd(self, step, pct, msg):
        def u():
            self.prog.config(width=int(pct / 100 * 330))
            self.status.config(text=msg)
            for i, l in enumerate(self.check_lbls):
                if i < step: l.config(text=f"✓  {self.checks[i]}", fg=COLORS['success'])
                elif i == step: l.config(text=f"●  {self.checks[i]}", fg=COLORS['primary'])
        self.root.after(0, u)
    
    def _success(self):
        import tkinter as tk
        
        self._clear()
        
        tk.Label(self.content, text="✓", font=("Segoe UI", 44, "bold"),
            bg=COLORS['bg'], fg=COLORS['success']).pack(pady=(35, 10))
        
        tk.Label(self.content, text="Tudo pronto",
            font=("Segoe UI", 24, "bold"), bg=COLORS['bg'], fg=COLORS['text']).pack()
        
        tk.Label(self.content, text="Sua conta foi criada com sucesso",
            font=("Segoe UI", 10), bg=COLORS['bg'], fg=COLORS['muted']).pack(pady=(5, 25))
        
        # Info
        info = tk.Frame(self.content, bg=COLORS['card'], padx=20, pady=16)
        info.pack(fill='x')
        
        tk.Label(info, text="CARTEIRA", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        
        wallet = self.result.get('wallet_id', '')[:18] + "..."
        tk.Label(info, text=wallet, font=("Consolas", 10),
            bg=COLORS['card'], fg=COLORS['primary']).pack(anchor='w', pady=(2, 8))
        
        tk.Label(info, text="ESTIMATIVA MENSAL", font=("Segoe UI", 8),
            bg=COLORS['card'], fg=COLORS['muted']).pack(anchor='w')
        tk.Label(info, text=f"R$ {self.est_min} – {self.est_max}",
            font=("Segoe UI", 18, "bold"), bg=COLORS['card'], fg=COLORS['success']).pack(anchor='w')
        
        self._btn(self.content, "Abrir Elysium", self._finish, pady=13).pack(fill='x', pady=(30, 0))
    
    def _finish(self):
        self.root.destroy()
    
    def run(self):
        self.root.mainloop()
        return self.result


def launch_app():
    import subprocess
    app = EXEC_DIR / "elysium_app.py"
    if app.exists():
        print("[LAUNCHER] Abrindo Elysium...")
        subprocess.Popen([sys.executable, str(app)], cwd=str(EXEC_DIR))


def main():
    import argparse
    
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    
    print("=" * 50)
    print("  ELYSIUM LAUNCHER")
    print("=" * 50)
    
    config = load_config()
    
    if args.reset:
        print("[RESET] Resetando...")
        if FIRST_RUN_FILE.exists(): FIRST_RUN_FILE.unlink()
        if CONFIG_FILE.exists(): CONFIG_FILE.unlink()
        config = {}
    
    if not FIRST_RUN_FILE.exists() or not config.get("email"):
        print("[SETUP] Abrindo instalador...")
        installer = Installer()
        result = installer.run()
        
        if not result.get("accepted"):
            print("[SETUP] Cancelado.")
            sys.exit(0)
        
        config = load_config()
        print(f"[SETUP] Conta criada: {config.get('email')}")
        launch_app()
    else:
        print(f"[LAUNCHER] Já configurado: {config.get('email')}")
        print("[LAUNCHER] Use --reset para resetar")
        launch_app()


if __name__ == "__main__":
    main()
