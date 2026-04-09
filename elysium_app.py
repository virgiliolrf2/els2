import sys
import os
import subprocess
import requests
import time
import psutil
import json
import threading
import logging
from pathlib import Path
from PyQt5.QtWidgets import (QApplication, QMainWindow, QPushButton, QLabel,
                             QVBoxLayout, QWidget, QTextEdit, QHBoxLayout, QFrame,
                             QGraphicsDropShadowEffect, QStackedWidget, QListWidget,
                             QListWidgetItem, QProgressBar, QLineEdit, QComboBox,
                             QSpacerItem, QSizePolicy, QCheckBox, QSizeGrip, QGridLayout,
                             QSystemTrayIcon, QMenu, QAction, QStyle, QFileDialog,
                             QMessageBox, QGraphicsOpacityEffect, QScrollArea,
                             QSpinBox)
from PyQt5.QtCore import QThread, pyqtSignal, Qt, QSize, QPoint, QRect, QRectF, QTime, QTimer, QPropertyAnimation, QEasingCurve
from PyQt5.QtGui import QColor, QFont, QIcon, QCursor, QMouseEvent, QPainter, QPen, QPainterPath, QLinearGradient
import hashlib
import math

# --- LOGGING (#4 — replace silent except:pass) ---
logging.basicConfig(level=logging.INFO, format='[%(levelname)s] %(message)s')
log = logging.getLogger("elysium")

APP_VERSION = "1.0.0"

# Dummy security para evitar erros se o arquivo não existir
try:
    import elysium_security
except ImportError:
    class elysium_security:
        @staticmethod
        def generate_secure_wallet_id(method, addr, pub_pem):
            return hashlib.sha256((method + addr).encode()).hexdigest()[:16]

# --- CONFIG (loaded after load_config is defined, see below) ---
FORCE_MASTER_IP = None  # set after load_config() definition

# --- DESIGN SYSTEM (Light/Dark themes) ---
THEMES = {
    'light': {
        'bg_primary': '#FFFFFF',
        'bg_secondary': '#F6F8FA',
        'bg_tertiary': '#EEF1F5',
        'bg_input': '#FFFFFF',
        'bg_hover': '#F0F2F5',
        'border': '#D0D7DE',
        'border_hover': '#B8C0CC',
        'border_subtle': '#E1E4E8',
        'text_primary': '#1F2328',
        'text_secondary': '#656D76',
        'text_muted': '#8C959F',
        'brand': '#10B981',
        'brand_hover': '#059669',
        'brand_light': '#34D399',
        'brand_subtle': 'rgba(16, 185, 129, 0.06)',
        'brand_glow': 'rgba(16, 185, 129, 0.12)',
        'danger': '#CF222E',
        'danger_subtle': 'rgba(207, 34, 46, 0.06)',
        'warning': '#BF8700',
        'success': '#1A7F37',
        'info': '#0969DA',
        'text_on_brand': '#FFFFFF',
    },
    'dark': {
        'bg_primary': '#0D1117',
        'bg_secondary': '#151B23',
        'bg_tertiary': '#1C2333',
        'bg_input': '#212830',
        'bg_hover': '#1C2333',
        'border': '#2D333B',
        'border_hover': '#444C56',
        'border_subtle': '#21262D',
        'text_primary': '#F0F6FC',
        'text_secondary': '#8B949E',
        'text_muted': '#484F58',
        'brand': '#10B981',
        'brand_hover': '#059669',
        'brand_light': '#34D399',
        'brand_subtle': 'rgba(16, 185, 129, 0.08)',
        'brand_glow': 'rgba(16, 185, 129, 0.15)',
        'danger': '#F85149',
        'danger_subtle': 'rgba(248, 81, 73, 0.10)',
        'warning': '#D29922',
        'success': '#3FB950',
        'info': '#58A6FF',
        'text_on_brand': '#FFFFFF',
    },
}

# --- DESIGN TOKENS ---
DESIGN = {
    'font_display': '40px', 'font_hero': '32px', 'font_title': '24px',
    'font_heading': '20px', 'font_subheading': '16px', 'font_body': '14px',
    'font_caption': '12px', 'font_overline': '11px', 'font_micro': '10px',
    'weight_semibold': '600', 'weight_bold': '700',
    'spacing_overline': '1px', 'spacing_brand': '2px',
    'radius_card': '12px', 'radius_input': '10px', 'radius_sm': '8px',
}

# Placeholder — populated after load_config() is defined
COLORS = {}

# Resolve base directory: use exe location when frozen, script location otherwise.
# Path.cwd() breaks when the app is launched via a shortcut with a different working dir.
if getattr(sys, 'frozen', False):
    EXEC_DIR = Path(sys.executable).parent
else:
    EXEC_DIR = Path(__file__).parent

CONFIG_FILE = EXEC_DIR / "elysium_config.json"

_config_lock = threading.Lock()

def load_config():
    with _config_lock:
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, 'r') as f:
                    return json.load(f)
            except Exception as e:
                log.warning(f"Could not load config: {e}")
        return {}

FORCE_MASTER_IP = load_config().get("master_ip", "127.0.0.1")

SENSITIVE_CONFIG_KEYS = {"password_hash", "password", "private_key", "admin_key", "secret"}

def save_config(key, value):
    if key in SENSITIVE_CONFIG_KEYS:
        log.warning(f"Refusing to save sensitive key '{key}' to config file.")
        return
    with _config_lock:
        cfg = {}
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, 'r') as f:
                    cfg = json.load(f)
            except Exception:
                pass
        for sk in SENSITIVE_CONFIG_KEYS:
            cfg.pop(sk, None)
        cfg[key] = value
        tmp = CONFIG_FILE.with_suffix('.tmp')
        with open(tmp, 'w') as f:
            json.dump(cfg, f)
        tmp.replace(CONFIG_FILE)

# Initialize active theme
_theme_name = load_config().get("theme", "light")
COLORS.update(THEMES.get(_theme_name, THEMES['light']))

def fetch_master_key():
    try:
        url = f"http://{FORCE_MASTER_IP}:5000/api/config/public_key"
        r = requests.get(url, timeout=5)
        if r.status_code == 200:
            with open("master_public_key.pem", "wb") as f:
                f.write(r.content)
            return True
    except Exception as e:
        print(f"[DEBUG] Exception in fetch_master_key: {e}")
    return False

# --- THREADS ---

# --- AuthWorker (#1 — async requests, no UI freeze) ---
class AuthWorker(QThread):
    """Runs HTTP requests off the main thread."""
    success = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, url, data, method='post', json_mode=False):
        super().__init__()
        self.url = url
        self.data = data
        self.method = method
        self.json_mode = json_mode

    def run(self):
        max_retries = 3
        for attempt in range(max_retries):
            try:
                if self.method == 'post':
                    if self.json_mode:
                        r = requests.post(self.url, json=self.data, timeout=15)
                    else:
                        r = requests.post(self.url, data=self.data, timeout=15)
                else:
                    r = requests.get(self.url, timeout=15)
                resp = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
                resp['_status_code'] = r.status_code
                self.success.emit(resp)
                return
            except requests.exceptions.ConnectionError:
                if attempt < max_retries - 1:
                    time.sleep(1.5 * (2 ** attempt))  # Exponential backoff: 1.5s, 3s, 6s
                    continue
                self.error.emit("Connection error — is the server running?")
            except requests.exceptions.Timeout:
                if attempt < max_retries - 1:
                    time.sleep(1.5 * (2 ** attempt))
                    continue
                self.error.emit("Request timed out — please try again")
            except Exception as e:
                self.error.emit(str(e))
                return


class DownloadWorker(QThread):
    """Downloads a file in a background thread."""
    finished = pyqtSignal(str)   # path to downloaded file
    error = pyqtSignal(str)
    progress = pyqtSignal(int)   # bytes downloaded so far

    def __init__(self, url, dest_path):
        super().__init__()
        self.url = url
        self.dest_path = dest_path

    def run(self):
        try:
            r = requests.get(self.url, stream=True, timeout=300)
            r.raise_for_status()
            downloaded = 0
            with open(self.dest_path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
                    downloaded += len(chunk)
                    self.progress.emit(downloaded)
            self.finished.emit(self.dest_path)
        except Exception as e:
            self.error.emit(str(e))


class NodeThread(QThread):
    log_sig = pyqtSignal(str)
    worker_id_sig = pyqtSignal(str)
    wallet_id_sig = pyqtSignal(str)
    crashed_sig = pyqtSignal(str)  # #8 — crash detection

    def __init__(self):
        super().__init__()
        self.process = None
        self.running = True

    def run(self):
        self.log_sig.emit("[START] Initializing production node...")
        master_url = f"http://{FORCE_MASTER_IP}:5000" if FORCE_MASTER_IP != "AUTO" else "http://127.0.0.1:5000"

        if os.name == 'nt': python_exec = sys.executable
        else: python_exec = "python3"

        node_script = str(EXEC_DIR / "elysium_node.py")
        cmd = [python_exec, node_script, "--master_url", master_url]

        # Pass GPU resource limit settings from config as CLI args
        cfg = load_config()
        max_gpu = cfg.get('max_gpu_percent', 95)
        idle_thresh = cfg.get('idle_threshold', 15)
        cmd += ["--max_gpu_percent", str(max_gpu), "--idle_threshold", str(idle_thresh)]

        # Also pass as env vars so the watchdog can read them at runtime
        node_env = os.environ.copy()
        node_env["ELYSIUM_MAX_GPU_PERCENT"] = str(max_gpu)
        node_env["ELYSIUM_IDLE_THRESHOLD"] = str(idle_thresh)

        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace', bufsize=1,
                cwd=str(EXEC_DIR),
                env=node_env
            )

            for line in self.process.stdout:
                if not self.running: break
                l = line.strip()

                essential_keywords = [
                    '[INIT]', '[NODE]', '[WORKER]', '[TASK]', '[STEAL]', '[CHECKPOINT]',
                    '[SECURITY]', '[SAVE]', 'SUCCESS', 'FAIL', 'FINISH', 'START', 'FATAL',
                    'CRITICAL', 'Error', 'error', 'COMPLETE', 'Started', 'Stopped'
                ]
                skip_keywords = [
                    'Downloading', 'downloading', 'Installing', 'loading', 'tokenizer',
                    '100%', 'Fetching', 'DEBUG', 'chunks', 'bytes', 'ETA:', 'shard',
                    'Generating', 'Map:', 'vocab.json', 'config.json', 'model.safetensors'
                ]

                if any(skip in l for skip in skip_keywords):
                    continue

                if len(l) < 100 or any(kw in l for kw in essential_keywords):
                    self.log_sig.emit(l)

                # Parse worker ID and wallet ID from node output
                # Format: "[NODE] Worker ID: {wid} (Wallet: {wallet})"
                if "[NODE]" in l and "Worker ID:" in l:
                    try:
                        wid_part = l.split("Worker ID:")[1].strip()
                        if "(Wallet:" in wid_part:
                            wid = wid_part.split("(Wallet:")[0].strip()
                            wallet = wid_part.split("(Wallet:")[1].split(")")[0].strip()
                            self.worker_id_sig.emit(wid)
                            if wallet and wallet != "not linked":
                                self.wallet_id_sig.emit(wallet)
                        else:
                            wid = wid_part.split()[0]
                            self.worker_id_sig.emit(wid)
                    except Exception as e:
                        pass  # Non-fatal parse error

                # Fallback: also try the old format for backwards compat
                if "Registering" in l and "(Wallet:" in l:
                    try:
                        p1 = l.split("Registering ")[1]
                        wid = p1.split(" ")[0]
                        p2 = l.split("(Wallet: ")[1]
                        wallet = p2.split(")")[0]
                        self.worker_id_sig.emit(wid)
                        self.wallet_id_sig.emit(wallet)
                    except Exception:
                        pass

            # #8 — detect if process exited unexpectedly
            if self.process and self.running:
                rc = self.process.wait()
                if rc != 0:
                    self.crashed_sig.emit(f"Node process exited with code {rc}")
                    self.log_sig.emit(f"[CRITICAL] Node exited unexpectedly (code {rc})")
                else:
                    self.crashed_sig.emit("stopped")

        except Exception as e:
            log.error(f"Node failure: {e}")
            self.log_sig.emit(f"[CRITICAL] Node failure: {e}")
            self.crashed_sig.emit(str(e))

    def stop(self):
        self.running = False
        if self.process:
            self.process.terminate()

class PollThread(QThread):
    balance_sig = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.wallet_id = None
        self._running = True

    def set_wallet_id(self, wid):
        self.wallet_id = wid

    def run(self):
        while self._running:
            try:
                wid = self.wallet_id or load_config().get("wallet_id")
                if wid:
                    master_ip = load_config().get("master_ip", "127.0.0.1")
                    r = requests.get(f"http://{master_ip}:5000/api/wallet/balance/{wid}", timeout=2)
                    if r.status_code == 200:
                        self.balance_sig.emit(r.json().get('balance', 0.0))
            except Exception:
                pass  # Polling failure is expected when server is down
            for _ in range(10):
                if not self._running: return
                time.sleep(0.5)

    def stop(self):
        self._running = False

class HardwareThread(QThread):
    hw_sig = pyqtSignal(dict)
    protection_sig = pyqtSignal(str)  # emits reason when limit exceeded

    def __init__(self):
        super().__init__()
        self._running = True
        self._server_scores = {}  # #14 — GPU scores from server

    def _fetch_server_scores(self):
        """#14 — Try to get GPU scores from server instead of hardcoded."""
        try:
            r = requests.get(f"http://{FORCE_MASTER_IP}:5000/api/config/gpu_scores", timeout=3)
            if r.status_code == 200:
                self._server_scores = r.json()
        except Exception:
            pass

    def _gpu_score(self, name):
        """#14 — Score from server if available, fallback to local table."""
        # Check server scores first
        for key, score in self._server_scores.items():
            if key in name:
                return score
        return gpu_compute_score(name)

    def run(self):
        try:
            import pynvml
            pynvml.nvmlInit()
            has_gpu = True
            gpu_count = pynvml.nvmlDeviceGetCount()
        except Exception:
            has_gpu = False
            gpu_count = 0

        # #14 — try fetching scores from server on startup
        self._fetch_server_scores()

        while self._running:
            try:
                cpu = psutil.cpu_percent()
                ram = psutil.virtual_memory().percent
                gpus = []
                total_score = 0.0

                if has_gpu and gpu_count > 0:
                    for i in range(gpu_count):
                        try:
                            h = pynvml.nvmlDeviceGetHandleByIndex(i)
                            name = pynvml.nvmlDeviceGetName(h)
                            if isinstance(name, bytes): name = name.decode()

                            util = pynvml.nvmlDeviceGetUtilizationRates(h)
                            mem = pynvml.nvmlDeviceGetMemoryInfo(h)
                            temp = pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU)
                            try: fan = pynvml.nvmlDeviceGetFanSpeed(h)
                            except Exception: fan = 0
                            try: power = pynvml.nvmlDeviceGetPowerUsage(h) / 1000.0
                            except Exception: power = 0

                            score = self._gpu_score(name)
                            total_score += score
                            gpus.append({
                                "index": i, "name": name,
                                "load": util.gpu,
                                "vram_pct": round((mem.used / mem.total) * 100, 1),
                                "vram_used_gb": round(mem.used / (1024**3), 1),
                                "vram_total_gb": round(mem.total / (1024**3), 1),
                                "temp": temp, "fan": fan,
                                "power": round(power, 1),
                                "score": score,
                            })
                        except Exception as e:
                            log.debug(f"GPU {i} read error: {e}")

                if not gpus:
                    total_score = 1.0

                self.hw_sig.emit({
                    "cpu": cpu, "ram": ram,
                    "has_gpu": has_gpu and len(gpus) > 0,
                    "gpu_count": len(gpus),
                    "score": total_score,
                    "gpus": gpus,
                })

                # Hardware protection enforcement
                cfg = load_config()
                temp_limit = cfg.get("temp_limit", 85)
                power_limit_pct = cfg.get("power_limit_pct", 100)
                vram_reserve_gb = cfg.get("vram_reserve_gb", 1)
                for g in gpus:
                    if g["temp"] >= temp_limit:
                        self.protection_sig.emit(f"GPU {g['name']} temperature {g['temp']}°C exceeds limit ({temp_limit}°C)")
                        break
                    vram_free_gb = g["vram_total_gb"] - g["vram_used_gb"]
                    if vram_free_gb < vram_reserve_gb:
                        self.protection_sig.emit(f"GPU {g['name']} free VRAM {vram_free_gb:.1f}GB below reserve ({vram_reserve_gb}GB)")
                        break
                    if power_limit_pct < 100 and g["load"] > power_limit_pct:
                        self.protection_sig.emit(f"GPU {g['name']} load {g['load']}% exceeds power limit ({power_limit_pct}%)")
                        break
            except Exception as e:
                log.warning(f"Hardware poll error: {e}")
            for _ in range(4):
                if not self._running: return
                time.sleep(0.5)

    def stop(self):
        self._running = False


# --- ConnectionChecker (#11 — real server status) ---
class ConnectionChecker(QThread):
    status_sig = pyqtSignal(bool)  # True=connected, False=disconnected

    def __init__(self):
        super().__init__()
        self._running = True

    def run(self):
        while self._running:
            try:
                r = requests.get(f"http://{FORCE_MASTER_IP}:5000/api/config/public_key", timeout=3)
                self.status_sig.emit(r.status_code == 200)
            except Exception:
                self.status_sig.emit(False)
            for _ in range(20):
                if not self._running: return
                time.sleep(0.5)

    def stop(self):
        self._running = False


# --- UTILITY ---

def bar_color(pct):
    """Return contextual color based on percentage level."""
    if pct < 60: return COLORS['brand']
    elif pct < 80: return COLORS['warning']
    else: return COLORS['danger']

def temp_color(temp):
    """Return contextual color based on temperature."""
    if temp < 70: return COLORS['brand']
    elif temp < 85: return COLORS['warning']
    else: return COLORS['danger']

# ── Unified GPU score table ──
# Ordered most-specific first so partial matches don't collide (e.g. "4070 Ti" before "4070").
# Score reflects relative training throughput (FP16 TFLOPS × memory bandwidth factor).
_GPU_SCORE_TABLE = [
    # Data-center / workstation
    ("H200",  400), ("H100",  300), ("A100 80GB", 150), ("A100",  120),
    ("L40S",  110), ("L40",   100), ("A6000",  90), ("A5500",  85),
    ("A5000",  80), ("A4500",  65), ("A4000",  55), ("A2000",  25),
    ("V100",   50), ("T4",     20), ("P100",   40), ("P40",    30),
    # RTX 50-series
    ("5090",  120), ("5080",   85), ("5070 Ti", 65), ("5070",   45),
    ("5060 Ti", 40), ("5060",  30),
    # RTX 40-series
    ("4090",   60), ("4080 SUPER", 50), ("4080",   45),
    ("4070 Ti SUPER", 42), ("4070 Ti", 40), ("4070 SUPER", 38), ("4070",   35),
    ("4060 Ti", 28), ("4060",   25), ("4050",   18),
    # RTX 30-series
    ("3090 Ti", 35), ("3090",   30), ("3080 Ti", 28), ("3080",   25),
    ("3070 Ti", 22), ("3070",   20), ("3060 Ti", 18), ("3060",   15), ("3050", 8),
    # RTX 20-series
    ("2080 Ti", 20), ("2080 SUPER", 18), ("2080",   16),
    ("2070 SUPER", 14), ("2070",   12), ("2060 SUPER", 11), ("2060",   10),
    # GTX 16-series
    ("1660 Ti", 8), ("1660 SUPER", 8), ("1660",    7),
    ("1650 Ti", 5), ("1650 SUPER", 6), ("1650",    5),
    # GTX 10-series
    ("1080 Ti", 12), ("1080",   10), ("1070 Ti", 8), ("1070",   7),
    # AMD Instinct (data center)
    ("MI300X", 500), ("MI300A", 380), ("MI250X", 150), ("MI250", 140),
    ("MI210",  80), ("MI100",  80),
    # AMD RDNA 3
    ("7900 XTX", 40), ("7900 XT", 35), ("7900 GRE", 30),
    ("7800 XT", 25), ("7700 XT", 20), ("7600 XT", 12), ("7600", 10),
    # AMD RDNA 2
    ("6950 XT", 18), ("6900 XT", 17), ("6800 XT", 15), ("6800", 12),
    ("6700 XT", 10), ("6650 XT", 8), ("6600 XT", 7), ("6600", 6),
    # Intel Arc
    ("Arc B580", 9), ("Arc B570", 7),
    ("Arc A770", 12), ("Arc A750", 10), ("Arc A580", 7),
    # Apple Silicon (MPS)
    ("Apple M4 Ultra", 30), ("Apple M4 Max", 20), ("Apple M4 Pro", 15), ("Apple M4", 12),
    ("Apple M3 Ultra", 25), ("Apple M3 Max", 18), ("Apple M3 Pro", 12), ("Apple M3", 10),
    ("Apple M2 Ultra", 20), ("Apple M2 Max", 14), ("Apple M2 Pro", 8), ("Apple M2", 6),
    ("Apple M1 Ultra", 16), ("Apple M1 Max", 10), ("Apple M1 Pro", 5), ("Apple M1", 4),
    # Qualcomm
    ("Snapdragon X Elite", 3), ("Snapdragon X Plus", 2),
]

# ── User-friendly error messages ──
_FRIENDLY_ERRORS = {
    "connection refused": "Cannot reach the Elysium server. Check your internet connection.",
    "connection error": "Cannot reach the Elysium server. Check your internet connection.",
    "connect timeout": "The server is taking too long to respond. Please try again.",
    "read timeout": "The server is taking too long to respond. Please try again.",
    "request timed out": "The server is taking too long to respond. Please try again.",
    "timeout": "The server is taking too long to respond. Please try again.",
    "invalid credentials": "Wrong email or password. Please try again.",
    "login failed": "Wrong email or password. Please try again.",
    "registration failed": "Could not create your account. Please try again.",
    "master key fetch failed": "Cannot reach the Elysium server. Please try again later.",
    "email already": "This email is already registered. Try logging in instead.",
    "403": "Access denied. Please check your credentials.",
    "500": "Something went wrong on our end. Please try again later.",
    "502": "The server is temporarily unavailable. Please try again in a moment.",
    "503": "The server is under maintenance. Please try again later.",
    "network": "Network error. Check your internet connection.",
}

def friendly_error(raw_msg):
    """Convert technical error messages to user-friendly language."""
    msg_lower = str(raw_msg).lower()
    for pattern, friendly in _FRIENDLY_ERRORS.items():
        if pattern in msg_lower:
            return friendly
    return "Something went wrong. Please try again."

def _set_tooltip(widget, text):
    """Apply a styled tooltip to a QWidget."""
    widget.setToolTip(text)
    widget.setStyleSheet(widget.styleSheet() + f"""
        QToolTip {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_primary']};
                    border: 1px solid {COLORS['border']}; border-radius: 6px;
                    padding: 8px 12px; font-size: 12px; }}
    """)

def gpu_compute_score(name, vram_mb=0):
    """Return a compute score for a GPU by name, with VRAM-based fallback."""
    upper = name.upper()
    for pattern, score in _GPU_SCORE_TABLE:
        if pattern.upper() in upper:
            return float(score)
    # VRAM-based fallback for unknown GPUs
    if vram_mb >= 24000: return 30.0
    if vram_mb >= 16000: return 20.0
    if vram_mb >= 8000:  return 12.0
    if vram_mb >= 4000:  return 5.0
    if vram_mb > 0:      return 3.0
    return 1.0

# Profitability estimation: $ per score-point per hour
PROFITABILITY_RATE = 0.002


# --- Mini Earnings Chart (#15) ---
class EarningsChart(QWidget):
    """Simple sparkline chart drawn with QPainter."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._data = []
        self.setFixedHeight(60)
        self.setMinimumWidth(200)

    def add_point(self, value):
        self._data.append(value)
        if len(self._data) > 60:
            self._data = self._data[-60:]
        self.update()

    def paintEvent(self, event):
        if len(self._data) < 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        pad = 4

        mn = min(self._data)
        mx = max(self._data)
        rng = mx - mn if mx != mn else 1.0

        # Draw fill
        path = QPainterPath()
        step = (w - 2 * pad) / (len(self._data) - 1)
        points = []
        for i, v in enumerate(self._data):
            x = pad + i * step
            y = h - pad - ((v - mn) / rng) * (h - 2 * pad)
            points.append((x, y))

        path.moveTo(points[0][0], h)
        for x, y in points:
            path.lineTo(x, y)
        path.lineTo(points[-1][0], h)
        path.closeSubpath()

        fill_color = QColor(16, 185, 129, 30)
        painter.fillPath(path, fill_color)

        # Draw line
        pen = QPen(QColor(16, 185, 129), 2)
        painter.setPen(pen)
        for i in range(len(points) - 1):
            painter.drawLine(int(points[i][0]), int(points[i][1]),
                           int(points[i+1][0]), int(points[i+1][1]))
        painter.end()


class MiniSparkline(QWidget):
    """Tiny sparkline for GPU temp/load history in hardware cards."""
    def __init__(self, color=None, parent=None):
        super().__init__(parent)
        self._data = []
        self._color = color or QColor(16, 185, 129)
        self.setFixedHeight(40)
        self.setMinimumWidth(80)

    def add_point(self, value):
        self._data.append(value)
        if len(self._data) > 30:
            self._data = self._data[-30:]
        self.update()

    def paintEvent(self, event):
        if len(self._data) < 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        pad = 2
        mn = min(self._data)
        mx = max(self._data)
        rng = mx - mn if mx != mn else 1.0
        points = []
        step = (w - 2 * pad) / (len(self._data) - 1)
        for i, v in enumerate(self._data):
            x = pad + i * step
            y = h - pad - ((v - mn) / rng) * (h - 2 * pad)
            points.append((x, y))
        path = QPainterPath()
        path.moveTo(points[0][0], h)
        for x, y in points:
            path.lineTo(x, y)
        path.lineTo(points[-1][0], h)
        path.closeSubpath()
        fill = QColor(self._color)
        fill.setAlpha(25)
        painter.fillPath(path, fill)
        pen = QPen(self._color, 1.5)
        painter.setPen(pen)
        for i in range(len(points) - 1):
            painter.drawLine(int(points[i][0]), int(points[i][1]),
                           int(points[i+1][0]), int(points[i+1][1]))
        painter.end()


# --- Animated Spinner Widget ---
class AnimatedSpinner(QWidget):
    """Minimal rotating arc spinner for loading states."""
    def __init__(self, size=20, color=None, parent=None):
        super().__init__(parent)
        self._angle = 0
        self._color = color or QColor(255, 255, 255)
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._rotate)

    def start(self):
        self._timer.start(16)  # ~60fps
        self.show()

    def stop(self):
        self._timer.stop()
        self.hide()

    def _rotate(self):
        self._angle = (self._angle + 6) % 360
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(self._color, 2.5, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        margin = 3
        rect = QRectF(margin, margin, self.width() - 2 * margin, self.height() - 2 * margin)
        p.drawArc(rect, int(self._angle * 16), int(270 * 16))
        # Draw faded tail
        tail_pen = QPen(QColor(self._color.red(), self._color.green(), self._color.blue(), 60), 2.5, Qt.SolidLine, Qt.RoundCap)
        p.setPen(tail_pen)
        p.drawArc(rect, int((self._angle + 270) * 16), int(90 * 16))
        p.end()


# --- Pulsing Glow Ring Button ---
class NodeButton(QWidget):
    """Start/Stop button with animated glow ring and spinning-up state."""
    clicked = pyqtSignal()
    progress_sig = pyqtSignal(float)  # emits 0.0→1.0 during SPINNING_UP

    # States: standby, spinning_up, online
    STANDBY = 0
    SPINNING_UP = 1
    ONLINE = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(200, 200)
        self.setCursor(Qt.PointingHandCursor)
        self._state = self.STANDBY
        self._angle = 0          # ring rotation
        self._pulse = 0.0        # 0..1 pulse phase
        self._pulse_dir = 1
        self._spin_angle = 0     # spinning-up arc
        self._spin_progress = 0.0
        self._frame = 0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)  # 60fps

    def set_state(self, state):
        self._state = state
        if state == self.SPINNING_UP:
            self._spin_progress = 0.0
        self.update()

    def _tick(self):
        self._frame += 1
        if self._state == self.STANDBY:
            # Gentle pulse: glow ring breathes in and out
            self._pulse += 0.015 * self._pulse_dir
            if self._pulse >= 1.0:
                self._pulse_dir = -1
            elif self._pulse <= 0.0:
                self._pulse_dir = 1
        elif self._state == self.SPINNING_UP:
            self._spin_angle = (self._spin_angle + 8) % 360
            self._spin_progress = min(1.0, self._spin_progress + 0.008)
            self.progress_sig.emit(self._spin_progress)
            if self._spin_progress >= 1.0:
                self.set_state(self.ONLINE)
        elif self._state == self.ONLINE:
            self._angle = (self._angle + 1) % 360
            self._pulse += 0.02 * self._pulse_dir
            if self._pulse >= 1.0:
                self._pulse_dir = -1
            elif self._pulse <= 0.0:
                self._pulse_dir = 1
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.width() / 2, self.height() / 2
        brand = QColor(16, 185, 129)
        info = QColor(9, 105, 218)
        danger = QColor(248, 81, 73)

        if self._state == self.STANDBY:
            # Outer glow ring — breathing pulse
            glow_alpha = int(20 + 35 * self._pulse)
            glow_radius = 72 + 8 * self._pulse
            for i in range(3):
                r = glow_radius + i * 4
                c = QColor(brand)
                c.setAlpha(max(0, glow_alpha - i * 10))
                pen = QPen(c, 2.0 - i * 0.5)
                p.setPen(pen)
                p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

            # Inner circle (button)
            gradient = QLinearGradient(cx - 46, cy - 46, cx + 46, cy + 46)
            gradient.setColorAt(0, brand)
            gradient.setColorAt(1, QColor(5, 150, 105))
            p.setPen(Qt.NoPen)
            p.setBrush(gradient)
            p.drawEllipse(QRectF(cx - 46, cy - 46, 92, 92))

            # Play triangle — large, centered, unmistakable
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255))
            tri = QPainterPath()
            tri.moveTo(cx - 12, cy - 18)
            tri.lineTo(cx - 12, cy + 18)
            tri.lineTo(cx + 18, cy)
            tri.closeSubpath()
            p.drawPath(tri)

        elif self._state == self.SPINNING_UP:
            # Spinning arcs
            for i in range(3):
                c = QColor(brand)
                c.setAlpha(80 - i * 20)
                pen = QPen(c, 3.0 - i * 0.8, Qt.SolidLine, Qt.RoundCap)
                p.setPen(pen)
                r = 68 + i * 6
                arc_rect = QRectF(cx - r, cy - r, r * 2, r * 2)
                offset = i * 120
                p.drawArc(arc_rect, int((self._spin_angle + offset) * 16), int(90 * 16))

            # Progress ring filling up
            prog_pen = QPen(brand, 4, Qt.SolidLine, Qt.RoundCap)
            p.setPen(prog_pen)
            prog_rect = QRectF(cx - 56, cy - 56, 112, 112)
            p.drawArc(prog_rect, 90 * 16, int(-self._spin_progress * 360 * 16))

            # Inner circle with pulsing brand dot
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS['bg_tertiary']))
            p.drawEllipse(QRectF(cx - 42, cy - 42, 84, 84))

            # Pulsing dot in center
            dot_r = 8 + 3 * math.sin(self._frame * 0.1)
            dot_c = QColor(brand)
            dot_c.setAlpha(int(120 + 80 * math.sin(self._frame * 0.1)))
            p.setBrush(dot_c)
            p.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))

        elif self._state == self.ONLINE:
            # Circle background
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS['bg_tertiary']))
            p.drawEllipse(QRectF(cx - 46, cy - 46, 92, 92))

            # Stop square — bold, obvious
            p.setPen(Qt.NoPen)
            p.setBrush(danger)
            sq = 20
            p.drawRoundedRect(QRectF(cx - sq / 2, cy - sq / 2, sq, sq), 3, 3)

        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # Check if click is inside the central circle
            cx, cy = self.width() / 2, self.height() / 2
            dx, dy = event.pos().x() - cx, event.pos().y() - cy
            if dx * dx + dy * dy <= 50 * 50:
                self.clicked.emit()


# --- Empty State Widget ---
class EmptyStateWidget(QWidget):
    """Static empty state with wallet icon and text."""
    def __init__(self, title="No activity yet", subtitle="Start your node to begin earning", parent=None):
        super().__init__(parent)
        self._title = title
        self._subtitle = subtitle
        self.setMinimumHeight(160)
        self.setMinimumWidth(240)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2 - 12

        brand = QColor(16, 185, 129)

        # Wallet body
        wallet_w, wallet_h = 48, 34
        wx, wy = cx - wallet_w / 2, cy - wallet_h / 2
        wallet_fill = QColor(brand)
        wallet_fill.setAlpha(40)
        p.setPen(QPen(brand, 1.5))
        p.setBrush(wallet_fill)
        p.drawRoundedRect(QRectF(wx, wy, wallet_w, wallet_h), 8, 8)

        # Clasp
        clasp = QColor(brand)
        clasp.setAlpha(90)
        p.setBrush(clasp)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(cx + 9, cy - 6, 15, 12), 3, 3)

        # Coin
        p.setPen(QPen(QColor(255, 255, 255, 180), 1.5))
        p.setBrush(brand)
        p.drawEllipse(QRectF(cx + 12, cy - 4, 8, 8))

        # Title
        p.setPen(QColor(COLORS['text_secondary']))
        p.setFont(QFont("Segoe UI", 12, QFont.DemiBold))
        p.drawText(QRectF(0, cy + 30, w, 22), Qt.AlignCenter, self._title)

        # Subtitle
        p.setPen(QColor(COLORS['text_muted']))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(0, cy + 50, w, 20), Qt.AlignCenter, self._subtitle)

        p.end()


def _make_scroll_area():
    """Create a styled QScrollArea for tab content."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setStyleSheet(f"""
        QScrollArea {{ background: transparent; border: none; }}
        QScrollBar:vertical {{ background: {COLORS['bg_primary']}; width: 6px; border: none; }}
        QScrollBar::handle:vertical {{ background: {COLORS['border']}; border-radius: 3px; min-height: 30px; }}
        QScrollBar::handle:vertical:hover {{ background: {COLORS['border_hover']}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    """)
    return scroll


# --- UI COMPONENTS ---

class ModernCard(QFrame):
    def __init__(self, parent=None, color=None):
        super().__init__(parent)
        self._accent = None  # None, QColor, or list of (pos, QColor) for gradient
        bg = color or COLORS['bg_secondary']
        self.setStyleSheet(f"background-color: {bg}; border: 1px solid {COLORS['border']}; border-radius: 12px;")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(16); shadow.setXOffset(0); shadow.setYOffset(3)
        shadow_alpha = 50 if load_config().get("theme", "light") == "dark" else 18
        shadow.setColor(QColor(0, 0, 0, shadow_alpha))
        self.setGraphicsEffect(shadow)

    def set_accent(self, colors):
        """Set accent line: list of (pos, QColor) for gradient, QColor for solid, or None."""
        self._accent = colors
        self._accent_progress = 1.0  # full width by default
        self.update()

    def set_accent_progress(self, progress):
        """Set how much of the accent bar to show (0.0 to 1.0), left-to-right."""
        self._accent_progress = max(0.0, min(1.0, progress))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._accent is not None:
            progress = getattr(self, '_accent_progress', 1.0)
            if progress <= 0:
                return
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 11, 11)
            p.setClipPath(clip)
            full_w = self.width() - 2
            bar_w = full_w * progress
            r = QRectF(1, 1, bar_w, 3)
            if isinstance(self._accent, list):
                g = QLinearGradient(1, 0, 1 + full_w, 0)
                for pos, col in self._accent:
                    g.setColorAt(pos, col)
                p.fillRect(r, g)
            else:
                p.fillRect(r, self._accent)
            p.end()

class AccentFrame(QFrame):
    """QFrame that paints a gradient accent line at the top, clipped to its border-radius."""
    def __init__(self, radius=8, parent=None):
        super().__init__(parent)
        self._accent_radius = radius
        self._accent_colors = None

    def set_accent(self, colors):
        """Set gradient stops: list of (pos, QColor), or None to remove."""
        self._accent_colors = colors
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._accent_colors:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            r = self._accent_radius - 1
            clip.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), r, r)
            p.setClipPath(clip)
            rect = QRectF(1, 1, self.width() - 2, 3)
            g = QLinearGradient(rect.left(), 0, rect.right(), 0)
            for pos, col in self._accent_colors:
                g.setColorAt(pos, col)
            p.fillRect(rect, g)
            p.end()

class TitleBar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self._parent = parent
        self.setFixedHeight(46)
        self._apply_style()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 8, 0)
        layout.setSpacing(0)

        # Brand
        self.logo = QLabel("ELYSIUM")
        self.logo.setStyleSheet(f"color: {COLORS['text_primary']}; font-weight: 700; font-size: 12px; letter-spacing: 2px; border: none;")
        layout.addWidget(self.logo)

        layout.addStretch()

        self.version = QLabel(f"v{APP_VERSION}")
        self.version.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; border: none;")
        layout.addWidget(self.version)

        layout.addSpacing(20)

        # Window control buttons — use simple text chars that render everywhere
        self.btn_min = QPushButton("\u2013")  # EN DASH
        self.btn_min.setFixedSize(40, 30)
        self.btn_min.setCursor(Qt.PointingHandCursor)
        self.btn_min.clicked.connect(self._parent.showMinimized)

        self.btn_max = QPushButton("\u25A1")  # WHITE SQUARE
        self.btn_max.setFixedSize(40, 30)
        self.btn_max.setCursor(Qt.PointingHandCursor)
        self.btn_max.clicked.connect(self.toggle_max)

        self.btn_close = QPushButton("\u00D7")  # MULTIPLICATION SIGN
        self.btn_close.setFixedSize(40, 30)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.clicked.connect(self._parent.close)

        self._apply_btn_styles()

        layout.addWidget(self.btn_min)
        layout.addWidget(self.btn_max)
        layout.addWidget(self.btn_close)

    def _apply_style(self):
        self.setStyleSheet(f"background-color: {COLORS['bg_secondary']}; border: none; border-bottom: 1px solid {COLORS['border']};")

    def _apply_btn_styles(self):
        base = f"""
            QPushButton {{
                background: transparent; border: none;
                font-size: 14px; color: {COLORS['text_muted']};
                border-radius: 4px;
            }}
            QPushButton:hover {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_primary']}; }}
        """
        self.btn_min.setStyleSheet(base)
        self.btn_max.setStyleSheet(base)
        self.btn_close.setStyleSheet(f"""
            QPushButton {{
                background: transparent; border: none;
                font-size: 16px; color: {COLORS['text_muted']};
                border-radius: 4px;
            }}
            QPushButton:hover {{ background: {COLORS['danger']}; color: #FFFFFF; }}
        """)

    def update_theme(self):
        self._apply_style()
        self._apply_btn_styles()
        self.logo.setStyleSheet(f"color: {COLORS['text_primary']}; font-weight: 700; font-size: 12px; letter-spacing: 2px; border: none;")
        self.version.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; border: none;")

    def toggle_max(self):
        if self._parent.isMaximized():
            self._parent.showNormal()
            self.btn_max.setText("\u25A1")
        else:
            self._parent.showMaximized()
            self.btn_max.setText("\u25A0")

class AuthInput(QLineEdit):
    def __init__(self, placeholder, echo=QLineEdit.Normal):
        super().__init__()
        self._is_password = (echo == QLineEdit.Password)
        self.setPlaceholderText(placeholder)
        self.setEchoMode(echo)
        self.setFixedHeight(46)
        # #18 — password visibility toggle
        right_pad = "40px" if self._is_password else "16px"
        self.setStyleSheet(f"""
            QLineEdit {{
                background-color: {COLORS['bg_input']};
                border: 1px solid {COLORS['border']};
                border-radius: 10px;
                color: {COLORS['text_primary']};
                padding: 0 {right_pad} 0 16px;
                font-size: 14px;
                selection-background-color: {COLORS['brand']};
            }}
            QLineEdit:focus {{
                border: 1px solid {COLORS['brand']};
                background-color: {COLORS['bg_tertiary']};
            }}
            QLineEdit::placeholder {{
                color: {COLORS['text_muted']};
            }}
        """)
        if self._is_password:
            self._toggle_btn = QPushButton("\u25CF\u25CF\u25CF", self)
            self._toggle_btn.setFixedSize(30, 30)
            self._toggle_btn.setCursor(Qt.PointingHandCursor)
            self._toggle_btn.setStyleSheet(f"QPushButton {{ background: transparent; border: none; color: {COLORS['text_muted']}; font-size: 10px; }} QPushButton:hover {{ color: {COLORS['text_primary']}; }}")
            self._toggle_btn.clicked.connect(self._toggle_visibility)
            self._visible = False

    def _toggle_visibility(self):
        self._visible = not self._visible
        self.setEchoMode(QLineEdit.Normal if self._visible else QLineEdit.Password)
        self._toggle_btn.setText("ABC" if self._visible else "\u25CF\u25CF\u25CF")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._is_password:
            self._toggle_btn.move(self.width() - 36, (self.height() - 30) // 2)

class AuthButton(QPushButton):
    def __init__(self, text, primary=True):
        super().__init__(text)
        self.setFixedHeight(46)
        self.setCursor(Qt.PointingHandCursor)
        if primary:
            self.setStyleSheet(f"""
                QPushButton {{
                    background-color: {COLORS['brand']};
                    color: #FFFFFF;
                    border: none;
                    border-radius: 10px;
                    font-weight: 700;
                    font-size: 14px;
                    letter-spacing: 0.5px;
                }}
                QPushButton:hover {{ background-color: {COLORS['brand_hover']}; }}
                QPushButton:pressed {{ background-color: {COLORS['brand_hover']}; }}
                QPushButton:disabled {{ background-color: {COLORS['bg_tertiary']}; color: {COLORS['text_muted']}; }}
            """)
        else:
            self.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: {COLORS['text_secondary']};
                    border: none;
                    font-size: 12px;
                }}
                QPushButton:hover {{ color: {COLORS['brand']}; }}
            """)

class SidebarButton(QPushButton):
    def __init__(self, text, active=False):
        super().__init__(text)
        self.setFixedHeight(38)
        self.setCursor(Qt.PointingHandCursor)
        self.update_style(active)

    def update_style(self, active):
        if active:
            self.setStyleSheet(f"""
                QPushButton {{
                    background-color: {COLORS['brand_subtle']};
                    color: {COLORS['brand']};
                    border: none;
                    border-left: 3px solid {COLORS['brand']};
                    border-radius: 8px;
                    text-align: left;
                    padding-left: 15px;
                    font-weight: 700;
                    font-size: 14px;
                }}
            """)
        else:
            self.setStyleSheet(f"""
                QPushButton {{
                    background-color: transparent;
                    color: {COLORS['text_secondary']};
                    border: none;
                    border-radius: 8px;
                    text-align: left;
                    padding-left: 18px;
                    font-size: 14px;
                }}
                QPushButton:hover {{ background-color: {COLORS['bg_hover']}; color: {COLORS['text_primary']}; }}
            """)

# --- AUTH WIDGETS (LOGIN/REGISTER) ---

class LoginWidget(QWidget):
    switch_signal = pyqtSignal()
    success_signal = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        l = QVBoxLayout(self)
        l.setAlignment(Qt.AlignCenter)

        # Responsive card — max width, flexible height
        card = ModernCard()
        card.setMaximumWidth(440)
        card.setMinimumWidth(360)
        cl = QVBoxLayout(card)
        cl.setSpacing(12)
        cl.setContentsMargins(40, 32, 40, 28)

        # Logo image
        logo_path = EXEC_DIR / "images" / "els_logo_cropped.png"
        if logo_path.exists():
            logo_img = QLabel()
            logo_img.setPixmap(QIcon(str(logo_path)).pixmap(QSize(48, 48)))
            logo_img.setAlignment(Qt.AlignCenter)
            logo_img.setStyleSheet("border: none;")
            cl.addWidget(logo_img)

        # Brand name
        brand = QLabel("ELYSIUM")
        brand.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 12px; font-weight: 700; letter-spacing: 2px; border: none;")
        brand.setAlignment(Qt.AlignCenter)
        cl.addWidget(brand)
        cl.addSpacing(8)

        # Title
        title = QLabel("Welcome Back")
        title.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        title.setAlignment(Qt.AlignCenter)
        cl.addWidget(title)

        sub = QLabel("Sign in to your compute node")
        sub.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px; border: none;")
        sub.setAlignment(Qt.AlignCenter)
        cl.addWidget(sub)

        cl.addSpacing(12)

        self.email = AuthInput("Email Address")
        self.password = AuthInput("Password", QLineEdit.Password)

        saved_email = load_config().get("user_email", "")
        if saved_email: self.email.setText(saved_email)

        cl.addWidget(self.email)
        cl.addWidget(self.password)

        # Remember + Forgot on same row
        row_rf = QHBoxLayout()
        self.chk_remember = QCheckBox("Remember Me")
        self.chk_remember.setStyleSheet(f"""
            QCheckBox {{ color: {COLORS['text_secondary']}; font-size: 12px; border: none; spacing: 8px; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {COLORS['border']}; background: {COLORS['bg_input']}; }}
            QCheckBox::indicator:checked {{ background: {COLORS['brand']}; border-color: {COLORS['brand']}; }}
        """)
        if saved_email: self.chk_remember.setChecked(True)
        row_rf.addWidget(self.chk_remember)
        row_rf.addStretch()

        self.forgot_link = QPushButton("Forgot password?")
        self.forgot_link.setCursor(Qt.PointingHandCursor)
        self.forgot_link.setStyleSheet(f"QPushButton {{ color: {COLORS['text_muted']}; background: transparent; border: none; font-size: 12px; }} QPushButton:hover {{ color: {COLORS['brand']}; }}")
        self.forgot_link.clicked.connect(self._on_forgot_password)
        row_rf.addWidget(self.forgot_link)
        cl.addLayout(row_rf)

        # Error label
        self.error_row = QWidget()
        self.error_row.setStyleSheet("border: none; background: transparent;")
        err_layout = QHBoxLayout(self.error_row)
        err_layout.setContentsMargins(0, 0, 0, 0)
        err_layout.setSpacing(4)
        self.error_label = QLabel("")
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px; border: none;")
        self.error_label.setAlignment(Qt.AlignCenter)
        err_layout.addWidget(self.error_label, 1)
        self.error_close = QPushButton("\u2715")
        self.error_close.setFixedSize(20, 20)
        self.error_close.setStyleSheet(f"QPushButton {{ color: {COLORS['danger']}; background: transparent; border: none; font-size: 12px; font-weight: 700; }} QPushButton:hover {{ color: {COLORS['text_primary']}; }}")
        self.error_close.clicked.connect(lambda: self.error_label.clear())
        self.error_close.hide()
        err_layout.addWidget(self.error_close)
        cl.addWidget(self.error_row)

        # Sign In button with spinner
        self.btn = AuthButton("Sign In")
        self.btn.clicked.connect(self.do_login)
        self._spinner = AnimatedSpinner(size=20, color=QColor(255, 255, 255))
        self._spinner.hide()
        cl.addWidget(self.btn)

        cl.addSpacing(4)

        # Divider
        div_row = QHBoxLayout()
        div_row.setSpacing(12)
        div_line1 = QFrame(); div_line1.setFixedHeight(1)
        div_line1.setStyleSheet(f"background: {COLORS['border']}; border: none;")
        div_line2 = QFrame(); div_line2.setFixedHeight(1)
        div_line2.setStyleSheet(f"background: {COLORS['border']}; border: none;")
        div_text = QLabel("or")
        div_text.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        div_row.addWidget(div_line1, 1)
        div_row.addWidget(div_text)
        div_row.addWidget(div_line2, 1)
        cl.addLayout(div_row)

        cl.addSpacing(4)

        self.switch = AuthButton("Create an account", False)
        self.switch.clicked.connect(self.switch_signal.emit)
        cl.addWidget(self.switch)

        cl.addSpacing(8)

        # Trust indicators
        trust_bar = QHBoxLayout()
        trust_bar.setSpacing(16)
        trust_bar.addStretch()
        for icon, text in [("\u25C6", "Encrypted"), ("\u2B21", "Decentralized"), ("\u2713", "Verified")]:
            lbl = QLabel(f"{icon}  {text}")
            lbl.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; border: none;")
            trust_bar.addWidget(lbl)
        trust_bar.addStretch()
        cl.addLayout(trust_bar)

        l.addWidget(card)

    def _on_forgot_password(self, link=None):
        import webbrowser
        webbrowser.open(f"http://{FORCE_MASTER_IP}:5000/forgot-password")

    def do_login(self):
        email = self.email.text().strip()
        password = self.password.text()
        if not email or not password: return

        # Email validation
        import re
        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            self.error_label.setText("Please enter a valid email address")
            return

        if self.chk_remember.isChecked(): save_config("user_email", email)
        else: save_config("user_email", "")

        self.email.setEnabled(False)
        self.password.setEnabled(False)
        self.btn.setEnabled(False)
        self.btn.setText("  Signing in...")
        self.error_label.clear()
        self.error_close.hide()

        # Show spinner overlaid on the button
        self._spinner.setParent(self.btn)
        self._spinner.move(16, (self.btn.height() - 20) // 2)
        self._spinner.start()

        # #1 — async login via AuthWorker
        url = f"http://{FORCE_MASTER_IP}:5000/api/node/auth/login"
        self._auth_worker = AuthWorker(url, {"email": email, "password": password})
        self._auth_worker.success.connect(self._on_login_result)
        self._auth_worker.error.connect(self._on_login_error)
        self._auth_worker.start()

    def _show_error(self, msg):
        self.error_label.setText(msg)
        self.error_close.show()

    def _on_login_result(self, resp):
        if resp.get('_status_code') == 200:
            if 'wallet_id' in resp: save_config("wallet_id", resp['wallet_id'])
            self.success_signal.emit()
        else:
            msg = resp.get("message", "Invalid credentials")
            self._show_error(friendly_error(msg))
        self._reset_login_ui()

    def _on_login_error(self, msg):
        self._show_error(friendly_error(msg))
        self._reset_login_ui()

    def _reset_login_ui(self):
        self._spinner.stop()
        self.email.setEnabled(True)
        self.password.setEnabled(True)
        self.btn.setEnabled(True)
        self.btn.setText("Sign In")

class RegisterWidget(QWidget):
    switch_signal = pyqtSignal()
    success_signal = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        l = QVBoxLayout(self)
        l.setAlignment(Qt.AlignCenter)

        # Brand mark
        brand = QLabel("\u2B22  ELYSIUM")
        brand.setStyleSheet(f"color: {COLORS['brand']}; font-size: 14px; font-weight: 700; letter-spacing: 2px; border: none;")
        brand.setAlignment(Qt.AlignCenter)
        l.addWidget(brand)
        l.addSpacing(16)

        card = ModernCard()
        card.setFixedSize(420, 580)
        cl = QVBoxLayout(card)
        cl.setSpacing(12)
        cl.setContentsMargins(40, 0, 40, 32)

        # Card top accent
        accent = QFrame()
        accent.setFixedHeight(3)
        accent.setStyleSheet(f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {COLORS['brand']},stop:1 {COLORS['info']}); border: none; margin: 0; border-top-left-radius: 12px; border-top-right-radius: 12px;")
        cl.addWidget(accent)
        cl.addSpacing(20)

        logo = QLabel("Join Elysium")
        logo.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        logo.setAlignment(Qt.AlignCenter)
        cl.addWidget(logo)

        sub = QLabel("Start contributing compute power")
        sub.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px; border: none;")
        sub.setAlignment(Qt.AlignCenter)
        cl.addWidget(sub)
        cl.addSpacing(6)

        self.email = AuthInput("Email Address")
        self.password = AuthInput("Password", QLineEdit.Password)

        self.pay_method = QComboBox()
        self.pay_method.addItems(["PIX", "USDT (TRC20)", "USDT (ERC20)", "USDT (Polygon)", "BTC", "PayPal", "Bank Transfer (SWIFT)"])
        self.pay_method.setFixedHeight(46)
        self.pay_method.setStyleSheet(f"""
            QComboBox {{ background: {COLORS['bg_input']}; color: {COLORS['text_primary']}; border: 1px solid {COLORS['border']}; border-radius: 10px; padding: 0 16px; font-size: 14px; }}
            QComboBox::drop-down {{ border: none; width: 30px; }}
            QComboBox::down-arrow {{ image: none; border: none; }}
            QComboBox QAbstractItemView {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_primary']}; selection-background-color: {COLORS['brand']}; border: 1px solid {COLORS['border']}; border-radius: 8px; padding: 4px; }}
        """)

        self.pay_addr = AuthInput("Payment Address / Key")

        payout_label = QLabel("PAYOUT METHOD")
        payout_label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")

        cl.addWidget(self.email)
        cl.addWidget(self.password)

        # Password strength indicator
        self.strength_label = QLabel("")
        self.strength_label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        self.password.textChanged.connect(self._update_password_strength)
        cl.addWidget(self.strength_label)

        cl.addSpacing(4)

        # Collapsible payout section
        self.payout_toggle = QPushButton("Set up payouts (optional)  >")
        self.payout_toggle.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {COLORS['text_secondary']}; border: none;
                          font-size: 12px; text-align: left; padding: 4px 0; cursor: pointer; }}
            QPushButton:hover {{ color: {COLORS['brand']}; }}
        """)
        self.payout_toggle.setCursor(Qt.PointingHandCursor)
        self.payout_toggle.clicked.connect(self._toggle_payout)
        cl.addWidget(self.payout_toggle)

        self.payout_container = QWidget()
        payout_layout = QVBoxLayout(self.payout_container)
        payout_layout.setContentsMargins(0, 4, 0, 0)
        payout_layout.setSpacing(8)
        payout_layout.addWidget(payout_label)
        payout_layout.addWidget(self.pay_method)
        payout_layout.addWidget(self.pay_addr)
        payout_hint = QLabel("You can configure payouts later in Settings")
        payout_hint.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; border: none;")
        payout_hint.setAlignment(Qt.AlignCenter)
        payout_layout.addWidget(payout_hint)
        self.payout_container.setVisible(False)
        cl.addWidget(self.payout_container)

        # Error label
        self.error_label = QLabel("")
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px; border: none;")
        self.error_label.setAlignment(Qt.AlignCenter)
        cl.addWidget(self.error_label)

        self.btn = AuthButton("Create Account")
        self._spinner = AnimatedSpinner(size=20, color=QColor(255, 255, 255))
        self._spinner.hide()
        self.btn.clicked.connect(self.do_register)
        cl.addWidget(self.btn)

        self.switch = AuthButton("Back to Login", False)
        self.switch.clicked.connect(self.switch_signal.emit)
        cl.addWidget(self.switch)

        cl.addStretch()
        l.addWidget(card)

    def _update_password_strength(self, pwd):
        if not pwd:
            self.strength_label.setText("")
            return
        score = 0
        if len(pwd) >= 8: score += 1
        if any(c.isupper() for c in pwd): score += 1
        if any(c.isdigit() for c in pwd): score += 1
        if any(c in '!@#$%^&*()_+-=[]{}|;:,.<>?' for c in pwd): score += 1
        labels = {0: ("Very weak", COLORS['danger']), 1: ("Weak", COLORS['danger']),
                  2: ("Fair", COLORS['warning']), 3: ("Good", COLORS['info']), 4: ("Strong", COLORS['brand'])}
        text, color = labels.get(score, ("", COLORS['text_muted']))
        bar = "\u2588" * score + "\u2591" * (4 - score)
        self.strength_label.setText(f"{bar}  {text}")
        self.strength_label.setStyleSheet(f"color: {color}; font-size: 12px; border: none;")

    def do_register(self):
        email = self.email.text().strip()
        password = self.password.text()
        method = self.pay_method.currentText()
        addr = self.pay_addr.text().strip()
        if not email or not password: return

        # Email validation
        import re
        if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            self.error_label.setText("Please enter a valid email address")
            return
        # Password minimum length
        if len(password) < 6:
            self.error_label.setText("Password must be at least 6 characters")
            return

        self.email.setEnabled(False)
        self.password.setEnabled(False)
        self.pay_method.setEnabled(False)
        self.pay_addr.setEnabled(False)
        self.btn.setText("  Securing...")
        self.btn.setEnabled(False)
        self.error_label.clear()

        # Show spinner on button
        self._spinner.setParent(self.btn)
        self._spinner.move(16, (self.btn.height() - 20) // 2)
        self._spinner.start()

        # Encryption step (fast, OK on main thread)
        try:
            if not fetch_master_key(): raise Exception("Master Key Fetch Failed")
            with open("master_public_key.pem", "rb") as f: pub_pem = f.read()
            secure_id = elysium_security.generate_secure_wallet_id(method, addr, pub_pem)
        except Exception as e:
            self.error_label.setText(friendly_error(str(e)))
            self._reset_register_ui()
            return

        self._pending_secure_id = secure_id
        self._pending_email = email

        # #1 — async register via AuthWorker
        url = f"http://{FORCE_MASTER_IP}:5000/api/node/auth/signup"
        self._auth_worker = AuthWorker(url, {"email": email, "password": password, "wallet_id": secure_id})
        self._auth_worker.success.connect(self._on_register_result)
        self._auth_worker.error.connect(self._on_register_error)
        self._auth_worker.start()

    def _on_register_result(self, resp):
        if resp.get('_status_code') == 200:
            save_config("wallet_id", self._pending_secure_id)
            save_config("user_email", self._pending_email)
            if resp.get("show_verification"):
                self._show_verification_dialog(self._pending_email)
            else:
                self.success_signal.emit()
        else:
            msg = resp.get("message", "Registration failed")
            self.error_label.setText(friendly_error(msg))
        self._reset_register_ui()

    def _on_register_error(self, msg):
        self.error_label.setText(friendly_error(msg))
        self._reset_register_ui()

    def _reset_register_ui(self):
        self._spinner.stop()
        self.email.setEnabled(True)
        self.password.setEnabled(True)
        self.pay_method.setEnabled(True)
        self.pay_addr.setEnabled(True)
        self.btn.setEnabled(True)
        self.btn.setText("Create Account")

    def _toggle_payout(self):
        """Toggle visibility of the payout fields."""
        visible = not self.payout_container.isVisible()
        self.payout_container.setVisible(visible)
        self.payout_toggle.setText("Set up payouts (optional)  v" if visible else "Set up payouts (optional)  >")

    def _show_verification_dialog(self, email):
        """Show a dialog to enter the email verification code."""
        from PyQt5.QtWidgets import QDialog, QDialogButtonBox

        dlg = QDialog(self)
        dlg.setWindowTitle("Verify Email")
        dlg.setFixedSize(400, 240)
        dlg.setStyleSheet(f"background-color: {COLORS['bg_secondary']}; color: {COLORS['text_primary']}; border-radius: 12px;")

        layout = QVBoxLayout(dlg)
        layout.setSpacing(14)
        layout.setContentsMargins(32, 28, 32, 28)

        info = QLabel(f"A verification code was sent to\n{email}")
        info.setAlignment(Qt.AlignCenter)
        info.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px; border: none;")
        info.setWordWrap(True)
        layout.addWidget(info)

        code_input = AuthInput("6-digit verification code")
        code_input.setMaxLength(6)
        layout.addWidget(code_input)

        self._verify_error = QLabel("")
        self._verify_error.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px; border: none;")
        self._verify_error.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._verify_error)

        verify_btn = AuthButton("Verify")
        layout.addWidget(verify_btn)

        def on_verify():
            code = code_input.text().strip()
            if not code:
                return
            verify_btn.setEnabled(False)
            verify_btn.setText("Verifying...")
            vurl = f"http://{FORCE_MASTER_IP}:5000/api/node/auth/verify_code"
            self._verify_worker = AuthWorker(vurl, {"email": email, "code": code}, json_mode=True)

            def on_success(resp):
                if resp.get('_status_code') == 200:
                    dlg.accept()
                    self.success_signal.emit()
                else:
                    self._verify_error.setText(resp.get("message", "Invalid code"))
                verify_btn.setEnabled(True)
                verify_btn.setText("Verify")

            def on_error(msg):
                self._verify_error.setText(f"Error: {msg}")
                verify_btn.setEnabled(True)
                verify_btn.setText("Verify")

            self._verify_worker.success.connect(on_success)
            self._verify_worker.error.connect(on_error)
            self._verify_worker.start()

        verify_btn.clicked.connect(on_verify)
        dlg.exec_()

# --- ONBOARDING WIZARD ---

class OnboardingWizard(QWidget):
    """4-page guided onboarding for new users."""
    complete_signal = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        root = QVBoxLayout(self)
        root.setAlignment(Qt.AlignCenter)

        self.stack = QStackedWidget()
        self.stack.setFixedSize(520, 520)
        root.addWidget(self.stack, alignment=Qt.AlignCenter)

        # Step dots
        self.dots_layout = QHBoxLayout()
        self.dots_layout.setAlignment(Qt.AlignCenter)
        self.dots_layout.setSpacing(8)
        self.dots = []
        for i in range(4):
            dot = QLabel()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background: {COLORS['text_muted']}; border-radius: 4px; border: none;")
            self.dots.append(dot)
            self.dots_layout.addWidget(dot)
        root.addLayout(self.dots_layout)
        root.addSpacing(12)

        # Nav buttons
        nav = QHBoxLayout()
        nav.setAlignment(Qt.AlignCenter)
        nav.setSpacing(12)
        self.back_btn = QPushButton("Back")
        self.back_btn.setFixedSize(100, 40)
        self.back_btn.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_secondary']};
                          border: 1px solid {COLORS['border']}; border-radius: 8px; font-size: 14px; font-weight: 600; }}
            QPushButton:hover {{ background: {COLORS['bg_input']}; }}
        """)
        self.back_btn.clicked.connect(self._go_back)
        self.back_btn.setVisible(False)
        nav.addWidget(self.back_btn)

        self.next_btn = QPushButton("Get Started")
        self.next_btn.setFixedSize(160, 40)
        self.next_btn.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['brand']}; color: #fff; border: none;
                          border-radius: 8px; font-size: 14px; font-weight: 700; }}
            QPushButton:hover {{ background: {COLORS['brand_hover']}; }}
        """)
        self.next_btn.clicked.connect(self._go_next)
        nav.addWidget(self.next_btn)
        root.addLayout(nav)

        # Build pages
        self.stack.addWidget(self._build_welcome())
        self.stack.addWidget(self._build_hardware())
        self.stack.addWidget(self._build_how_it_works())
        self.stack.addWidget(self._build_ready())
        self._update_dots(0)

    def _build_welcome(self):
        page = ModernCard()
        page.setFixedSize(520, 520)
        l = QVBoxLayout(page)
        l.setContentsMargins(40, 0, 40, 24)
        l.setSpacing(12)

        accent = QFrame()
        accent.setFixedHeight(3)
        accent.setStyleSheet(f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {COLORS['brand']},stop:1 {COLORS['info']}); border: none; border-top-left-radius: 12px; border-top-right-radius: 12px;")
        l.addWidget(accent)
        l.addSpacing(20)

        brand = QLabel("\u2B22  ELYSIUM")
        brand.setStyleSheet(f"color: {COLORS['brand']}; font-size: 14px; font-weight: 700; letter-spacing: 2px; border: none;")
        brand.setAlignment(Qt.AlignCenter)
        l.addWidget(brand)
        l.addSpacing(8)

        title = QLabel("Welcome to Elysium")
        title.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        title.setAlignment(Qt.AlignCenter)
        l.addWidget(title)

        sub = QLabel("Your computer can earn money\nby helping train AI models.")
        sub.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px; border: none;")
        sub.setAlignment(Qt.AlignCenter)
        sub.setWordWrap(True)
        l.addWidget(sub)
        l.addSpacing(20)

        features = [
            ("\u26A1", "Earn Passive Income", "Your GPU works on AI tasks while you sleep"),
            ("\u2699", "Fully Automatic", "We detect your hardware and optimize everything"),
            ("\u2714", "Safe & Secure", "Your data stays private, encrypted end-to-end"),
        ]
        for icon, title_t, desc in features:
            row = QHBoxLayout()
            row.setSpacing(12)
            ic = QLabel(icon)
            ic.setStyleSheet(f"color: {COLORS['brand']}; font-size: 20px; border: none;")
            ic.setFixedWidth(30)
            row.addWidget(ic)
            col = QVBoxLayout()
            col.setSpacing(2)
            t = QLabel(title_t)
            t.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 700; border: none;")
            col.addWidget(t)
            d = QLabel(desc)
            d.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
            col.addWidget(d)
            row.addLayout(col)
            l.addLayout(row)
            l.addSpacing(4)

        l.addStretch()
        return page

    def _build_hardware(self):
        page = ModernCard()
        page.setFixedSize(520, 520)
        l = QVBoxLayout(page)
        l.setContentsMargins(40, 24, 40, 24)
        l.setSpacing(12)

        title = QLabel("Checking Your Hardware")
        title.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        title.setAlignment(Qt.AlignCenter)
        l.addWidget(title)

        sub = QLabel("We detected the following on your computer:")
        sub.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px; border: none;")
        sub.setAlignment(Qt.AlignCenter)
        l.addWidget(sub)
        l.addSpacing(20)

        self.hw_gpu_label = QLabel("Detecting...")
        self.hw_gpu_label.setStyleSheet(f"color: {COLORS['brand']}; font-size: 20px; font-weight: 700; border: none;")
        self.hw_gpu_label.setAlignment(Qt.AlignCenter)
        l.addWidget(self.hw_gpu_label)
        l.addSpacing(8)

        info_grid = QGridLayout()
        info_grid.setSpacing(8)
        labels = ["VRAM", "Performance Tier", "Est. Daily Earnings"]
        self.hw_values = []
        for i, lbl in enumerate(labels):
            k = QLabel(lbl)
            k.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; font-weight: 600; letter-spacing: 1px; border: none;")
            k.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v = QLabel("--")
            v.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
            self.hw_values.append(v)
            info_grid.addWidget(k, i, 0)
            info_grid.addWidget(v, i, 1)
        l.addLayout(info_grid)

        l.addSpacing(20)
        self.hw_status = QLabel("Hardware detection complete")
        self.hw_status.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        self.hw_status.setAlignment(Qt.AlignCenter)
        l.addWidget(self.hw_status)

        l.addStretch()
        return page

    def _build_how_it_works(self):
        page = ModernCard()
        page.setFixedSize(520, 520)
        l = QVBoxLayout(page)
        l.setContentsMargins(40, 24, 40, 24)
        l.setSpacing(12)

        title = QLabel("How Elysium Works")
        title.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        title.setAlignment(Qt.AlignCenter)
        l.addWidget(title)
        l.addSpacing(16)

        steps = [
            ("1", "Start Your Node", "Click the green Start button on your dashboard. Your GPU joins the Elysium compute network automatically."),
            ("2", "Process AI Tasks", "Companies send training and inference jobs to the network. Your GPU picks up tasks matched to its capabilities."),
            ("3", "Earn Rewards", "You earn for every task completed. Payouts are calculated based on your GPU power and time contributed."),
        ]
        for num, title_t, desc in steps:
            row = QHBoxLayout()
            row.setSpacing(16)
            circle = QLabel(num)
            circle.setFixedSize(36, 36)
            circle.setAlignment(Qt.AlignCenter)
            circle.setStyleSheet(f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {COLORS['brand']},stop:1 {COLORS['info']}); color: #fff; font-size: 14px; font-weight: 700; border-radius: 18px; border: none;")
            row.addWidget(circle)
            col = QVBoxLayout()
            col.setSpacing(4)
            t = QLabel(title_t)
            t.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 700; border: none;")
            col.addWidget(t)
            d = QLabel(desc)
            d.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
            d.setWordWrap(True)
            col.addWidget(d)
            row.addLayout(col)
            l.addLayout(row)
            l.addSpacing(12)

        l.addStretch()
        return page

    def _build_ready(self):
        page = ModernCard()
        page.setFixedSize(520, 520)
        l = QVBoxLayout(page)
        l.setContentsMargins(40, 24, 40, 24)
        l.setSpacing(12)

        l.addStretch()

        check = QLabel("\u2714")
        check.setStyleSheet(f"color: {COLORS['brand']}; font-size: 48px; border: none;")
        check.setAlignment(Qt.AlignCenter)
        l.addWidget(check)

        title = QLabel("You're All Set!")
        title.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        title.setAlignment(Qt.AlignCenter)
        l.addWidget(title)
        l.addSpacing(8)

        sub = QLabel("Your computer is ready to join the\nElysium network and start earning.")
        sub.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 14px; border: none;")
        sub.setAlignment(Qt.AlignCenter)
        sub.setWordWrap(True)
        l.addWidget(sub)
        l.addSpacing(20)

        self.auto_start_cb = QCheckBox("Start node automatically when I open Elysium")
        self.auto_start_cb.setStyleSheet(f"""
            QCheckBox {{ color: {COLORS['text_secondary']}; font-size: 12px; border: none; spacing: 8px; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {COLORS['border']}; border-radius: 4px; background: {COLORS['bg_input']}; }}
            QCheckBox::indicator:checked {{ background: {COLORS['brand']}; border-color: {COLORS['brand']}; }}
        """)
        l.addWidget(self.auto_start_cb, alignment=Qt.AlignCenter)

        l.addStretch()
        return page

    def showEvent(self, event):
        """Detect hardware when the wizard becomes visible."""
        super().showEvent(event)
        self._detect_hardware()

    def _detect_hardware(self):
        """Run GPU detection and populate Page 2."""
        try:
            from services.device_manager import DeviceManager
            dm = DeviceManager()
            profile = dm.detect()
            gpu_name = profile.gpus[0].name if profile.gpus else "CPU Only"
            vram = profile.total_vram_mb
            score = gpu_compute_score(gpu_name, vram)
            self.hw_gpu_label.setText(gpu_name)
            self.hw_values[0].setText(f"{vram // 1024} GB" if vram >= 1024 else f"{vram} MB")
            if score >= 40:
                tier, color = "High", COLORS['brand']
            elif score >= 15:
                tier, color = "Medium", COLORS['info']
            else:
                tier, color = "Entry", COLORS['warning']
            self.hw_values[1].setText(tier)
            self.hw_values[1].setStyleSheet(f"color: {color}; font-size: 14px; font-weight: 700; border: none;")
            daily = score * 0.15
            self.hw_values[2].setText(f"~${daily:.2f}/day")
            self.hw_values[2].setStyleSheet(f"color: {COLORS['brand']}; font-size: 14px; font-weight: 700; border: none;")
            self.hw_status.setText("Hardware detection complete")
        except Exception:
            self.hw_gpu_label.setText("Detection unavailable")
            self.hw_status.setText("GPU info will be detected when you start the node")

    def _update_dots(self, idx):
        for i, dot in enumerate(self.dots):
            if i == idx:
                dot.setStyleSheet(f"background: {COLORS['brand']}; border-radius: 4px; border: none;")
            else:
                dot.setStyleSheet(f"background: {COLORS['text_muted']}; border-radius: 4px; border: none;")

    def _go_next(self):
        idx = self.stack.currentIndex()
        if idx < 3:
            self.stack.setCurrentIndex(idx + 1)
            self._update_dots(idx + 1)
            self.back_btn.setVisible(True)
            if idx + 1 == 3:
                self.next_btn.setText("Go to Dashboard")
            else:
                self.next_btn.setText("Next")
        else:
            save_config("onboarding_complete", True)
            if self.auto_start_cb.isChecked():
                save_config("auto_start_node", True)
            self.complete_signal.emit()

    def _go_back(self):
        idx = self.stack.currentIndex()
        if idx > 0:
            self.stack.setCurrentIndex(idx - 1)
            self._update_dots(idx - 1)
            self.next_btn.setText("Next" if idx - 1 > 0 else "Get Started")
            if idx - 1 == 0:
                self.back_btn.setVisible(False)


# --- DASHBOARD TABS ---

class DashboardTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(0, 4, 0, 0)

        # ═══ HERO STATUS CARD ═══
        self.hero_card = ModernCard()
        hero_outer = QVBoxLayout(self.hero_card)
        hero_outer.setContentsMargins(0, 0, 0, 0)
        hero_outer.setSpacing(0)

        self.hero_card.set_accent(QColor(COLORS['text_muted']))

        hero_content = QHBoxLayout()
        hero_content.setContentsMargins(28, 20, 28, 20)

        # Left: status info — tight vertical rhythm
        hero_left = QVBoxLayout()
        hero_left.setSpacing(0)
        hero_left.setContentsMargins(0, 0, 0, 0)

        hdr_row = QHBoxLayout()
        hdr_row.setAlignment(Qt.AlignLeft)
        hdr_lbl = QLabel("NODE STATUS")
        hdr_lbl.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none; margin: 0; padding: 0;")
        hdr_row.addWidget(hdr_lbl)
        hdr_row.addSpacing(6)
        self.status_dot = QLabel("\u25CF")
        self.status_dot.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 10px; border: none; margin: 0; padding: 0;")
        hdr_row.addWidget(self.status_dot)
        hdr_row.addStretch()
        hero_left.addLayout(hdr_row)

        self.lbl_status = QLabel("STANDBY")
        self.lbl_status.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 32px; font-weight: 700; letter-spacing: 0.5px; border: none; margin: -2px 0 -2px 0; padding: 0;")
        hero_left.addWidget(self.lbl_status)

        self.lbl_subtitle = QLabel("Ready to contribute compute power")
        self.lbl_subtitle.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none; margin: 0; padding: 0;")
        hero_left.addWidget(self.lbl_subtitle)

        hero_content.addLayout(hero_left, 1)

        # Right: animated node button with glow ring + particles
        btn_wrap = QVBoxLayout()
        btn_wrap.setAlignment(Qt.AlignCenter)

        self.btn_start = NodeButton()
        btn_wrap.addWidget(self.btn_start)


        hero_content.addLayout(btn_wrap)

        hero_outer.addLayout(hero_content)
        layout.addWidget(self.hero_card)

        # ═══ QUICK STATS ROW (4 cards) ═══
        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)

        self.lbl_profit = self._make_stat_card(stats_row, "PROFITABILITY / DAY", "$0.00")
        self.lbl_balance = self._make_stat_card(stats_row, "UNPAID BALANCE", "$0.0000")
        self.lbl_earned = self._make_stat_card(stats_row, "EARNED TODAY", "$0.00")
        self.lbl_uptime = self._make_stat_card(stats_row, "SESSION TIME", "00:00:00")

        layout.addLayout(stats_row)

        # ═══ SYSTEM OVERVIEW CARD ═══
        sys_card = ModernCard()
        sys_layout = QVBoxLayout(sys_card)
        sys_layout.setContentsMargins(24, 16, 24, 16)
        sys_layout.setSpacing(12)

        sys_hdr = QLabel("SYSTEM OVERVIEW")
        sys_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        sys_layout.addWidget(sys_hdr)

        # 4-column info grid with dividers
        grid = QHBoxLayout()
        grid.setSpacing(0)

        gpu_vl, self.lbl_gpu_info = self._make_overview_col("GPU", "Detecting...")
        cpu_vl, self.lbl_cpu = self._make_overview_col("CPU", "0%")
        ram_vl, self.lbl_ram = self._make_overview_col("MEMORY", "0%")
        net_vl, self.lbl_network = self._make_overview_col("NETWORK", "Checking...")
        self.lbl_network.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 14px; font-weight: 600; border: none;")

        cols = [gpu_vl, cpu_vl, ram_vl, net_vl]
        for i, col in enumerate(cols):
            grid.addLayout(col)
            if i < len(cols) - 1:
                grid.addStretch()
                div = QFrame(); div.setFixedWidth(1); div.setFixedHeight(36)
                div.setStyleSheet(f"background: {COLORS['border']}; border: none;")
                grid.addWidget(div)
                grid.addStretch()

        sys_layout.addLayout(grid)
        layout.addWidget(sys_card)

        layout.addStretch()

        # ── Session timer ──
        self._session_start = None
        self._session_timer = QTimer(self)
        self._session_timer.timeout.connect(self._tick_uptime)

    # ── Helpers ──

    def _make_stat_card(self, parent_layout, header, default_value):
        card = ModernCard()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(20, 16, 20, 16)
        cl.setSpacing(4)
        h = QLabel(header)
        h.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        cl.addWidget(h)
        v = QLabel(default_value)
        v.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 20px; font-weight: 700; border: none;")
        cl.addWidget(v)
        parent_layout.addWidget(card, 1)
        return v

    def _make_overview_col(self, header, default):
        vl = QVBoxLayout(); vl.setSpacing(2)
        h = QLabel(header)
        h.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; border: none;")
        vl.addWidget(h)
        v = QLabel(default)
        v.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        vl.addWidget(v)
        return vl, v

    def _tick_uptime(self):
        if self._session_start:
            elapsed = int(time.time() - self._session_start)
            h, r = divmod(elapsed, 3600)
            m, s = divmod(r, 60)
            self.lbl_uptime.setText(f"{h:02d}:{m:02d}:{s:02d}")

    # ── Data update methods ──

    def update_hw(self, data):
        gpus = data.get('gpus', [])
        cpu = data.get('cpu', 0)
        ram = data.get('ram', 0)
        score = data.get('score', 1.0)

        self.lbl_cpu.setText(f"{cpu:.0f}%")
        self.lbl_cpu.setStyleSheet(f"color: {bar_color(cpu)}; font-size: 14px; font-weight: 600; border: none;")
        self.lbl_ram.setText(f"{ram:.0f}%")
        self.lbl_ram.setStyleSheet(f"color: {bar_color(ram)}; font-size: 14px; font-weight: 600; border: none;")

        if gpus:
            if len(gpus) == 1:
                g = gpus[0]
                self.lbl_gpu_info.setText(f"{g['name']}  \u00B7  Score {score:.0f}")
            else:
                self.lbl_gpu_info.setText(f"{len(gpus)}x GPUs  \u00B7  Score {score:.0f}")
            self.lbl_gpu_info.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        else:
            self.lbl_gpu_info.setText("No GPU \u2014 CPU only")
            self.lbl_gpu_info.setStyleSheet(f"color: {COLORS['warning']}; font-size: 14px; font-weight: 600; border: none;")

    def update_balance(self, amount):
        self.lbl_balance.setText(f"${amount:.4f}")
        if amount > 0:
            self.lbl_balance.setStyleSheet(f"color: {COLORS['brand']}; font-size: 20px; font-weight: 700; border: none;")

    def update_profitability(self, daily, is_active):
        if is_active:
            self.lbl_profit.setText(f"${daily:.2f}")
            self.lbl_profit.setStyleSheet(f"color: {COLORS['brand']}; font-size: 20px; font-weight: 700; border: none;")
        else:
            self.lbl_profit.setText(f"${daily:.2f}")
            self.lbl_profit.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 20px; font-weight: 700; border: none;")

    def update_earned_today(self, amount):
        self.lbl_earned.setText(f"${amount:.4f}")
        if amount > 0:
            self.lbl_earned.setStyleSheet(f"color: {COLORS['brand']}; font-size: 20px; font-weight: 700; border: none;")
        else:
            self.lbl_earned.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 20px; font-weight: 700; border: none;")

    # ── State transitions ──

    def set_online(self):
        self.lbl_status.setText("ONLINE")
        self.lbl_status.setStyleSheet(f"color: {COLORS['brand']}; font-size: 32px; font-weight: 700; letter-spacing: 0.5px; border: none; margin: -2px 0 -2px 0; padding: 0;")
        self.status_dot.setStyleSheet(f"color: {COLORS['brand']}; font-size: 10px; border: none;")
        self.lbl_subtitle.setText("Contributing compute power to the network")
        self.lbl_subtitle.setStyleSheet(f"color: {COLORS['brand']}; font-size: 12px; border: none;")

        # Accent bar starts empty, fills as spinning-up progresses
        self.hero_card.set_accent([(0, QColor(COLORS['brand'])), (1, QColor(COLORS['info']))])
        self.hero_card.set_accent_progress(0.0)
        self.btn_start.progress_sig.connect(self._on_node_progress)

        # Animated button: spinning up → online
        self.btn_start.set_state(NodeButton.SPINNING_UP)

        self._session_start = time.time()
        self._session_timer.start(1000)

    def _on_node_progress(self, progress):
        """Sync hero accent bar with node button spinning-up progress."""
        self.hero_card.set_accent_progress(progress)

    def set_standby(self):
        self.lbl_status.setText("STANDBY")
        self.lbl_status.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 32px; font-weight: 700; letter-spacing: 0.5px; border: none; margin: -2px 0 -2px 0; padding: 0;")
        self.hero_card.set_accent(QColor(COLORS['text_muted']))
        self.hero_card.set_accent_progress(1.0)
        self.status_dot.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 10px; border: none;")
        self.lbl_subtitle.setText("Ready to contribute compute power")
        self.lbl_subtitle.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")

        try: self.btn_start.progress_sig.disconnect(self._on_node_progress)
        except Exception: pass
        self.btn_start.set_state(NodeButton.STANDBY)

        self._session_timer.stop()
        self.lbl_uptime.setText("00:00:00")
        self._session_start = None

        self.lbl_profit.setText("$0.00")
        self.lbl_profit.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 20px; font-weight: 700; border: none;")


class HardwareTab(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = _make_scroll_area()
        inner = QWidget()
        inner.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(16)

        # ═══ TOP STATS ROW ═══
        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)

        # Card 1: Devices Training AI (green-accented)
        self.devices_card = ModernCard()
        self.devices_card.setStyleSheet(f"background-color: {COLORS['bg_secondary']}; border: 1px solid {COLORS['border']}; border-radius: 12px;")
        dc_l = QVBoxLayout(self.devices_card)
        dc_l.setContentsMargins(20, 16, 20, 16)
        dc_l.setSpacing(4)
        dc_hdr = QLabel("DEVICES TRAINING AI")
        dc_hdr.setStyleSheet(f"color: {COLORS['brand']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        dc_l.addWidget(dc_hdr)
        dc_row = QHBoxLayout()
        dc_row.setAlignment(Qt.AlignLeft)
        dc_row.setSpacing(2)
        self.lbl_active_gpus = QLabel("0")
        self.lbl_active_gpus.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 28px; font-weight: 700; border: none;")
        dc_row.addWidget(self.lbl_active_gpus)
        self.lbl_total_gpus = QLabel("/ 0")
        self.lbl_total_gpus.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 16px; font-weight: 600; border: none; padding-top: 6px;")
        dc_row.addWidget(self.lbl_total_gpus)
        dc_row.addStretch()
        dc_l.addLayout(dc_row)
        self.lbl_device_status = QLabel("\u25CB Idle")
        self.lbl_device_status.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        dc_l.addWidget(self.lbl_device_status)
        stats_row.addWidget(self.devices_card, 1)

        # Card 2: Current Profitability
        profit_card = ModernCard()
        pc_l = QVBoxLayout(profit_card)
        pc_l.setContentsMargins(20, 16, 20, 16)
        pc_l.setSpacing(4)
        pc_hdr = QLabel("CURRENT PROFITABILITY")
        pc_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        pc_l.addWidget(pc_hdr)
        self.lbl_profit_main = QLabel("$0.00")
        self.lbl_profit_main.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        pc_l.addWidget(self.lbl_profit_main)
        self.lbl_profit_sub = QLabel("\u2248 0.00 USDT / Day")
        self.lbl_profit_sub.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        pc_l.addWidget(self.lbl_profit_sub)
        stats_row.addWidget(profit_card, 1)

        # Card 3: Unpaid Balance
        bal_card = ModernCard()
        bl_l = QVBoxLayout(bal_card)
        bl_l.setContentsMargins(20, 16, 20, 16)
        bl_l.setSpacing(4)
        bl_hdr = QLabel("UNPAID BALANCE")
        bl_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        bl_l.addWidget(bl_hdr)
        self.lbl_balance_main = QLabel("$0.0000")
        self.lbl_balance_main.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        bl_l.addWidget(self.lbl_balance_main)
        self.lbl_balance_sub = QLabel("\u2248 0.00 USDT")
        self.lbl_balance_sub.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        bl_l.addWidget(self.lbl_balance_sub)
        stats_row.addWidget(bal_card, 1)

        layout.addLayout(stats_row)

        # ═══ DEVICES SECTION ═══
        dev_hdr = QLabel("DEVICES")
        dev_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; margin-top: 4px;")
        layout.addWidget(dev_hdr)

        self.gpu_layout = QVBoxLayout()
        self.gpu_layout.setSpacing(12)
        layout.addLayout(self.gpu_layout)
        layout.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll)

        self._gpu_widgets = {}
        self._balance = 0.0

    # ── Helper: stat column ──
    def _make_stat_col(self, header):
        vl = QVBoxLayout(); vl.setSpacing(2)
        h = QLabel(header)
        h.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; border: none;")
        vl.addWidget(h)
        v = QLabel("\u2014")
        v.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 700; border: none;")
        vl.addWidget(v)
        return vl, v

    # ── Helper: create GPU card ──
    def _create_gpu_card(self, index):
        card = ModernCard()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 20, 24, 20)
        cl.setSpacing(10)

        # Row 1: GPU index + status
        r1 = QHBoxLayout()
        idx = QLabel(f"GPU#{index + 1}")
        idx.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        r1.addWidget(idx)
        r1.addStretch()
        status = QLabel("\u25CB Idle")
        status.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; font-weight: 600; border: none;")
        r1.addWidget(status)
        cl.addLayout(r1)

        # Row 2: GPU name
        name = QLabel("Detecting...")
        name.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 16px; font-weight: 700; border: none;")
        cl.addWidget(name)

        # Row 3: Task + score
        task = QLabel("Elysium / AI Training")
        task.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
        cl.addWidget(task)

        # Separator
        sep1 = QFrame(); sep1.setFixedHeight(1)
        sep1.setStyleSheet(f"background: {COLORS['border']}; border: none;")
        cl.addWidget(sep1)

        # Stats grid
        sg = QHBoxLayout(); sg.setSpacing(0)
        temp_vl, temp_v = self._make_stat_col("Temp")
        load_vl, load_v = self._make_stat_col("Load")
        vram_vl, vram_v = self._make_stat_col("VRAM")
        power_vl, power_v = self._make_stat_col("Power")
        fan_vl, fan_v = self._make_stat_col("Fan")
        for vl in [temp_vl, load_vl, vram_vl, power_vl, fan_vl]:
            sg.addLayout(vl)
            if vl != fan_vl: sg.addStretch()
        cl.addLayout(sg)

        # Sparkline row (temp + load history)
        spark_row = QHBoxLayout()
        spark_row.setSpacing(12)

        spark_temp_wrap = QVBoxLayout()
        spark_temp_wrap.setSpacing(2)
        stl = QLabel("TEMP HISTORY")
        stl.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px; border: none;")
        spark_temp_wrap.addWidget(stl)
        spark_temp = MiniSparkline(QColor(COLORS['warning']))
        spark_temp_wrap.addWidget(spark_temp)
        spark_row.addLayout(spark_temp_wrap)

        spark_load_wrap = QVBoxLayout()
        spark_load_wrap.setSpacing(2)
        sll = QLabel("LOAD HISTORY")
        sll.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px; border: none;")
        spark_load_wrap.addWidget(sll)
        spark_load = MiniSparkline(QColor(COLORS['brand']))
        spark_load_wrap.addWidget(spark_load)
        spark_row.addLayout(spark_load_wrap)

        cl.addLayout(spark_row)

        # Separator
        sep2 = QFrame(); sep2.setFixedHeight(1)
        sep2.setStyleSheet(f"background: {COLORS['border']}; border: none;")
        cl.addWidget(sep2)

        # Profitability row
        pr = QHBoxLayout()
        pr_hdr = QLabel("Profitability / 24h")
        pr_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; border: none;")
        pr.addWidget(pr_hdr)
        pr.addStretch()
        pr_val = QLabel("$0.00")
        pr_val.setStyleSheet(f"color: {COLORS['brand']}; font-size: 14px; font-weight: 700; border: none;")
        pr.addWidget(pr_val)
        cl.addLayout(pr)

        # Last update timestamp
        ts_label = QLabel("")
        ts_label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; border: none;")
        ts_label.setAlignment(Qt.AlignRight)
        cl.addWidget(ts_label)

        refs = {
            'card': card, 'status': status, 'name': name, 'task': task,
            'temp': temp_v, 'load': load_v, 'vram': vram_v, 'power': power_v,
            'fan': fan_v, 'profit': pr_val,
            'spark_temp': spark_temp, 'spark_load': spark_load,
            'timestamp': ts_label,
        }
        return card, refs

    # ── Main update from HardwareThread ──
    def update_hw(self, data, is_training, gpu_cap=1.0):
        gpus = data.get('gpus', [])
        total_score = data.get('score', 1.0)
        gpu_count = len(gpus)
        has_gpu = data.get('has_gpu', False)

        # --- Top stat cards ---
        active = gpu_count if is_training and has_gpu else 0
        self.lbl_active_gpus.setText(str(active))
        self.lbl_total_gpus.setText(f"/ {gpu_count}")

        if is_training and has_gpu:
            self.lbl_device_status.setText("\u25CF Active")
            self.lbl_device_status.setStyleSheet(f"color: {COLORS['brand']}; font-size: 12px; font-weight: 600; border: none;")
            self.devices_card.setStyleSheet(f"background-color: {COLORS['bg_secondary']}; border: 1px solid {COLORS['brand']}; border-radius: 12px;")
        else:
            self.lbl_device_status.setText("\u25CB Idle")
            self.lbl_device_status.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
            self.devices_card.setStyleSheet(f"background-color: {COLORS['bg_secondary']}; border: 1px solid {COLORS['border']}; border-radius: 12px;")

        # Profitability — scaled by GPU usage cap
        daily = total_score * PROFITABILITY_RATE * 24 * gpu_cap
        if is_training:
            self.lbl_profit_main.setText(f"${daily:.2f}")
            self.lbl_profit_main.setStyleSheet(f"color: {COLORS['brand']}; font-size: 24px; font-weight: 700; border: none;")
            cap_note = f" ({int(gpu_cap*100)}%)" if gpu_cap < 1.0 else ""
            self.lbl_profit_sub.setText(f"\u2248 {daily:.2f} USDT / Day{cap_note}")
        else:
            self.lbl_profit_main.setText("$0.00")
            self.lbl_profit_main.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
            self.lbl_profit_sub.setText(f"potential ${daily:.2f} / Day")

        # --- GPU device cards ---
        if has_gpu:
            for gpu in gpus:
                idx = gpu['index']
                if idx not in self._gpu_widgets:
                    card, refs = self._create_gpu_card(idx)
                    self._gpu_widgets[idx] = refs
                    self.gpu_layout.addWidget(card)

                refs = self._gpu_widgets[idx]
                refs['name'].setText(gpu['name'])
                refs['task'].setText(f"Elysium / AI Training  \u00B7  Score {gpu['score']:.0f}")

                if is_training:
                    refs['status'].setText("\u25CF Training")
                    refs['status'].setStyleSheet(f"color: {COLORS['brand']}; font-size: 12px; font-weight: 600; border: none;")
                else:
                    refs['status'].setText("\u25CB Idle")
                    refs['status'].setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; font-weight: 600; border: none;")

                # Colored stat values + feed sparklines
                t = gpu['temp']
                refs['temp'].setText(f"{t}\u00B0C")
                refs['temp'].setStyleSheet(f"color: {temp_color(t)}; font-size: 14px; font-weight: 700; border: none;")
                refs['spark_temp'].add_point(t)

                ld = gpu['load']
                refs['load'].setText(f"{ld}%")
                refs['load'].setStyleSheet(f"color: {bar_color(ld)}; font-size: 14px; font-weight: 700; border: none;")
                refs['spark_load'].add_point(ld)

                refs['vram'].setText(f"{gpu['vram_used_gb']}/{gpu['vram_total_gb']}GB")
                refs['power'].setText(f"{gpu['power']:.0f}W")
                refs['fan'].setText(f"{gpu['fan']}%" if gpu['fan'] > 0 else "\u2014")
                refs['timestamp'].setText(f"Updated {QTime.currentTime().toString('HH:mm:ss')}")

                gpu_daily = gpu['score'] * PROFITABILITY_RATE * 24 * gpu_cap
                if is_training:
                    refs['profit'].setText(f"${gpu_daily:.2f} USD")
                    refs['profit'].setStyleSheet(f"color: {COLORS['brand']}; font-size: 14px; font-weight: 700; border: none;")
                else:
                    refs['profit'].setText(f"${gpu_daily:.2f} USD (idle)")
                    refs['profit'].setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 14px; font-weight: 700; border: none;")
        else:
            # No GPU — show CPU fallback
            if 'cpu_only' not in self._gpu_widgets:
                card = ModernCard()
                cl = QVBoxLayout(card)
                cl.setContentsMargins(24, 20, 24, 20)
                cl.setSpacing(6)
                msg = QLabel("\u25B2  No GPU detected \u2014 CPU-only mode")
                msg.setStyleSheet(f"color: {COLORS['warning']}; font-size: 14px; font-weight: 600; border: none;")
                cl.addWidget(msg)
                cpu_lbl = QLabel("CPU Usage: 0%")
                cpu_lbl.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
                cl.addWidget(cpu_lbl)
                self._gpu_widgets['cpu_only'] = {'card': card, 'cpu_lbl': cpu_lbl}
                self.gpu_layout.addWidget(card)
            else:
                self._gpu_widgets['cpu_only']['cpu_lbl'].setText(f"CPU Usage: {data.get('cpu', 0):.0f}%")

    # ── Balance update from PollThread ──
    def update_balance(self, amount):
        self._balance = amount
        self.lbl_balance_main.setText(f"${amount:.4f}")
        self.lbl_balance_sub.setText(f"\u2248 {amount:.4f} USDT")
        if amount > 0:
            self.lbl_balance_main.setStyleSheet(f"color: {COLORS['brand']}; font-size: 24px; font-weight: 700; border: none;")
        else:
            self.lbl_balance_main.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")

class WalletTab(QWidget):
    def __init__(self):
        super().__init__()
        self._last_balance = 0.0
        self._balance_history = []  # track for estimating rate
        self._min_payout = 10.0  # default, fetched from server
        QTimer.singleShot(3000, self._fetch_payout_config)

    def _fetch_payout_config(self):
        """Fetch payout minimum from server config."""
        try:
            r = requests.get(f"http://{FORCE_MASTER_IP}:5000/api/wallet/config", timeout=3)
            if r.status_code == 200:
                cfg = r.json()
                self._min_payout = cfg.get('min_payout', 10.0)
        except Exception:
            pass  # Keep default

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = _make_scroll_area()
        inner = QWidget()
        inner.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignTop)

        # ═══ TOP ROW: Earnings (left, 2/3) + Stats column (right, 1/3) ═══
        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        # ── Earnings card (main hero) ──
        b_card = ModernCard()
        b_outer = QVBoxLayout(b_card)
        b_outer.setContentsMargins(0, 0, 0, 0)
        b_outer.setSpacing(0)

        b_card.set_accent([(0, QColor(COLORS['brand'])), (1, QColor(COLORS['info']))])

        b_content = QVBoxLayout()
        b_content.setContentsMargins(24, 20, 24, 16)
        b_content.setSpacing(2)

        earnings_row = QHBoxLayout()
        lbl_earnings = QLabel("EARNINGS")
        lbl_earnings.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        earnings_row.addWidget(lbl_earnings)
        earnings_row.addStretch()
        self.lbl_rate = QLabel("")
        self.lbl_rate.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        earnings_row.addWidget(self.lbl_rate)
        b_content.addLayout(earnings_row)

        bal_row = QHBoxLayout()
        bal_row.setAlignment(Qt.AlignLeft)
        bal_row.setSpacing(2)
        self.lbl_currency = QLabel("$")
        self.lbl_currency.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 28px; font-weight: 600; border: none;")
        bal_row.addWidget(self.lbl_currency)
        self.lbl_bal = QLabel("0.0000")
        self.lbl_bal.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 40px; font-weight: 700; border: none;")
        bal_row.addWidget(self.lbl_bal)
        bal_row.addStretch()
        b_content.addLayout(bal_row)

        lbl_equiv = QLabel("USDT equivalent  \u00B7  Paid weekly")
        lbl_equiv.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        b_content.addWidget(lbl_equiv)

        self.earnings_chart = EarningsChart()
        b_content.addWidget(self.earnings_chart)

        b_outer.addLayout(b_content)
        top_row.addWidget(b_card, 2)

        # ── Stats column (stacked vertically) ──
        stats_col = QVBoxLayout()
        stats_col.setSpacing(8)

        def make_stat(title, default_val):
            card = ModernCard()
            vl = QVBoxLayout(card)
            vl.setContentsMargins(20, 16, 20, 16)
            vl.setSpacing(4)
            t = QLabel(title)
            t.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
            vl.addWidget(t)
            v = QLabel(default_val)
            v.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 20px; font-weight: 700; border: none;")
            vl.addWidget(v)
            return card, v

        stat_today, self.lbl_today = make_stat("TODAY", "$0.00")
        stat_month, self.lbl_month = make_stat("EST. MONTHLY", "$0.00")
        stat_method, self.lbl_method = make_stat("PAYOUT METHOD", "USDT")

        stats_col.addWidget(stat_today)
        stats_col.addWidget(stat_month)
        stats_col.addWidget(stat_method)

        top_row.addLayout(stats_col, 1)
        layout.addLayout(top_row)

        # ═══ BOTTOM ROW: Payout + Wallet ID (left) | Activity (right) ═══
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(12)

        # ── Left column: Payout + Wallet ID ──
        left_col = QVBoxLayout()
        left_col.setSpacing(12)

        # Payout progress
        prog_card = ModernCard()
        prog_layout = QVBoxLayout(prog_card)
        prog_layout.setContentsMargins(24, 16, 24, 16)
        prog_layout.setSpacing(10)

        prog_header = QHBoxLayout()
        prog_title = QLabel("PAYOUT PROGRESS")
        prog_title.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        prog_header.addWidget(prog_title)
        prog_header.addStretch()
        self.lbl_prog = QLabel("$0.00 / $10.00")
        self.lbl_prog.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; font-weight: 700; border: none;")
        prog_header.addWidget(self.lbl_prog)
        prog_layout.addLayout(prog_header)

        self.prog_bar = QProgressBar()
        self.prog_bar.setFixedHeight(8)
        self.prog_bar.setTextVisible(False)
        self.prog_bar.setStyleSheet(f"QProgressBar{{background:{COLORS['bg_input']};border-radius:4px;border:none}} QProgressBar::chunk{{background:{COLORS['brand']};border-radius:4px}}")
        prog_layout.addWidget(self.prog_bar)

        self.btn_withdraw = QPushButton("Min. $10.00 to Withdraw")
        self.btn_withdraw.setFixedHeight(46)
        self.btn_withdraw.setEnabled(False)
        self.btn_withdraw.setCursor(Qt.PointingHandCursor)
        self.btn_withdraw.setStyleSheet(f"QPushButton {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_muted']}; border: none; border-radius: 10px; font-weight: 700; font-size: 14px; }}")
        self.btn_withdraw.clicked.connect(self.request_payout)
        prog_layout.addWidget(self.btn_withdraw)

        self.lbl_withdraw_status = QLabel("")
        self.lbl_withdraw_status.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        self.lbl_withdraw_status.setAlignment(Qt.AlignCenter)
        prog_layout.addWidget(self.lbl_withdraw_status)

        left_col.addWidget(prog_card)

        # Wallet ID
        wid_card = ModernCard()
        wid_layout = QVBoxLayout(wid_card)
        wid_layout.setContentsMargins(24, 16, 24, 16)
        wid_layout.setSpacing(8)

        wid_header = QLabel("PAYOUT WALLET ID")
        wid_header.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        wid_layout.addWidget(wid_header)

        wid_row = QHBoxLayout()
        wid_row.setSpacing(8)
        self.lbl_wallet_id = QLabel(load_config().get("wallet_id") or "Not Linked")
        self.lbl_wallet_id.setFixedHeight(40)
        self.lbl_wallet_id.setStyleSheet(f"QLabel {{ background-color: {COLORS['bg_input']}; color: {COLORS['text_secondary']}; border-radius: 8px; padding: 0 14px; font-family: 'Consolas', 'Courier New', monospace; font-size: 12px; border: 1px solid {COLORS['border']}; }}")
        wid_row.addWidget(self.lbl_wallet_id, 1)

        self.btn_copy = QPushButton("Copy")
        self.btn_copy.setFixedSize(60, 40)
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_secondary']}; border: 1px solid {COLORS['border']}; border-radius: 8px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {COLORS['bg_hover']}; color: {COLORS['text_primary']}; border-color: {COLORS['border_hover']}; }}
        """)
        self.btn_copy.clicked.connect(self._copy_wallet_id)
        wid_row.addWidget(self.btn_copy)
        wid_layout.addLayout(wid_row)

        left_col.addWidget(wid_card)
        left_col.addStretch()

        bottom_row.addLayout(left_col, 1)

        # ── Right column: Recent Activity ──
        activity_card = ModernCard()
        act_layout = QVBoxLayout(activity_card)
        act_layout.setContentsMargins(24, 20, 24, 20)
        act_layout.setSpacing(8)

        act_header = QLabel("RECENT ACTIVITY")
        act_header.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        act_layout.addWidget(act_header)

        self.activity_list = QVBoxLayout()
        self.activity_list.setSpacing(0)

        self.empty_state = EmptyStateWidget(
            title="No transactions yet",
            subtitle="Start your node to begin earning rewards",
        )
        self.activity_list.addWidget(self.empty_state)

        act_layout.addLayout(self.activity_list)

        # "Show more" button for pagination
        self.btn_show_more = QPushButton("Show more transactions")
        self.btn_show_more.setFixedHeight(32)
        self.btn_show_more.setCursor(Qt.PointingHandCursor)
        self.btn_show_more.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {COLORS['brand']}; border: 1px solid {COLORS['border']}; border-radius: 8px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {COLORS['bg_hover']}; border-color: {COLORS['brand']}; }}
        """)
        self.btn_show_more.clicked.connect(self._load_more_transactions)
        self.btn_show_more.hide()
        act_layout.addWidget(self.btn_show_more)

        self._tx_page_size = 10
        self._tx_all = []
        self._tx_shown = 0

        act_layout.addStretch()

        bottom_row.addWidget(activity_card, 1)

        layout.addLayout(bottom_row)

        layout.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        # Fetch real transaction history after init
        QTimer.singleShot(2000, self._fetch_transactions)

    def _fetch_transactions(self):
        """Pull real transaction history from server."""
        wid = load_config().get("wallet_id")
        if not wid:
            return
        try:
            r = requests.get(f"http://{FORCE_MASTER_IP}:5000/api/wallet/transactions/{wid}", timeout=3)
            if r.status_code == 200:
                self._tx_all = r.json().get('transactions', [])
                self._tx_shown = 0
                # Show first page
                self._render_tx_page()
        except Exception:
            pass  # Server may not support this endpoint yet

    def _render_tx_page(self):
        """Render the next page of transactions."""
        start = self._tx_shown
        end = min(start + self._tx_page_size, len(self._tx_all))
        for tx in self._tx_all[start:end]:
            desc = tx.get('description', 'Transaction')
            amount = tx.get('amount', 0)
            is_credit = tx.get('type', 'credit') == 'credit'
            self._add_activity_entry(desc, amount, is_credit)
        self._tx_shown = end
        # Show/hide "Show more" button
        if self._tx_shown < len(self._tx_all):
            remaining = len(self._tx_all) - self._tx_shown
            self.btn_show_more.setText(f"Show more ({remaining} remaining)")
            self.btn_show_more.show()
        else:
            self.btn_show_more.hide()

    def _load_more_transactions(self):
        self._render_tx_page()

    def _copy_wallet_id(self):
        wid = load_config().get("wallet_id", "")
        if wid:
            QApplication.clipboard().setText(wid)
            self.btn_copy.setText("\u2713")
            self.btn_copy.setStyleSheet(f"""
                QPushButton {{ background: {COLORS['brand']}; color: #FFFFFF; border: 1px solid {COLORS['brand']}; border-radius: 8px; font-size: 12px; font-weight: 600; }}
            """)
            QTimer.singleShot(1500, self._reset_copy_btn)

    def _reset_copy_btn(self):
        self.btn_copy.setText("Copy")
        self.btn_copy.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_secondary']}; border: 1px solid {COLORS['border']}; border-radius: 8px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {COLORS['bg_hover']}; color: {COLORS['text_primary']}; border-color: {COLORS['border_hover']}; }}
        """)

    def _add_activity_entry(self, description, amount, is_credit=True):
        """Add a transaction row to the activity list."""
        if hasattr(self, 'empty_state') and self.empty_state.isVisible():
            self.empty_state.hide()

        row = QFrame()
        row.setStyleSheet(f"border-bottom: 1px solid {COLORS['border_subtle']}; background: transparent;")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 8, 0, 8)

        dot_color = COLORS['brand'] if is_credit else COLORS['warning']
        dot = QLabel("\u25CF")
        dot.setStyleSheet(f"color: {dot_color}; font-size: 10px; border: none;")
        dot.setFixedWidth(14)
        rl.addWidget(dot)

        desc = QLabel(description)
        desc.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
        rl.addWidget(desc)
        rl.addStretch()

        sign = "+" if is_credit else "-"
        amt = QLabel(f"{sign}${abs(amount):.4f}")
        amt_color = COLORS['brand'] if is_credit else COLORS['danger']
        amt.setStyleSheet(f"color: {amt_color}; font-size: 12px; font-weight: 700; font-family: 'Consolas', monospace; border: none;")
        rl.addWidget(amt)

        # Keep max 5 entries
        if self.activity_list.count() > 5:
            item = self.activity_list.takeAt(1)
            if item and item.widget():
                item.widget().deleteLater()

        self.activity_list.addWidget(row)

    def update_balance(self, amount):
        prev = self._last_balance
        self._last_balance = amount

        # #15 — feed sparkline chart
        if hasattr(self, 'earnings_chart'):
            self.earnings_chart.add_point(amount)

        if not hasattr(self, 'lbl_bal'): return
        
        self.lbl_bal.setText(f"{amount:.4f}")
        if amount > 0:
            self.lbl_bal.setStyleSheet(f"color: {COLORS['brand']}; font-size: 40px; font-weight: 700; border: none;")
            self.lbl_currency.setStyleSheet(f"color: {COLORS['brand']}; font-size: 28px; font-weight: 600; border: none;")
        else:
            self.lbl_bal.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 40px; font-weight: 700; border: none;")
            self.lbl_currency.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 28px; font-weight: 600; border: none;")

        # Track balance changes for rate estimation
        now = time.time()
        if amount > prev and prev > 0:
            delta = amount - prev
            self._balance_history.append((now, delta))
            ts = QTime.currentTime().toString("HH:mm")
            self._add_activity_entry(f"Earnings  {ts}", delta, is_credit=True)

        # Keep only last 30 min of history for rate calc
        cutoff = now - 1800
        self._balance_history = [(t, d) for t, d in self._balance_history if t > cutoff]

        # Estimate rate
        if len(self._balance_history) >= 2:
            total_earned = sum(d for _, d in self._balance_history)
            span = self._balance_history[-1][0] - self._balance_history[0][0]
            if span > 0:
                per_hour = (total_earned / span) * 3600
                per_day = per_hour * 24
                self.lbl_rate.setText(f"\u2197 ${per_hour:.4f}/hr")
                self.lbl_today.setText(f"${per_day:.2f}")
                self.lbl_month.setText(f"${per_day * 30:.2f}")

        # Payout threshold — fetched from server or default $10
        min_payout = getattr(self, '_min_payout', 10.0)
        p = min(100, max(0, int((amount / min_payout) * 100)))
        
        if hasattr(self, 'prog_bar'):
            self.prog_bar.setValue(p)
            self.lbl_prog.setText(f"${amount:.2f} / ${min_payout:.2f}")

            if amount >= min_payout:
                self.btn_withdraw.setEnabled(True)
                self.btn_withdraw.setText("REQUEST PAYOUT")
                self.btn_withdraw.setStyleSheet(f"QPushButton {{ background: {COLORS['brand']}; color: #FFFFFF; border: none; border-radius: 10px; font-weight: 700; font-size: 14px; }} QPushButton:hover {{ background: {COLORS['brand_hover']}; }}")
            else:
                self.btn_withdraw.setEnabled(False)
                pct = max(0, int((amount / min_payout) * 100))
                self.btn_withdraw.setText(f"Min. ${min_payout:.2f} ({pct}%)")
                self.btn_withdraw.setStyleSheet(f"QPushButton {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_muted']}; border: none; border-radius: 10px; font-weight: 700; font-size: 14px; }}")

    def request_payout(self):
        wid = load_config().get("wallet_id")
        if not wid: return

        self.btn_withdraw.setEnabled(False)
        self.btn_withdraw.setText("Processing...")
        self.lbl_withdraw_status.clear()
        QApplication.processEvents()

        try:
            r = requests.post(
                f"http://{FORCE_MASTER_IP}:5000/api/wallet/withdraw",
                data={"address": wid, "wallet_id": wid},
                timeout=10
            )
            if r.status_code == 200:
                self.btn_withdraw.setText("\u2713  REQUEST SENT")
                self.lbl_withdraw_status.setText("Payout will be processed within 24 hours")
                self.lbl_withdraw_status.setStyleSheet(f"color: {COLORS['brand']}; font-size: 12px; border: none;")
                self._add_activity_entry("Payout requested", self._last_balance, is_credit=False)
            else:
                resp = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
                msg = resp.get('error', f'Server error ({r.status_code})')
                self.lbl_withdraw_status.setText(msg)
                self.lbl_withdraw_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px; border: none;")
                self.btn_withdraw.setEnabled(True)
                self.btn_withdraw.setText("REQUEST PAYOUT")
                QTimer.singleShot(5000, lambda: self.lbl_withdraw_status.clear())
        except requests.exceptions.ConnectionError:
            self.lbl_withdraw_status.setText("Connection error \u2014 server not reachable")
            self.lbl_withdraw_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px; border: none;")
            self.btn_withdraw.setEnabled(True)
            self.btn_withdraw.setText("REQUEST PAYOUT")
            QTimer.singleShot(5000, lambda: self.lbl_withdraw_status.clear())
        except Exception as e:
            print(f"[WALLET] Payout request failed: {e}")
            self.lbl_withdraw_status.setText("Request failed")
            self.lbl_withdraw_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px; border: none;")
            self.btn_withdraw.setEnabled(True)
            self.btn_withdraw.setText("REQUEST PAYOUT")
            QTimer.singleShot(5000, lambda: self.lbl_withdraw_status.clear())

class TerminalTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setSpacing(0)

        # Terminal header
        header = QFrame()
        header.setFixedHeight(38)
        header.setStyleSheet(f"background: {COLORS['bg_secondary']}; border: 1px solid {COLORS['border']}; border-bottom: none; border-top-left-radius: 12px; border-top-right-radius: 12px;")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 16, 0)

        # Fake traffic lights
        for c in ['#FF5F57', '#FEBC2E', '#28C840']:
            dot = QLabel()
            dot.setFixedSize(10, 10)
            dot.setStyleSheet(f"background: {c}; border-radius: 5px; border: none;")
            hl.addWidget(dot)
            hl.addSpacing(4)

        hl.addSpacing(12)
        term_lbl = QLabel("SYSTEM LOG")
        term_lbl.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        hl.addWidget(term_lbl)
        hl.addStretch()

        # #13 — Export logs button
        btn_style = f"""
            QPushButton {{ background: transparent; color: {COLORS['text_muted']}; border: none; font-size: 12px; padding: 4px 8px; border-radius: 8px; }}
            QPushButton:hover {{ color: {COLORS['text_primary']}; background: {COLORS['bg_tertiary']}; }}
        """
        self.btn_export = QPushButton("Export")
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setStyleSheet(btn_style)
        self.btn_export.clicked.connect(self._export_logs)
        hl.addWidget(self.btn_export)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.setStyleSheet(btn_style)
        self.btn_clear.clicked.connect(lambda: self.term.clear())
        hl.addWidget(self.btn_clear)

        layout.addWidget(header)

        self.term = QTextEdit()
        self.term.setReadOnly(True)
        self.term.setStyleSheet(f"""
            QTextEdit {{
                background-color: {COLORS['bg_primary']};
                color: {COLORS['brand']};
                font-family: 'Consolas', 'Courier New', monospace;
                border: 1px solid {COLORS['border']};
                border-top: none;
                border-bottom-left-radius: 12px;
                border-bottom-right-radius: 12px;
                padding: 16px;
                font-size: 12px;
                line-height: 1.5;
                selection-background-color: {COLORS['brand']};
            }}
            QScrollBar:vertical {{
                background: {COLORS['bg_primary']};
                width: 8px;
                border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {COLORS['border']};
                border-radius: 4px;
                min-height: 30px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {COLORS['border_hover']};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
        """)
        layout.addWidget(self.term)

    def _export_logs(self):
        """#13 — Save terminal logs to file."""
        path, _ = QFileDialog.getSaveFileName(self, "Export Logs", str(EXEC_DIR / "elysium_log.txt"), "Text Files (*.txt);;All Files (*)")
        if path:
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(self.term.toPlainText())
                self.btn_export.setText("Saved!")
                QTimer.singleShot(2000, lambda: self.btn_export.setText("Export"))
            except Exception as e:
                log.error(f"Export failed: {e}")

    def append_log(self, text):
        timestamp = QTime.currentTime().toString("HH:mm:ss")
        if "[CRITICAL]" in text or "[ERROR]" in text or "error" in text.lower():
            color = COLORS['danger']
        elif "[WARN]" in text or "WARNING" in text:
            color = COLORS['warning']
        elif "[SUCCESS]" in text or "SUCCESS" in text or "COMPLETE" in text:
            color = COLORS['success']
        else:
            color = COLORS['brand']
        self.term.append(f'<span style="color:{COLORS["text_muted"]}">[{timestamp}]</span> <span style="color:{color}">{text}</span>')

class SettingsTab(QWidget):
    theme_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._current_theme = load_config().get("theme", "light")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = _make_scroll_area()
        inner = QWidget()
        inner.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        layout = QVBoxLayout(inner)
        layout.setSpacing(16)
        layout.setContentsMargins(12, 8, 12, 12)

        title = QLabel("Settings")
        title.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 24px; font-weight: 700; border: none;")
        layout.addWidget(title)
        layout.addSpacing(2)

        # ═══ APPEARANCE ═══
        app_card = ModernCard()
        app_l = QVBoxLayout(app_card)
        app_l.setContentsMargins(24, 20, 24, 20)
        app_l.setSpacing(16)

        app_hdr = QLabel("APPEARANCE")
        app_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        app_l.addWidget(app_hdr)

        theme_row = QHBoxLayout()
        theme_lbl = QLabel("Theme")
        theme_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        theme_row.addWidget(theme_lbl)
        theme_row.addStretch()

        self.btn_light = QPushButton("Light")
        self.btn_light.setFixedSize(80, 32)
        self.btn_light.setCursor(Qt.PointingHandCursor)
        self.btn_dark = QPushButton("Dark")
        self.btn_dark.setFixedSize(80, 32)
        self.btn_dark.setCursor(Qt.PointingHandCursor)
        self._apply_toggle_styles()

        self.btn_light.clicked.connect(lambda: self._select_theme("light"))
        self.btn_dark.clicked.connect(lambda: self._select_theme("dark"))
        theme_row.addWidget(self.btn_light)
        theme_row.addSpacing(4)
        theme_row.addWidget(self.btn_dark)
        app_l.addLayout(theme_row)

        layout.addWidget(app_card)

        # ═══ BEHAVIOR ═══
        beh_card = ModernCard()
        beh_l = QVBoxLayout(beh_card)
        beh_l.setContentsMargins(24, 20, 24, 20)
        beh_l.setSpacing(16)

        beh_hdr = QLabel("BEHAVIOR")
        beh_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        beh_l.addWidget(beh_hdr)

        cfg = load_config()

        self.chk_tray = QCheckBox("Minimize to system tray on close")
        self.chk_tray.setChecked(cfg.get("minimize_to_tray", True))
        self.chk_tray.setStyleSheet(self._checkbox_style())
        self.chk_tray.toggled.connect(lambda v: save_config("minimize_to_tray", v))
        beh_l.addWidget(self.chk_tray)

        self.chk_autostart = QCheckBox("Auto-start node on launch")
        self.chk_autostart.setChecked(cfg.get("auto_start_node", False))
        self.chk_autostart.setStyleSheet(self._checkbox_style())
        self.chk_autostart.toggled.connect(lambda v: save_config("auto_start_node", v))
        beh_l.addWidget(self.chk_autostart)

        # Master IP
        ip_row = QHBoxLayout()
        ip_lbl = QLabel("Master Server IP")
        ip_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        ip_row.addWidget(ip_lbl)
        ip_row.addStretch()
        self.master_ip_field = QLineEdit(cfg.get("master_ip", "127.0.0.1"))
        self.master_ip_field.setFixedSize(180, 34)
        self.master_ip_field.setPlaceholderText("127.0.0.1")
        self.master_ip_field.setStyleSheet(f"""
            QLineEdit {{
                background: {COLORS['bg_input']}; border: 1px solid {COLORS['border']};
                border-radius: 10px; color: {COLORS['text_primary']}; padding: 0 12px;
                font-size: 14px; font-family: 'Consolas', monospace;
            }}
            QLineEdit:focus {{ border-color: {COLORS['brand']}; }}
        """)
        self.master_ip_field.editingFinished.connect(self._on_master_ip_changed)
        ip_row.addWidget(self.master_ip_field)
        beh_l.addLayout(ip_row)

        ip_hint = QLabel("Requires restart to take effect.")
        ip_hint.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        beh_l.addWidget(ip_hint)

        layout.addWidget(beh_card)

        # ═══ PAYOUT ═══
        pay_card = ModernCard()
        pay_l = QVBoxLayout(pay_card)
        pay_l.setContentsMargins(24, 20, 24, 20)
        pay_l.setSpacing(12)

        pay_hdr = QLabel("PAYOUT METHOD")
        pay_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        pay_l.addWidget(pay_hdr)

        pay_hint = QLabel("Configure how you receive your earnings")
        pay_hint.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
        pay_l.addWidget(pay_hint)

        self.settings_pay_method = QComboBox()
        self.settings_pay_method.addItems(["PIX", "USDT (TRC20)", "USDT (ERC20)", "USDT (Polygon)", "BTC", "PayPal", "Bank Transfer (SWIFT)"])
        self.settings_pay_method.setFixedHeight(38)
        self.settings_pay_method.setStyleSheet(f"""
            QComboBox {{ background: {COLORS['bg_input']}; color: {COLORS['text_primary']}; border: 1px solid {COLORS['border']}; border-radius: 10px; padding: 0 12px; font-size: 14px; }}
            QComboBox::drop-down {{ border: none; width: 30px; }}
            QComboBox::down-arrow {{ image: none; border: none; }}
            QComboBox QAbstractItemView {{ background: {COLORS['bg_tertiary']}; color: {COLORS['text_primary']}; selection-background-color: {COLORS['brand']}; border: 1px solid {COLORS['border']}; border-radius: 10px; padding: 4px; }}
        """)
        saved_method = cfg.get("payout_method", "PIX")
        idx = self.settings_pay_method.findText(saved_method)
        if idx >= 0: self.settings_pay_method.setCurrentIndex(idx)
        pay_l.addWidget(self.settings_pay_method)

        self.settings_pay_addr = QLineEdit(cfg.get("payout_address", ""))
        self.settings_pay_addr.setPlaceholderText("Payment address or key")
        self.settings_pay_addr.setFixedHeight(38)
        self.settings_pay_addr.setStyleSheet(f"""
            QLineEdit {{ background: {COLORS['bg_input']}; border: 1px solid {COLORS['border']};
                        border-radius: 10px; color: {COLORS['text_primary']}; padding: 0 12px; font-size: 14px; }}
            QLineEdit:focus {{ border-color: {COLORS['brand']}; }}
        """)
        pay_l.addWidget(self.settings_pay_addr)

        self._save_pay_btn = QPushButton("Save Payout Settings")
        self._save_pay_btn.setFixedHeight(38)
        self._save_pay_btn.setCursor(Qt.PointingHandCursor)
        self._save_pay_btn.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['brand']}; color: #fff; border: none; border-radius: 10px; font-size: 14px; font-weight: 600; }}
            QPushButton:hover {{ background: {COLORS['brand_hover']}; }}
        """)
        self._save_pay_btn.clicked.connect(self._save_payout)
        pay_l.addWidget(self._save_pay_btn)

        layout.addWidget(pay_card)

        # ═══ ABOUT ═══
        about_card = ModernCard()
        about_l = QVBoxLayout(about_card)
        about_l.setContentsMargins(24, 20, 24, 20)
        about_l.setSpacing(10)

        about_hdr = QLabel("ABOUT")
        about_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        about_l.addWidget(about_hdr)

        for label, val in [("Version", f"v{APP_VERSION}"), ("Node ID", (load_config().get("wallet_id") or "Not registered")[:16])]:
            r = QHBoxLayout()
            k = QLabel(label)
            k.setStyleSheet(f"color: {COLORS['text_secondary']}; font-size: 12px; border: none;")
            r.addWidget(k)
            r.addStretch()
            v = QLabel(val)
            v.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 12px; font-weight: 600; border: none; font-family: 'Consolas', monospace;")
            r.addWidget(v)
            about_l.addLayout(r)

        layout.addWidget(about_card)

        # ═══ HARDWARE PROTECTION ═══
        prot_card = ModernCard()
        prot_l = QVBoxLayout(prot_card)
        prot_l.setContentsMargins(24, 20, 24, 20)
        prot_l.setSpacing(16)

        prot_hdr = QLabel("HARDWARE PROTECTION")
        prot_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        prot_l.addWidget(prot_hdr)

        spinbox_style = f"""
            QSpinBox {{
                background: {COLORS['bg_input']}; border: 1px solid {COLORS['border']};
                border-radius: 8px; color: {COLORS['text_primary']}; padding: 0 8px; font-size: 12px;
            }}
            QSpinBox:focus {{ border-color: {COLORS['brand']}; }}
            QSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 16px;
                border: none; border-left: 1px solid {COLORS['border']}; border-bottom: 1px solid {COLORS['border']}; }}
            QSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 16px;
                border: none; border-left: 1px solid {COLORS['border']}; }}
        """

        # Temperature limit
        temp_row = QHBoxLayout()
        temp_lbl = QLabel("GPU Temperature Limit")
        temp_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        temp_row.addWidget(temp_lbl)
        temp_row.addStretch()
        self.spin_temp = QSpinBox()
        self.spin_temp.setRange(60, 95)
        self.spin_temp.setValue(cfg.get("temp_limit", 85))
        self.spin_temp.setSuffix("\u00B0C")
        self.spin_temp.setFixedSize(100, 34)
        self.spin_temp.setStyleSheet(spinbox_style)
        self.spin_temp.valueChanged.connect(lambda v: save_config("temp_limit", v))
        temp_row.addWidget(self.spin_temp)
        prot_l.addLayout(temp_row)

        # Power limit
        power_row = QHBoxLayout()
        power_lbl = QLabel("GPU Power Limit")
        power_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        power_row.addWidget(power_lbl)
        power_row.addStretch()
        self.spin_power = QSpinBox()
        self.spin_power.setRange(50, 100)
        self.spin_power.setValue(cfg.get("power_limit_pct", 100))
        self.spin_power.setSuffix("%")
        self.spin_power.setFixedSize(100, 34)
        self.spin_power.setStyleSheet(spinbox_style)
        self.spin_power.valueChanged.connect(lambda v: save_config("power_limit_pct", v))
        power_row.addWidget(self.spin_power)
        prot_l.addLayout(power_row)

        # VRAM reserve
        vram_row = QHBoxLayout()
        vram_lbl = QLabel("VRAM Reserve")
        vram_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        vram_row.addWidget(vram_lbl)
        vram_row.addStretch()
        self.spin_vram = QSpinBox()
        self.spin_vram.setRange(0, 8)
        self.spin_vram.setValue(cfg.get("vram_reserve_gb", 1))
        self.spin_vram.setSuffix(" GB")
        self.spin_vram.setFixedSize(100, 34)
        self.spin_vram.setStyleSheet(spinbox_style)
        self.spin_vram.valueChanged.connect(lambda v: save_config("vram_reserve_gb", v))
        vram_row.addWidget(self.spin_vram)
        prot_l.addLayout(vram_row)

        prot_desc = QLabel("Limits are enforced when the node is active to protect your hardware.")
        prot_desc.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        prot_desc.setWordWrap(True)
        prot_l.addWidget(prot_desc)

        layout.addWidget(prot_card)

        # ═══ GPU RESOURCE LIMITS ═══
        gpu_card = ModernCard()
        gpu_l = QVBoxLayout(gpu_card)
        gpu_l.setContentsMargins(24, 20, 24, 20)
        gpu_l.setSpacing(16)

        gpu_hdr = QLabel("GPU RESOURCE LIMITS")
        gpu_hdr.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; border: none;")
        gpu_l.addWidget(gpu_hdr)

        gpu_desc = QLabel("Limit GPU usage so you can game or work while earning. Training pauses automatically when external GPU activity is detected.")
        gpu_desc.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        gpu_desc.setWordWrap(True)
        gpu_l.addWidget(gpu_desc)

        # Max GPU Usage
        gpu_row = QHBoxLayout()
        gpu_lbl = QLabel("Max GPU Usage")
        gpu_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        gpu_row.addWidget(gpu_lbl)
        gpu_row.addStretch()
        self.gpu_limit_spin = QSpinBox()
        self.gpu_limit_spin.setRange(10, 100)
        self.gpu_limit_spin.setValue(int(cfg.get('max_gpu_percent', 95)))
        self.gpu_limit_spin.setSuffix("%")
        self.gpu_limit_spin.setFixedSize(100, 34)
        self.gpu_limit_spin.setStyleSheet(spinbox_style)
        self.gpu_limit_spin.valueChanged.connect(lambda v: save_config('max_gpu_percent', v))
        gpu_row.addWidget(self.gpu_limit_spin)
        gpu_l.addLayout(gpu_row)

        # Idle Detection Threshold
        idle_row = QHBoxLayout()
        idle_lbl = QLabel("Idle Detection Threshold")
        idle_lbl.setStyleSheet(f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600; border: none;")
        idle_row.addWidget(idle_lbl)
        idle_row.addStretch()
        self.idle_spin = QSpinBox()
        self.idle_spin.setRange(5, 50)
        self.idle_spin.setValue(int(cfg.get('idle_threshold', 15)))
        self.idle_spin.setSuffix("%")
        self.idle_spin.setFixedSize(100, 34)
        self.idle_spin.setStyleSheet(spinbox_style)
        self.idle_spin.valueChanged.connect(lambda v: save_config('idle_threshold', v))
        idle_row.addWidget(self.idle_spin)
        gpu_l.addLayout(idle_row)

        gpu_note = QLabel("Training auto-pauses when GPU usage exceeds the max limit, and resumes when it drops below the idle threshold.")
        gpu_note.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 12px; border: none;")
        gpu_note.setWordWrap(True)
        gpu_l.addWidget(gpu_note)

        layout.addWidget(gpu_card)

        layout.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll)

    def _save_payout(self):
        method = self.settings_pay_method.currentText()
        addr = self.settings_pay_addr.text().strip()
        save_config("payout_method", method)
        save_config("payout_address", addr)
        # Visual feedback
        self._save_pay_btn.setText("\u2713  Saved")
        self._save_pay_btn.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['brand']}; color: #fff; border: none; border-radius: 8px; font-size: 12px; font-weight: 600; }}
        """)
        QTimer.singleShot(2000, self._reset_save_btn)

    def _reset_save_btn(self):
        self._save_pay_btn.setText("Save Payout Settings")
        self._save_pay_btn.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['brand']}; color: #fff; border: none; border-radius: 10px; font-size: 14px; font-weight: 600; }}
            QPushButton:hover {{ background: {COLORS['brand_hover']}; }}
        """)

    def _on_master_ip_changed(self):
        global FORCE_MASTER_IP
        ip = self.master_ip_field.text().strip()
        if not ip:
            ip = "127.0.0.1"
            self.master_ip_field.setText(ip)
        save_config("master_ip", ip)
        FORCE_MASTER_IP = ip

    def _checkbox_style(self):
        return f"""
            QCheckBox {{
                color: {COLORS['text_primary']}; font-size: 14px; spacing: 10px; border: none;
            }}
            QCheckBox::indicator {{
                width: 18px; height: 18px; border-radius: 4px;
                border: 2px solid {COLORS['border']};
                background: {COLORS['bg_input']};
            }}
            QCheckBox::indicator:checked {{
                background: {COLORS['brand']}; border-color: {COLORS['brand']};
            }}
            QCheckBox::indicator:hover {{
                border-color: {COLORS['brand']};
            }}
        """

    def _apply_toggle_styles(self):
        active_style = f"""
            QPushButton {{
                background: {COLORS['brand']}; color: #FFFFFF; border: none;
                border-radius: 8px; font-size: 12px; font-weight: 700;
            }}
        """
        inactive_style = f"""
            QPushButton {{
                background: {COLORS['bg_tertiary']}; color: {COLORS['text_secondary']}; border: 1px solid {COLORS['border']};
                border-radius: 8px; font-size: 12px; font-weight: 600;
            }}
            QPushButton:hover {{ border-color: {COLORS['brand']}; color: {COLORS['text_primary']}; }}
        """
        if self._current_theme == "light":
            self.btn_light.setStyleSheet(active_style)
            self.btn_dark.setStyleSheet(inactive_style)
        else:
            self.btn_light.setStyleSheet(inactive_style)
            self.btn_dark.setStyleSheet(active_style)

    def _select_theme(self, name):
        if name == self._current_theme:
            return
        self._current_theme = name
        self._apply_toggle_styles()
        self.theme_changed.emit(name)

# --- NAVIGATION & MAIN ---

class ProfileFrame(QFrame):
    logout_signal = pyqtSignal()
    theme_signal = pyqtSignal()

    def __init__(self, email):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"QFrame {{ background: {COLORS['bg_tertiary']}; border-radius: 10px; border: 1px solid {COLORS['border_subtle']}; }} QFrame:hover {{ background: {COLORS['bg_hover']}; border-color: {COLORS['border']}; }}")
        pl = QHBoxLayout(self)
        pl.setContentsMargins(12, 10, 12, 10)
        pl.setSpacing(10)

        initial = email[0].upper() if email else "?"
        avatar = QLabel(initial)
        avatar.setFixedSize(32, 32)
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setStyleSheet(f"""
            background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {COLORS['brand']},stop:1 {COLORS['info']});
            color: #FFFFFF; font-size: 14px; font-weight: 700; border-radius: 16px; border: none;
        """)
        pl.addWidget(avatar)

        vl = QVBoxLayout()
        vl.setSpacing(1)
        display_email = email if len(email) <= 20 else email[:18] + "\u2026"
        self.lbl_email = QLabel(display_email)
        self.lbl_email.setStyleSheet(f"font-weight: 600; font-size: 12px; color: {COLORS['text_primary']}; border: none; background: transparent;")
        vl.addWidget(self.lbl_email)

        self.lbl_status = QLabel("Online")
        self.lbl_status.setStyleSheet(f"color: {COLORS['brand']}; font-size: 11px; border: none; background: transparent;")
        vl.addWidget(self.lbl_status)

        pl.addLayout(vl)
        pl.addStretch()

        # #20 — Context menu instead of direct logout
        self._menu = QMenu(self)
        self._menu.setStyleSheet(f"""
            QMenu {{ background: {COLORS['bg_secondary']}; color: {COLORS['text_primary']}; border: 1px solid {COLORS['border']}; border-radius: 8px; padding: 4px; }}
            QMenu::item {{ padding: 8px 24px 8px 16px; border-radius: 4px; }}
            QMenu::item:selected {{ background: {COLORS['bg_hover']}; }}
            QMenu::separator {{ height: 1px; background: {COLORS['border']}; margin: 4px 8px; }}
        """)

        theme_name = load_config().get("theme", "light")
        theme_label = "Switch to Dark" if theme_name == "light" else "Switch to Light"
        act_theme = self._menu.addAction(theme_label)
        act_theme.triggered.connect(self.theme_signal.emit)

        # #16 — Auto-start with Windows
        if os.name == 'nt':
            self._menu.addSeparator()
            act_autostart = self._menu.addAction("Auto-start with Windows")
            act_autostart.setCheckable(True)
            act_autostart.setChecked(load_config().get("autostart", False))
            act_autostart.triggered.connect(self._toggle_autostart)

        self._menu.addSeparator()

        act_about = self._menu.addAction(f"About Elysium v{APP_VERSION}")
        act_about.setEnabled(False)

        self._menu.addSeparator()

        act_logout = self._menu.addAction("Sign Out")
        act_logout.triggered.connect(self.logout_signal.emit)

    def _toggle_autostart(self, checked):
        """#16 — Toggle Windows auto-start via registry."""
        save_config("autostart", checked)
        if os.name == 'nt':
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE)
            try:
                if checked:
                    exe = sys.executable if not getattr(sys, 'frozen', False) else str(Path(sys.executable))
                    winreg.SetValueEx(key, "ElysiumClient", 0, winreg.REG_SZ, f'"{exe}"')
                else:
                    try: winreg.DeleteValue(key, "ElysiumClient")
                    except FileNotFoundError: pass
            finally:
                winreg.CloseKey(key)

    def mousePressEvent(self, event):
        self._menu.exec_(self.mapToGlobal(event.pos()))

class NotificationManager:
    """System tray toast notifications for earnings, jobs, and milestones."""

    TYPES = {
        'earnings': {'title': 'Earnings Update', 'icon': QSystemTrayIcon.Information},
        'job_complete': {'title': 'Job Complete', 'icon': QSystemTrayIcon.Information},
        'job_failed': {'title': 'Job Failed', 'icon': QSystemTrayIcon.Warning},
        'milestone': {'title': 'Milestone Reached!', 'icon': QSystemTrayIcon.Information},
        'daily_summary': {'title': 'Daily Summary', 'icon': QSystemTrayIcon.Information},
        'connection': {'title': 'Connection Status', 'icon': QSystemTrayIcon.Warning},
    }

    # Milestone thresholds in USD
    MILESTONES = [1, 5, 10, 25, 50, 100, 250, 500, 1000]

    # Minimum seconds between repeated notifications of the same type
    COOLDOWNS = {
        'earnings': 30,
        'job_complete': 5,
        'job_failed': 5,
        'milestone': 5,
        'daily_summary': 3600,
        'connection': 60,
    }

    def __init__(self, tray_icon, config_fn=None):
        """
        Args:
            tray_icon: QSystemTrayIcon instance
            config_fn: callable that returns config dict
        """
        self.tray = tray_icon
        self._config_fn = config_fn or (lambda: {})
        self._last_earnings = 0.0
        self._last_connected = None  # Track connection state changes
        self._last_notify_time = {}  # type -> timestamp for cooldown
        # Restore previously notified milestones from persistent config
        saved = load_config().get('notified_milestones', [])
        self._notified_milestones = set(saved) if isinstance(saved, list) else set()

    def _is_enabled(self, notif_type):
        """Check if this notification type is enabled in user settings."""
        config = self._config_fn()
        notifications = config.get('notifications', {})
        # Default: all enabled except daily_summary
        defaults = {'earnings': True, 'job_complete': True, 'job_failed': True,
                     'milestone': True, 'daily_summary': False, 'connection': True}
        return notifications.get(notif_type, defaults.get(notif_type, True))

    def notify(self, notif_type, message, duration_ms=5000):
        """Show a toast notification (with per-type cooldown to avoid spam)."""
        if not self._is_enabled(notif_type):
            return
        if not self.tray or not self.tray.isVisible():
            return

        # Enforce cooldown — skip if same type was shown too recently
        now = time.time()
        cooldown = self.COOLDOWNS.get(notif_type, 10)
        last = self._last_notify_time.get(notif_type, 0)
        if now - last < cooldown:
            return
        self._last_notify_time[notif_type] = now

        type_info = self.TYPES.get(notif_type, {'title': 'Elysium', 'icon': QSystemTrayIcon.Information})
        self.tray.showMessage(
            type_info['title'],
            message,
            type_info['icon'],
            duration_ms
        )

    def check_earnings_milestone(self, current_total):
        """Check if earnings crossed a milestone threshold."""
        for threshold in self.MILESTONES:
            if current_total >= threshold and threshold not in self._notified_milestones:
                self._notified_milestones.add(threshold)
                save_config('notified_milestones', sorted(self._notified_milestones))
                self.notify('milestone', f'You earned ${threshold}! Keep your node running to earn more.')

    def on_job_complete(self, job_id, earnings=None):
        """Notify when a job finishes."""
        msg = f'Job {job_id} completed successfully!'
        if earnings:
            msg += f' Earned: ${earnings:.4f}'
        self.notify('job_complete', msg)

    def on_job_failed(self, job_id, error=None):
        """Notify when a job fails."""
        msg = f'Job {job_id} failed.'
        if error:
            msg += f' Error: {error[:100]}'
        self.notify('job_failed', msg)

    def on_earnings_update(self, new_balance, earned_delta):
        """Notify on significant earnings changes."""
        if earned_delta >= 0.01:  # Only notify for meaningful amounts
            self.notify('earnings', f'You earned ${earned_delta:.4f}. Balance: ${new_balance:.4f}')
        self.check_earnings_milestone(new_balance)

    def on_daily_summary(self, total_today, jobs_today):
        """Show daily earnings summary."""
        self.notify('daily_summary', f"Today: ${total_today:.4f} earned from {jobs_today} jobs.")

    def on_connection_change(self, connected):
        """Notify only when connection status actually changes."""
        if connected == self._last_connected:
            return  # No change — skip notification
        self._last_connected = connected
        if connected:
            self.notify('connection', 'Connected to Elysium network.')
        else:
            self.notify('connection', 'Lost connection to Elysium network. Retrying...')


class ElysiumApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ELYSIUM CLIENT")
        # Restore saved window geometry or use default
        saved_geo = load_config().get("window_geometry")
        if saved_geo and isinstance(saved_geo, list) and len(saved_geo) == 4:
            self.setGeometry(saved_geo[0], saved_geo[1], saved_geo[2], saved_geo[3])
        else:
            self.resize(1100, 750)

        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.gripSize = 10

        self.main_container = AccentFrame(radius=8)
        self.main_container.setObjectName("MainFrame")
        self.main_container.setStyleSheet(f"#MainFrame {{ background-color: {COLORS['bg_primary']}; border-radius: 8px; border: 1px solid {COLORS['border']}; }}")
        self.main_container.set_accent([(0, QColor(COLORS['brand'])), (0.5, QColor(COLORS['info'])), (1, QColor(COLORS['brand']))])

        outer_layout = QVBoxLayout()
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(self.main_container)

        wrapper = QWidget()
        wrapper.setLayout(outer_layout)
        self.setCentralWidget(wrapper)

        self.layout = QVBoxLayout(self.main_container)
        self.layout.setContentsMargins(0,3,0,0)
        self.layout.setSpacing(0)

        self.title_bar = TitleBar(self)
        self.layout.addWidget(self.title_bar)

        self.root_stack = QStackedWidget()
        self.layout.addWidget(self.root_stack)

        self.login_ui = LoginWidget()
        self.login_ui.switch_signal.connect(lambda: self.root_stack.setCurrentIndex(1))
        self.login_ui.success_signal.connect(self._after_auth)
        self.root_stack.addWidget(self.login_ui)

        self.register_ui = RegisterWidget()
        self.register_ui.switch_signal.connect(lambda: self.root_stack.setCurrentIndex(0))
        self.register_ui.success_signal.connect(self._after_auth)
        self.root_stack.addWidget(self.register_ui)

        self.dash_container = QWidget()
        self.root_stack.addWidget(self.dash_container)  # index 2

        self.onboarding = OnboardingWizard()
        self.onboarding.complete_signal.connect(self.init_dashboard)
        self.root_stack.addWidget(self.onboarding)  # index 3

        if load_config().get("wallet_id"):
            if load_config().get("onboarding_complete"):
                self.init_dashboard()
            else:
                self.root_stack.setCurrentIndex(3)  # show wizard
        else:
            self.root_stack.setCurrentIndex(0)

        self.sizegrip = QSizeGrip(self.main_container)
        self.sizegrip.setVisible(True)

        # --- SYSTEM TRAY SETUP ---
        self.tray_icon = QSystemTrayIcon(self)

        # Load Custom Logo (Optimized)
        logo_path = EXEC_DIR / "images" / "els_logo-removebg-preview.png"
        cropped_path = EXEC_DIR / "images" / "els_logo_cropped.png"

        icon_path = cropped_path if cropped_path.exists() else logo_path

        if icon_path.exists():
            app_icon = QIcon(str(icon_path))
            self.setWindowIcon(app_icon)
            self.tray_icon.setIcon(app_icon)
        else:
            # Fallback
            self.tray_icon.setIcon(self.style().standardIcon(QStyle.SP_ComputerIcon))

        # Create tray menu
        tray_menu = QMenu()

        restore_action = QAction("Show Window", self)
        restore_action.triggered.connect(self.show)
        tray_menu.addAction(restore_action)

        quit_action = QAction("Quit Elysium", self)
        quit_action.triggered.connect(self.quit_application)
        tray_menu.addAction(quit_action)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self.on_tray_icon_activated)
        self.tray_icon.show()

        # --- Notification Manager ---
        self.notification_mgr = NotificationManager(self.tray_icon, load_config)

        # Gamification Variables
        self.compute_score = 1.0
        self._earned_today = 0.0
        self._last_known_balance = 0.0

    def closeEvent(self, event):
        minimize = load_config().get("minimize_to_tray", True)
        if minimize and self.tray_icon.isVisible():
            self.hide()
            event.ignore()
        else:
            event.accept()

    def quit_application(self):
        geo = self.geometry()
        save_config("window_geometry", [geo.x(), geo.y(), geo.width(), geo.height()])
        self._stop_all_threads()
        # Clean any leftover training artifacts
        try:
            from elysium_cleanup import cleanup_training_artifacts
            cleanup_training_artifacts()
        except Exception:
            pass
        self.tray_icon.hide()
        QApplication.quit()

    def on_tray_icon_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.show()
            self.activateWindow()

    def resizeEvent(self, event):
        rect = self.rect()
        self.sizegrip.move(rect.right() - self.sizegrip.width(), rect.bottom() - self.sizegrip.height())
        super().resizeEvent(event)

    def _hit_test(self, pos: QPoint):
        rect = self.rect()
        x, y = pos.x(), pos.y()
        w, h = rect.width(), rect.height()

        left = x < self.gripSize
        right = x > w - self.gripSize
        top = y < self.gripSize
        bottom = y > h - self.gripSize

        if top and left: return Qt.SizeFDiagCursor
        if top and right: return Qt.SizeBDiagCursor
        if bottom and left: return Qt.SizeBDiagCursor
        if bottom and right: return Qt.SizeFDiagCursor
        if left: return Qt.SizeHorCursor
        if right: return Qt.SizeHorCursor
        if top: return Qt.SizeVerCursor
        if bottom: return Qt.SizeVerCursor
        return None

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            cursor = self._hit_test(event.pos())
            if cursor:
                if cursor == Qt.SizeHorCursor:
                    if event.pos().x() < self.width() / 2: self.windowHandle().startSystemResize(Qt.LeftEdge)
                    else: self.windowHandle().startSystemResize(Qt.RightEdge)
                elif cursor == Qt.SizeVerCursor:
                    if event.pos().y() < self.height() / 2: self.windowHandle().startSystemResize(Qt.TopEdge)
                    else: self.windowHandle().startSystemResize(Qt.BottomEdge)
            else:
                if event.pos().y() < 45: self.windowHandle().startSystemMove()

    def mouseMoveEvent(self, event: QMouseEvent):
        cursor = self._hit_test(event.pos())
        if cursor: self.setCursor(cursor)
        else: self.unsetCursor()
        super().mouseMoveEvent(event)

    def _after_auth(self):
        """Called after login/register. Shows onboarding if first time, else dashboard."""
        if load_config().get("onboarding_complete"):
            self.init_dashboard()
        else:
            self.root_stack.setCurrentIndex(3)

    def init_dashboard(self):
        self.root_stack.setCurrentIndex(2)
        if self.dash_container.layout(): QWidget().setLayout(self.dash_container.layout())

        dash_layout = QHBoxLayout(self.dash_container)
        dash_layout.setContentsMargins(0,0,0,0)
        dash_layout.setSpacing(0)

        sidebar = QWidget()
        sidebar.setFixedWidth(220)
        sidebar.setStyleSheet(f"background:{COLORS['bg_secondary']}; border-right:1px solid {COLORS['border']};")
        sl = QVBoxLayout(sidebar); sl.setContentsMargins(14, 20, 14, 14); sl.setSpacing(4)

        # Sidebar brand
        sb_brand = QLabel("ELYSIUM")
        sb_brand.setStyleSheet(f"color: {COLORS['brand']}; font-size: 12px; font-weight: 700; letter-spacing: 2px; border: none; padding-left: 18px;")
        sl.addWidget(sb_brand)
        sl.addSpacing(20)

        # Section: Mining
        sec_mining = QLabel("MINING")
        sec_mining.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; padding-left: 18px;")
        sl.addWidget(sec_mining)
        sl.addSpacing(4)

        self.btn_dash = SidebarButton("Dashboard", True)
        self.btn_hw = SidebarButton("Hardware")
        self.btn_wall = SidebarButton("Wallet")

        for b in [self.btn_dash, self.btn_hw, self.btn_wall]:
            sl.addWidget(b); b.clicked.connect(self.nav)

        sl.addSpacing(14)

        # Section: System
        sec_system = QLabel("SYSTEM")
        sec_system.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; padding-left: 18px;")
        sl.addWidget(sec_system)
        sl.addSpacing(4)

        self.btn_term = SidebarButton("Terminal")
        self.btn_settings = SidebarButton("Settings")
        sl.addWidget(self.btn_term); self.btn_term.clicked.connect(self.nav)
        sl.addWidget(self.btn_settings); self.btn_settings.clicked.connect(self.nav)

        sl.addStretch()

        email = load_config().get("user_email", "Worker Node")
        self.prof = ProfileFrame(email)
        self.prof.logout_signal.connect(self._confirm_logout)  # #9 — confirm before logout
        self.prof.theme_signal.connect(self._toggle_theme_from_profile)
        sl.addWidget(self.prof)

        dash_layout.addWidget(sidebar)

        self.content_stack = QStackedWidget(); self.content_stack.setContentsMargins(32,24,32,24)
        self.tab_dash = DashboardTab()
        self.tab_hw = HardwareTab()
        self.tab_wall = WalletTab()
        self.tab_term = TerminalTab()
        self.tab_settings = SettingsTab()
        self.tab_settings.theme_changed.connect(self.apply_theme)

        for t in [self.tab_dash, self.tab_hw, self.tab_wall, self.tab_term, self.tab_settings]:
            self.content_stack.addWidget(t)
        dash_layout.addWidget(self.content_stack)

        self.root_stack.setCurrentIndex(2)
        self.start_threads()

        # Auto-start node if configured
        if load_config().get("auto_start_node", False):
            QTimer.singleShot(500, self.toggle_node)

    def logout(self):
        save_config("wallet_id", "")
        self.node_active = False
        self.root_stack.setCurrentIndex(0)

    def _stop_all_threads(self):
        """#5 — Clean shutdown of all background threads."""
        if hasattr(self, 'node_thread') and self.node_thread:
            self.node_thread.stop()
            self.node_active = False
        if hasattr(self, 'poll') and self.poll.isRunning():
            self.poll.stop()
        if hasattr(self, 'hw') and self.hw.isRunning():
            self.hw.stop()
        if hasattr(self, 'conn_checker') and self.conn_checker.isRunning():
            self.conn_checker.stop()

    def _confirm_logout(self):
        """#9 — Confirm before signing out, warn if node is running."""
        if hasattr(self, 'node_active') and self.node_active:
            reply = QMessageBox.question(
                self, "Sign Out",
                "Your node is still running. Signing out will stop it.\n\nContinue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                return
        self._stop_all_threads()
        # Clean training artifacts on logout
        try:
            from elysium_cleanup import cleanup_training_artifacts
            cleanup_training_artifacts()
        except Exception:
            pass
        self.logout()

    def _toggle_theme_from_profile(self):
        current = load_config().get("theme", "light")
        new_theme = "dark" if current == "light" else "light"
        self.apply_theme(new_theme)

    def start_threads(self):
        # Avoid creating duplicate threads on theme switch / reinit
        if not hasattr(self, 'node_active'):
            self.node_active = False
            self.node_thread = None

        try: self.tab_dash.btn_start.clicked.disconnect(self.toggle_node)
        except Exception: pass
        self.tab_dash.btn_start.clicked.connect(self.toggle_node)

        if not hasattr(self, 'poll') or not self.poll.isRunning():
            self.poll = PollThread()
            self.poll.start()

        # Reconnect signals to new tab instances
        try: self.poll.balance_sig.disconnect()
        except Exception: pass
        self.poll.balance_sig.connect(self.tab_wall.update_balance)
        self.poll.balance_sig.connect(self.tab_hw.update_balance)
        self.poll.balance_sig.connect(self.tab_dash.update_balance)
        self.poll.balance_sig.connect(self._on_balance_update)  # #12

        if not hasattr(self, 'hw') or not self.hw.isRunning():
            self.hw = HardwareThread()
            self.hw.start()

        try: self.hw.hw_sig.disconnect()
        except Exception: pass
        self.hw.hw_sig.connect(self.on_hw)

        try: self.hw.protection_sig.disconnect()
        except Exception: pass
        self.hw.protection_sig.connect(self._on_hw_protection)

        # #11 — ConnectionChecker for real server status
        if not hasattr(self, 'conn_checker') or not self.conn_checker.isRunning():
            self.conn_checker = ConnectionChecker()
            self.conn_checker.start()

        try: self.conn_checker.status_sig.disconnect()
        except Exception: pass
        self.conn_checker.status_sig.connect(self._on_connection_status)

        # #17 — Check for updates on startup only (not on theme switch)
        if not hasattr(self, '_update_checked'):
            self._update_checked = True
            QTimer.singleShot(3000, self._check_for_updates)

    def nav(self):
        s = self.sender()
        for b in [self.btn_dash, self.btn_hw, self.btn_wall, self.btn_term, self.btn_settings]: b.update_style(False)
        s.update_style(True)
        target = 0
        if s == self.btn_dash: target = 0
        elif s == self.btn_hw: target = 1
        elif s == self.btn_wall: target = 2
        elif s == self.btn_term: target = 3
        elif s == self.btn_settings: target = 4
        if self.content_stack.currentIndex() != target:
            self._animate_tab(target)
        else:
            self.content_stack.setCurrentIndex(target)

    def _animate_tab(self, index):
        """#19 — Fade-in tab transition using an overlay so child effects are preserved."""
        # Cancel any running animation first
        if hasattr(self, '_tab_anim') and self._tab_anim is not None:
            self._tab_anim.stop()
            if hasattr(self, '_fade_overlay') and self._fade_overlay is not None:
                self._fade_overlay.hide()
                self._fade_overlay.deleteLater()
                self._fade_overlay = None

        self.content_stack.setCurrentIndex(index)
        widget = self.content_stack.widget(index)

        # Use a transparent overlay for the fade instead of setGraphicsEffect
        # This avoids destroying QGraphicsDropShadowEffect on child widgets
        self._fade_overlay = QWidget(widget)
        self._fade_overlay.setGeometry(widget.rect())
        self._fade_overlay.setStyleSheet(f"background-color: {COLORS['bg_primary']};")
        self._fade_overlay.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._fade_overlay.show()
        self._fade_overlay.raise_()

        effect = QGraphicsOpacityEffect(self._fade_overlay)
        self._fade_overlay.setGraphicsEffect(effect)

        self._tab_anim = QPropertyAnimation(effect, b"opacity")
        self._tab_anim.setDuration(120)
        self._tab_anim.setStartValue(1.0)
        self._tab_anim.setEndValue(0.0)
        self._tab_anim.setEasingCurve(QEasingCurve.OutCubic)

        overlay_ref = self._fade_overlay
        def _cleanup():
            if overlay_ref is not None:
                overlay_ref.hide()
                overlay_ref.deleteLater()
            if self._fade_overlay is overlay_ref:
                self._fade_overlay = None
        self._tab_anim.finished.connect(_cleanup)
        self._tab_anim.start()

    def toggle_node(self):
        if not self.node_active:
            self._crash_count = 0  # Reset crash counter on successful start
            self.node_thread = NodeThread()
            self.node_thread.log_sig.connect(self.tab_term.append_log)
            self.node_thread.wallet_id_sig.connect(self.poll.set_wallet_id)
            self.node_thread.crashed_sig.connect(self._on_node_crash)  # #8
            self.node_thread.start()
            self.node_active = True
            self.tab_dash.set_online()
            self._update_tray_tooltip()
            self.notification_mgr.notify('connection', 'Node started \u2014 contributing to network', 3000)

        else:
            if self.node_thread: self.node_thread.stop()
            self.node_active = False
            self.tab_dash.set_standby()
            self._update_tray_tooltip()

    def _on_hw_protection(self, reason):
        """Stop the node when hardware protection limits are exceeded."""
        if not self.node_active:
            return
        log.warning(f"Hardware protection triggered: {reason}")
        self.tab_term.append_log(f"[PROTECTION] {reason} — stopping node")
        self.toggle_node()  # stops the node
        self.notification_mgr.notify('connection', f'Hardware Protection: {reason}', 5000)

    def on_hw(self, d):
        self.compute_score = d.get('score', 1.0)
        # Scale profitability by GPU usage limit — if user caps at 50%, earnings halve
        gpu_cap = load_config().get('max_gpu_percent', 100) / 100.0
        daily = self.compute_score * PROFITABILITY_RATE * 24 * gpu_cap
        self.tab_dash.update_hw(d)
        self.tab_dash.update_profitability(daily, self.node_active)
        self.tab_hw.update_hw(d, self.node_active, gpu_cap)
        self._update_tray_tooltip()

        # First-run GPU profile store
        if not hasattr(self, '_gpu_profiled'):
            self._gpu_profiled = True
            if not load_config().get("gpu_profile") and d.get('gpus'):
                profile = {
                    "gpu_count": len(d['gpus']),
                    "gpus": [{"name": g['name'], "vram_gb": g['vram_total_gb'], "score": g['score']} for g in d['gpus']],
                    "total_score": d.get('score', 1.0),
                    "detected_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                save_config("gpu_profile", profile)
                if self.tray_icon.isVisible():
                    names = ", ".join(g['name'] for g in d['gpus'])
                    self.tray_icon.showMessage("Elysium", f"Hardware detected: {names}", QSystemTrayIcon.Information, 3000)

    def _on_node_crash(self, reason):
        """#8 — Auto-detect crash, auto-restart up to 3 times."""
        if reason == "stopped":
            return  # Normal stop, not a crash
        self.node_active = False
        self.tab_dash.set_standby()
        self.tab_term.append_log(f"[WARN] Node stopped unexpectedly: {reason}")

        # Auto-restart with limit
        crash_count = getattr(self, '_crash_count', 0) + 1
        self._crash_count = crash_count
        max_retries = 3

        self.notification_mgr.notify('connection', f'Node stopped: {reason}', 5000)

        if crash_count <= max_retries:
            delay = min(5 * crash_count, 15)  # 5s, 10s, 15s
            self.tab_term.append_log(f"[INFO] Auto-restarting in {delay}s (attempt {crash_count}/{max_retries})...")
            QTimer.singleShot(delay * 1000, self._auto_restart_node)
        else:
            self.tab_term.append_log(f"[ERROR] Max restart attempts reached ({max_retries}). Please restart manually.")
            self._crash_count = 0

    def _auto_restart_node(self):
        """Attempt to restart the node after a crash."""
        if self.node_active:
            return  # Already running (user may have manually restarted)
        try:
            self.tab_term.append_log("[INFO] Auto-restarting node...")
            self.toggle_node()  # starts the node since node_active is False
        except Exception as e:
            self.tab_term.append_log(f"[ERROR] Auto-restart failed: {e}")

    def _on_connection_status(self, connected):
        """#11 — Update network status indicator on dashboard."""
        if connected:
            self.tab_dash.lbl_network.setText("Connected")
            self.tab_dash.lbl_network.setStyleSheet(f"color: {COLORS['brand']}; font-size: 14px; font-weight: 600; border: none;")
            if hasattr(self, 'prof'):
                self.prof.lbl_status.setText("Online")
                self.prof.lbl_status.setStyleSheet(f"color: {COLORS['brand']}; font-size: 11px; border: none; background: transparent;")
        else:
            self.tab_dash.lbl_network.setText("Disconnected")
            self.tab_dash.lbl_network.setStyleSheet(f"color: {COLORS['danger']}; font-size: 14px; font-weight: 600; border: none;")
            if hasattr(self, 'prof'):
                self.prof.lbl_status.setText("Offline")
                self.prof.lbl_status.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: 11px; border: none; background: transparent;")
        # Notify via NotificationManager
        self.notification_mgr.on_connection_change(connected)

    def _on_balance_update(self, amount):
        """Track earned today + tray tooltip + earnings/milestone notifications."""
        # Track earned today
        earned_delta = 0.0
        if amount > self._last_known_balance and self._last_known_balance > 0:
            earned_delta = amount - self._last_known_balance
            self._earned_today += earned_delta
            if hasattr(self, 'tab_dash'):
                self.tab_dash.update_earned_today(self._earned_today)
        self._last_known_balance = amount

        # Update tray tooltip
        self._update_tray_tooltip()

        # Earnings & milestone notifications via NotificationManager
        if earned_delta > 0:
            self.notification_mgr.on_earnings_update(amount, earned_delta)
        elif not hasattr(self, '_notified_first_earning') and amount > 0:
            self._notified_first_earning = True
            self.notification_mgr.notify('earnings', f'Earnings started! Balance: ${amount:.4f}', 3000)
            self.notification_mgr.check_earnings_milestone(amount)

    def _update_tray_tooltip(self):
        """Update system tray icon tooltip with current status info."""
        status = "Online" if getattr(self, 'node_active', False) else "Standby"
        score = getattr(self, 'compute_score', 1.0)
        gpu_cap = load_config().get('max_gpu_percent', 100) / 100.0
        daily = score * PROFITABILITY_RATE * 24 * gpu_cap if self.node_active else 0
        balance = getattr(self, '_last_known_balance', 0)
        earned = getattr(self, '_earned_today', 0)
        lines = [f"Elysium v{APP_VERSION}", f"Status: {status}", f"Score: {score:.0f}"]
        if self.node_active:
            lines.append(f"Profitability: ${daily:.2f}/day")
        if earned > 0:
            lines.append(f"Earned Today: ${earned:.4f}")
        lines.append(f"Balance: ${balance:.4f}")
        self.tray_icon.setToolTip("\n".join(lines))

    def _check_for_updates(self):
        """#17 — Check if a newer version is available (non-blocking)."""
        url = f"http://{FORCE_MASTER_IP}:5000/api/config/version"
        self._update_worker = AuthWorker(url, {}, method='get')
        self._update_worker.success.connect(self._on_update_check)
        self._update_worker.start()

    def _on_update_check(self, resp):
        """Check for updates and handle download/install."""
        try:
            import tempfile
            import shutil

            if resp.get('_status_code') != 200:
                return

            data = resp
            remote_version = data.get('version', '0.0.0')
            current_version = APP_VERSION
            download_url = data.get('download_url')
            signature_hex = data.get('signature')

            if not self._is_newer_version(remote_version, current_version):
                return

            if not download_url:
                # No download URL — fall back to tray notification only
                if self.tray_icon.isVisible():
                    self.tray_icon.showMessage(
                        "Elysium Update",
                        f"New version {remote_version} available",
                        QSystemTrayIcon.Information, 5000)
                return

            # Ask user
            reply = QMessageBox.question(
                self,
                'Update Available',
                f'Elysium {remote_version} is available (you have {current_version}).\n\n'
                f'Download and install the update?',
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes
            )

            if reply != QMessageBox.Yes:
                return

            # Download update in background thread
            self.statusBar().showMessage(f'Downloading update {remote_version}...')
            tmp_dir = tempfile.mkdtemp(prefix='elysium_update_')
            update_path = os.path.join(tmp_dir, 'elysium_update.exe')

            self._dl_worker = DownloadWorker(download_url, update_path)
            self._dl_tmp_dir = tmp_dir
            self._dl_signature = signature_hex
            self._dl_signing_key = data.get('signing_key', '')
            self._dl_remote_version = remote_version

            self._dl_worker.progress.connect(lambda b: self.statusBar().showMessage(
                f'Downloading update {remote_version}... ({b // 1024} KB)'))
            self._dl_worker.finished.connect(self._on_update_downloaded)
            self._dl_worker.error.connect(lambda msg: (
                self.statusBar().showMessage(''),
                QMessageBox.warning(self, 'Update Failed', f'Download failed: {msg}'),
                shutil.rmtree(tmp_dir, ignore_errors=True),
            ))
            self._dl_worker.start()

        except Exception as e:
            log.warning(f"Update check failed: {e}")

    def _on_update_downloaded(self, update_path):
        """Handle downloaded update file — verify and install."""
        import shutil

        self.statusBar().showMessage('')
        tmp_dir = self._dl_tmp_dir
        signature_hex = self._dl_signature
        remote_version = self._dl_remote_version

        # Verify Ed25519 signature
        if signature_hex:
            try:
                from elysium_crypto_v2 import verify_signature_with_public
                master_pub_hex = self._dl_signing_key
                if master_pub_hex:
                    with open(update_path, 'rb') as f:
                        update_bytes = f.read()
                    sig = bytes.fromhex(signature_hex)
                    pub = bytes.fromhex(master_pub_hex)
                    if not verify_signature_with_public(pub, update_bytes, sig):
                        QMessageBox.warning(self, 'Update Failed',
                            'Update signature verification failed. Update aborted for security.')
                        shutil.rmtree(tmp_dir, ignore_errors=True)
                        return
            except ImportError:
                pass  # No crypto module, skip verification

        # Replace exe and restart
        if getattr(sys, 'frozen', False):
            current_exe = sys.executable
            backup_path = current_exe + '.bak'

            try:
                if os.path.exists(backup_path):
                    os.remove(backup_path)
                os.rename(current_exe, backup_path)
                shutil.copy2(update_path, current_exe)

                QMessageBox.information(self, 'Update Complete',
                    f'Elysium has been updated to {remote_version}.\n'
                    f'The application will now restart.')

                # Restart
                subprocess.Popen([current_exe])
                self.close()
                sys.exit(0)
            except Exception as e:
                # Rollback
                if os.path.exists(backup_path) and not os.path.exists(current_exe):
                    os.rename(backup_path, current_exe)
                QMessageBox.warning(self, 'Update Failed', f'Failed to apply update: {e}')
        else:
            QMessageBox.information(self, 'Update Downloaded',
                f'Update downloaded to:\n{update_path}\n\nReplace your script manually.')

        shutil.rmtree(tmp_dir, ignore_errors=True)

    @staticmethod
    def _is_newer_version(remote, current):
        """Compare semantic version strings."""
        try:
            r_parts = [int(x) for x in remote.split('.')]
            c_parts = [int(x) for x in current.split('.')]
            return r_parts > c_parts
        except (ValueError, AttributeError):
            return False

    def apply_theme(self, theme_name):
        """Live theme switch — update COLORS and rebuild UI, preserving state."""
        COLORS.clear()
        COLORS.update(THEMES.get(theme_name, THEMES['light']))
        save_config("theme", theme_name)

        # Update shell elements
        self.main_container.setStyleSheet(f"#MainFrame {{ background-color: {COLORS['bg_primary']}; border-radius: 8px; border: 1px solid {COLORS['border']}; }}")
        self.main_container.set_accent([(0, QColor(COLORS['brand'])), (0.5, QColor(COLORS['info'])), (1, QColor(COLORS['brand']))])
        self.title_bar.update_theme()

        # Preserve active tab and session state before rebuild
        active_tab = self.content_stack.currentIndex() if hasattr(self, 'content_stack') else 0
        was_online = getattr(self, 'node_active', False)
        session_start = getattr(self.tab_dash, '_session_start', None) if hasattr(self, 'tab_dash') else None

        # Rebuild dashboard (sidebar + all tabs re-created with new COLORS)
        self.init_dashboard()

        # Restore active tab after rebuild
        if hasattr(self, 'content_stack'):
            self.content_stack.setCurrentIndex(active_tab)
            buttons = [self.btn_dash, self.btn_hw, self.btn_wall, self.btn_term, self.btn_settings]
            for i, b in enumerate(buttons):
                b.update_style(i == active_tab)

        # Restore node online state (uptime, button, accent bar)
        if was_online and hasattr(self, 'tab_dash'):
            self.tab_dash.set_online()
            # Skip spinning-up animation — go straight to ONLINE
            self.tab_dash.btn_start.set_state(NodeButton.ONLINE)
            self.tab_dash.hero_card.set_accent_progress(1.0)
            # Restore session timer from original start time
            if session_start:
                self.tab_dash._session_start = session_start
                self.tab_dash._session_timer.start(1000)

if __name__ == "__main__":
    # FIX: Force Windows to treat this as a standalone app for Taskbar Icon to work
    import ctypes
    myappid = 'elysium.provider.client.v1' # arbitrary string
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass

    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))

    # Set Global App Icon
    logo_path = EXEC_DIR / "images" / "els_logo-removebg-preview.png"
    cropped_path = EXEC_DIR / "images" / "els_logo_cropped.png"
    icon_path = cropped_path if cropped_path.exists() else logo_path

    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    win = ElysiumApp()
    win.show()
    sys.exit(app.exec_())
