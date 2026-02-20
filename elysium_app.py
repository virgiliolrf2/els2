import sys
import os
import subprocess
import requests
import time
import psutil
import json
from pathlib import Path
from PyQt5.QtWidgets import (QApplication, QMainWindow, QPushButton, QLabel, 
                             QVBoxLayout, QWidget, QTextEdit, QHBoxLayout, QFrame, 
                             QGraphicsDropShadowEffect, QStackedWidget, QListWidget, 
                             QListWidgetItem, QProgressBar, QLineEdit, QComboBox, 
                             QSpacerItem, QSizePolicy, QCheckBox, QSizeGrip,
                             QSystemTrayIcon, QMenu, QAction, QStyle)
from PyQt5.QtCore import QThread, pyqtSignal, Qt, QSize, QPoint, QRect, QTime, QTimer
from PyQt5.QtGui import QColor, QFont, QIcon, QCursor, QMouseEvent
import hashlib

# Dummy security para evitar erros se o arquivo não existir
try:
    import elysium_security
except ImportError:
    class elysium_security:
        @staticmethod
        def generate_secure_wallet_id(method, addr, pub_pem):
            return hashlib.sha256((method + addr).encode()).hexdigest()[:16]

# --- CONFIG ---
FORCE_MASTER_IP = "127.0.0.1"
CONFIG_FILE = Path.cwd() / "elysium_config.json"

def load_config():
    if CONFIG_FILE.exists():
        try: return json.load(open(CONFIG_FILE))
        except Exception as e:
            print(f"[CONFIG] Warning: Could not load config: {e}")
            pass
    return {}

SENSITIVE_CONFIG_KEYS = {"password_hash", "password", "private_key", "admin_key", "secret"}

def save_config(key, value):
    if key in SENSITIVE_CONFIG_KEYS:
        print(f"[CONFIG] Refusing to save sensitive key '{key}' to config file.")
        return
    cfg = load_config()
    # Also strip any sensitive keys that may have been saved previously
    for sk in SENSITIVE_CONFIG_KEYS:
        cfg.pop(sk, None)
    cfg[key] = value
    json.dump(cfg, open(CONFIG_FILE, 'w'))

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

class NodeThread(QThread):
    log_sig = pyqtSignal(str)
    worker_id_sig = pyqtSignal(str)
    wallet_id_sig = pyqtSignal(str)
    
    def __init__(self):
        super().__init__()
        self.process = None
        self.running = True

    def run(self):
        self.log_sig.emit("🔄 STARTING PRODUCTION ALPHA NODE...")
        master_url = f"http://{FORCE_MASTER_IP}:5000" if FORCE_MASTER_IP != "AUTO" else "http://127.0.0.1:5000"
        
        if os.name == 'nt': python_exec = sys.executable 
        else: python_exec = "python3"

        cmd = [python_exec, "elysium_node.py", "--master_url", master_url]
        
        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace', bufsize=1,
                cwd=os.getcwd()
            )
            
            for line in self.process.stdout:
                if not self.running: break
                l = line.strip()
                
                # Filter: Only show essential messages
                essential_keywords = [
                    '[INIT]', '[NODE]', '[WORKER]', '[TASK]', '[STEAL]', '[CHECKPOINT]',
                    '[SECURITY]', '[SAVE]', '✅', '❌', '🏁', '🔄', '💀', 'CRITICAL',
                    'Error', 'error', 'SUCCESS', 'COMPLETE', 'Started', 'Stopped'
                ]
                skip_keywords = [
                    'Downloading', 'downloading', 'Installing', 'loading', 'tokenizer',
                    '100%', 'Fetching', 'DEBUG', 'chunks', 'bytes', 'ETA:', 'shard',
                    'Generating', 'Map:', 'vocab.json', 'config.json', 'model.safetensors'
                ]
                
                # Skip noisy messages
                if any(skip in l for skip in skip_keywords):
                    continue
                    
                # Only emit essential messages or short ones
                if len(l) < 100 or any(kw in l for kw in essential_keywords):
                    self.log_sig.emit(l)
                
                if "[INIT] 📝 Registering" in l and "(Wallet:" in l:
                    try:
                        p1 = l.split("Registering ")[1]
                        wid = p1.split(" ")[0]
                        p2 = l.split("(Wallet: ")[1]
                        wallet = p2.split(")")[0]
                        self.worker_id_sig.emit(wid)
                        self.wallet_id_sig.emit(wallet)
                    except Exception as e:
                        print(f"[NODE] Parse error: {e}")

        except Exception as e:
            self.log_sig.emit(f"❌ CRITICAL FAILURE: {e}")

    def stop(self):
        self.running = False
        if self.process: self.process.terminate()

class PollThread(QThread):
    balance_sig = pyqtSignal(float)
    
    def __init__(self):
        super().__init__()
        self.wallet_id = None

    def set_wallet_id(self, wid):
        self.wallet_id = wid
    
    def run(self):
        while True:
            try:
                wid = self.wallet_id or load_config().get("wallet_id")
                if wid:
                    r = requests.get(f"http://127.0.0.1:5000/api/wallet/balance/{wid}", timeout=2)
                    if r.status_code == 200:
                        self.balance_sig.emit(r.json().get('balance', 0.0))
            except Exception as e:
                pass  # Polling failure is expected when server is down
            time.sleep(5)

class HardwareThread(QThread):
    hw_sig = pyqtSignal(dict)
    
    def run(self):
        try:
            import pynvml
            pynvml.nvmlInit()
            has_gpu = True
        except Exception:
            has_gpu = False

        while True:
            try:
                cpu = psutil.cpu_percent()
                ram = psutil.virtual_memory().percent
                gpu_load = 0
                vram_usage = 0
                temp = 0
                fan = 0
                power = 0
                
                if has_gpu:
                    try:
                        h = pynvml.nvmlDeviceGetHandleByIndex(0)
                        util = pynvml.nvmlDeviceGetUtilizationRates(h)
                        gpu_load = util.gpu
                        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
                        vram_usage = (mem.used / mem.total) * 100
                        temp = pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU)
                        try: fan = pynvml.nvmlDeviceGetFanSpeed(h)
                        except Exception: fan = 0
                        try: power = pynvml.nvmlDeviceGetPowerUsage(h) / 1000.0
                        except Exception: power = 0
                    except Exception: pass
                
                # Estimate Score
                score = 1.0 # Base CPU
                if has_gpu:
                    # Very rough approximation because we don't know the exact GPU model string here easily without storing it
                    # But for gamification visual, let's just use power/util as a proxy or stick to a base if gpu present.
                    # Or we can re-query name.
                    try:
                        name = pynvml.nvmlDeviceGetName(h)
                        if isinstance(name, bytes): name = name.decode()
                        if "A100" in name: score = 100.0
                        elif "H100" in name: score = 300.0
                        elif "3090" in name: score = 30.0
                        elif "4090" in name: score = 60.0
                        else: score = 10.0
                    except Exception: score = 10.0

                self.hw_sig.emit({
                    "cpu": cpu, "ram": ram, "gpu": gpu_load, "vram": vram_usage,
                    "temp": temp, "fan": fan, "power": power, "has_gpu": has_gpu,
                    "score": score
                })
            except Exception: pass
            time.sleep(2)


# --- UI COMPONENTS ---

class ModernCard(QFrame):
    def __init__(self, parent=None, color="#FFFFFF"):
        super().__init__(parent)
        self.setStyleSheet(f"background-color: {color}; border: none; border-radius: 16px;")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(30); shadow.setYOffset(5); shadow.setColor(QColor(0,0,0,20))
        self.setGraphicsEffect(shadow)

class TitleBar(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.setFixedHeight(45)
        self.setStyleSheet("background-color: #FFFFFF; border-bottom: 1px solid #F3F4F6;")
        
        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 0, 15, 0)
        
        self.logo = QLabel("ELYSIUM")
        self.logo.setStyleSheet("color: #10B981; font-weight: 900; font-size: 14px; letter-spacing: 1px;")
        layout.addWidget(self.logo)
        
        layout.addStretch()
        
        btn_style = """
            QPushButton { background: transparent; border: none; font-family: 'Segoe UI', 'Arial'; font-size: 14px; font-weight: bold; color: #9CA3AF; width: 30px; height: 30px; border-radius: 4px; }
            QPushButton:hover { background: #F3F4F6; color: #374151; }
        """
        
        self.btn_min = QPushButton("—")
        self.btn_min.setStyleSheet(btn_style)
        self.btn_min.clicked.connect(self.parent.showMinimized)

        self.btn_max = QPushButton("◻")
        self.btn_max.setStyleSheet(btn_style)
        self.btn_max.clicked.connect(self.toggle_max)
        
        self.btn_close = QPushButton("✕")
        self.btn_close.setStyleSheet(btn_style.replace("#F3F4F6", "#FEE2E2").replace("#1F2937", "#EF4444"))
        self.btn_close.clicked.connect(self.parent.close)
        
        layout.addWidget(self.btn_min)
        layout.addWidget(self.btn_max)
        layout.addWidget(self.btn_close)

    def toggle_max(self):
        if self.parent.isMaximized():
            self.parent.showNormal()
            self.btn_max.setText("◻")
        else:
            self.parent.showMaximized()
            self.btn_max.setText("❐")

class AuthInput(QLineEdit):
    def __init__(self, placeholder, echo=QLineEdit.Normal):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setEchoMode(echo)
        self.setFixedHeight(50)
        self.setStyleSheet("""
            QLineEdit {
                background-color: #F3F4F6;
                border: none;
                border-radius: 8px;
                color: #1F2937;
                padding: 0 15px;
                font-size: 14px;
            }
            QLineEdit:focus {
                background-color: #FFFFFF;
                border: 2px solid #10B981;
            }
        """)

class AuthButton(QPushButton):
    def __init__(self, text, primary=True):
        super().__init__(text)
        self.setFixedHeight(50)
        self.setCursor(Qt.PointingHandCursor)
        if primary:
            self.setStyleSheet("""
                QPushButton {
                    background-color: #10B981;
                    color: #FFFFFF;
                    border: none;
                    border-radius: 8px;
                    font-weight: bold;
                    font-size: 14px;
                }
                QPushButton:hover { background-color: #059669; }
            """)
        else:
            self.setStyleSheet("""
                QPushButton {
                    background-color: transparent;
                    color: #6B7280;
                    border: none;
                    font-size: 13px;
                }
                QPushButton:hover { color: #111827; }
            """)

class SidebarButton(QPushButton):
    def __init__(self, text, icon_char, active=False):
        super().__init__()
        self.setCheckable(True)
        self.setText(f"  {icon_char}   {text}")
        self.setFixedHeight(44)
        self.setCursor(Qt.PointingHandCursor)
        self.update_style(active)

    def update_style(self, active):
        if active:
            self.setStyleSheet("""
                QPushButton {
                    background-color: #ECFDF5;
                    color: #10B981;
                    border: none;
                    border-radius: 8px;
                    text-align: left;
                    padding-left: 20px;
                    font-weight: bold;
                    font-size: 13px;
                }
            """)
        else:
            self.setStyleSheet("""
                QPushButton {
                    background-color: transparent;
                    color: #6B7280;
                    border: none;
                    border-radius: 8px;
                    text-align: left;
                    padding-left: 20px;
                    font-size: 13px;
                }
                QPushButton:hover { background-color: #F9FAFB; color: #374151; }
            """)

# --- AUTH WIDGETS (LOGIN/REGISTER) ---

class LoginWidget(QWidget):
    switch_signal = pyqtSignal()
    success_signal = pyqtSignal()

    def __init__(self):
        super().__init__()
        l = QVBoxLayout(self)
        l.setAlignment(Qt.AlignCenter)
        
        card = ModernCard()
        card.setFixedSize(400, 520)
        cl = QVBoxLayout(card)
        cl.setSpacing(16)
        cl.setContentsMargins(40,40,40,40)
        
        logo = QLabel("Welcome Back")
        logo.setStyleSheet("color: #111827; font-size: 24px; font-weight: 800; margin-bottom: 5px;")
        logo.setAlignment(Qt.AlignCenter)
        cl.addWidget(logo)
        
        sub = QLabel("Sign in to your compute node")
        sub.setStyleSheet("color: #6B7280; font-size: 14px;")
        sub.setAlignment(Qt.AlignCenter)
        cl.addWidget(sub)
        
        cl.addSpacing(10)
        
        self.email = AuthInput("Email Address")
        self.password = AuthInput("Password", QLineEdit.Password)
        
        saved_email = load_config().get("user_email", "")
        if saved_email: self.email.setText(saved_email)
        
        cl.addWidget(self.email)
        cl.addWidget(self.password)
        
        self.chk_remember = QCheckBox("Remember Me")
        self.chk_remember.setStyleSheet("color: #6B7280; font-size: 13px;")
        if saved_email: self.chk_remember.setChecked(True)
        cl.addWidget(self.chk_remember)
        
        self.btn = AuthButton("Sign In")
        self.btn.clicked.connect(self.do_login)
        cl.addWidget(self.btn)
        
        self.switch = AuthButton("Create an account", False)
        self.switch.clicked.connect(self.switch_signal.emit)
        cl.addWidget(self.switch)
        
        cl.addStretch()
        l.addWidget(card)

    def do_login(self):
        email = self.email.text()
        password = self.password.text()
        if not email or not password: return
        
        if self.chk_remember.isChecked(): save_config("user_email", email)
        else: save_config("user_email", "")
        
        try:
            url = f"http://{FORCE_MASTER_IP}:5000/api/auth/login"
            r = requests.post(url, data={"email": email, "password": password})
            if r.status_code == 200:
                d = r.json()
                if 'wallet_id' in d: save_config("wallet_id", d['wallet_id'])
                self.success_signal.emit()
            else: self.btn.setText("Login Failed")
        except Exception as e:
            print(f"[LOGIN] Connection error: {e}")
            self.btn.setText("Connection Error")

class RegisterWidget(QWidget):
    switch_signal = pyqtSignal()
    success_signal = pyqtSignal()

    def __init__(self):
        super().__init__()
        l = QVBoxLayout(self)
        l.setAlignment(Qt.AlignCenter)
        
        card = ModernCard()
        card.setFixedSize(420, 600)
        cl = QVBoxLayout(card)
        cl.setSpacing(14)
        cl.setContentsMargins(40,40,40,40)
        
        logo = QLabel("Join Elysium")
        logo.setStyleSheet("color: #111827; font-size: 24px; font-weight: 800;")
        logo.setAlignment(Qt.AlignCenter)
        cl.addWidget(logo)
        
        self.email = AuthInput("Email Address")
        self.password = AuthInput("Password", QLineEdit.Password)
        
        self.pay_method = QComboBox()
        self.pay_method.addItems(["PIX", "USDT (TRC20)", "USDT (ERC20)", "USDT (Polygon)", "BTC", "PayPal", "Bank Transfer (SWIFT)"])
        self.pay_method.setFixedHeight(50)
        self.pay_method.setStyleSheet("QComboBox { background: #F3F4F6; color: #1F2937; border: none; border-radius: 8px; padding: 0 15px; font-size: 14px; } QComboBox::drop-down { border: none; }")
        
        self.pay_addr = AuthInput("Payment Address / Key")
        
        cl.addWidget(self.email)
        cl.addWidget(self.password)
        cl.addWidget(QLabel("Payout Method:"))
        cl.addWidget(self.pay_method)
        cl.addWidget(self.pay_addr)
        
        self.btn = AuthButton("Encrypt & Register")
        self.btn.clicked.connect(self.do_register)
        cl.addWidget(self.btn)
        
        self.switch = AuthButton("Back to Login", False)
        self.switch.clicked.connect(self.switch_signal.emit)
        cl.addWidget(self.switch)
        
        cl.addStretch()
        l.addWidget(card)

    def do_register(self):
        email = self.email.text()
        password = self.password.text()
        method = self.pay_method.currentText()
        addr = self.pay_addr.text()
        if not email or not password or not addr: return
        
        self.btn.setText("Encrypting...")
        self.btn.setEnabled(False)
        QApplication.processEvents()
        
        try:
            if not fetch_master_key(): raise Exception("Master Key Fetch Failed")
            with open("master_public_key.pem", "rb") as f: pub_pem = f.read()
            secure_id = elysium_security.generate_secure_wallet_id(method, addr, pub_pem)
            
            url = f"http://{FORCE_MASTER_IP}:5000/api/auth/signup"
            r = requests.post(url, data={"email": email, "password": password, "wallet_id": secure_id})
            
            if r.status_code == 200:
                save_config("wallet_id", secure_id)
                save_config("user_email", email) 
                self.success_signal.emit()
            else:
                self.btn.setText("Failed")
                self.btn.setEnabled(True)
        except Exception as e:
            self.btn.setText("Error")
            print(f"Reg Error: {e}")
            self.btn.setEnabled(True)

# --- DASHBOARD TABS (FIXED ALIGNMENT) ---

class DashboardTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setSpacing(25)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setAlignment(Qt.AlignTop)
        
        # Status Card - Left aligned
        s_card = ModernCard()
        s_layout = QVBoxLayout(s_card)
        s_layout.setContentsMargins(30, 25, 30, 25)
        
        lbl = QLabel("NODE STATUS")
        lbl.setStyleSheet("color: #6B7280; font-size: 11px; font-weight: 600; letter-spacing: 1.5px;")
        s_layout.addWidget(lbl)
        self.lbl_status = QLabel("STANDBY")
        self.lbl_status.setStyleSheet("color: #9CA3AF; font-size: 28px; font-weight: 800;")
        s_layout.addWidget(self.lbl_status)
        
        # Left align with margin
        layout.addWidget(s_card)

        layout.addSpacing(20)

        # Center button
        self.btn_start = QPushButton("INITIALIZE NODE")
        self.btn_start.setFixedSize(220, 220)
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.setStyleSheet("""
            QPushButton {
                background-color: #FFFFFF;
                color: #10B981;
                border: 4px solid #10B981;
                border-radius: 110px;
                font-size: 16px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #ECFDF5; }
        """)
        shadow = QGraphicsDropShadowEffect(self.btn_start)
        shadow.setBlurRadius(40); shadow.setYOffset(10); shadow.setColor(QColor(16, 185, 129, 50))
        self.btn_start.setGraphicsEffect(shadow)
        
        btn_container = QHBoxLayout()
        btn_container.addStretch()
        btn_container.addWidget(self.btn_start)
        btn_container.addStretch()
        layout.addLayout(btn_container)


class HardwareTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setAlignment(Qt.AlignTop)
        
        container = QWidget()
        container.setMaximumWidth(800)
        c_layout = QVBoxLayout(container)

        self.lbl_mode = QLabel("DETECTING HARDWARE...")
        self.lbl_mode.setStyleSheet("font-size: 16px; color: #374151; margin-bottom: 20px; font-weight: 600;")
        c_layout.addWidget(self.lbl_mode)
        
        def make_bar(title, unit):
            w = ModernCard()
            w.setFixedHeight(80)
            l = QVBoxLayout(w)
            l.setContentsMargins(20,15,20,15)
            h = QHBoxLayout()
            h.addWidget(QLabel(title)); h.addStretch(); 
            val = QLabel("0"); val.setStyleSheet("font-weight: bold; color: #1F2937;"); h.addWidget(val); h.addWidget(QLabel(unit))
            l.addLayout(h)
            bar = QProgressBar(); bar.setFixedHeight(8); bar.setTextVisible(False)
            bar.setStyleSheet("QProgressBar{background:#F3F4F6;border-radius:4px} QProgressBar::chunk{background:#10B981;border-radius:4px}")
            l.addWidget(bar)
            return w, val, bar

        self.gpu_card, self.gpu_val, self.gpu_bar = make_bar("GPU Utilization", "%")
        self.vram_card, self.vram_val, self.vram_bar = make_bar("VRAM Usage", "%")
        self.temp_card, self.temp_val, self.temp_bar = make_bar("Temperature", "°C")
        self.power_card, self.power_val, self.power_bar = make_bar("Power Usage", "W")
        
        c_layout.addWidget(self.gpu_card)
        c_layout.addWidget(self.vram_card)
        c_layout.addWidget(self.temp_card)
        c_layout.addWidget(self.power_card)
        # Fan speed removed - always shows 0% on most GPUs
        
        h_center = QHBoxLayout()
        h_center.addStretch()
        h_center.addWidget(container)
        h_center.addStretch()
        layout.addLayout(h_center)

class WalletTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setAlignment(Qt.AlignTop) # FIX: Alinha ao topo
        
        container = QWidget()
        container.setMaximumWidth(800)
        c_layout = QVBoxLayout(container)
        
        b_card = ModernCard()
        b_layout = QVBoxLayout(b_card)
        b_layout.setContentsMargins(30,30,30,30)
        lbl_earnings = QLabel("EARNINGS")
        lbl_earnings.setStyleSheet("color: #6B7280; font-size: 11px; font-weight: 600; letter-spacing: 1.5px;")
        b_layout.addWidget(lbl_earnings)
        self.lbl_bal = QLabel("$ 0.0000")
        self.lbl_bal.setStyleSheet("color: #111827; font-size: 56px; font-weight: 800;")
        b_layout.addWidget(self.lbl_bal)
        lbl_payout_info = QLabel("Paid every Monday")
        lbl_payout_info.setStyleSheet("color: #9CA3AF; font-size: 12px;")
        b_layout.addWidget(lbl_payout_info)
        c_layout.addWidget(b_card)
        
        c_layout.addWidget(QLabel("PAYOUT WALLET ID (SECURE)"))
        
        self.lbl_wallet_id = QLabel(load_config().get("wallet_id", "Not Linked"))
        self.lbl_wallet_id.setFixedHeight(50)
        self.lbl_wallet_id.setStyleSheet("QLabel { background-color: #F3F4F6; color: #6B7280; border-radius: 8px; padding: 0 15px; font-family: 'Consolas', monospace; font-size: 13px; }")
        c_layout.addWidget(self.lbl_wallet_id)
        
        self.lbl_prog = QLabel("Progress: $0.00 / $1.00")
        self.lbl_prog.setStyleSheet("color: #6B7280; font-weight: 600; margin-top: 10px;")
        c_layout.addWidget(self.lbl_prog)
        
        self.prog_bar = QProgressBar()
        self.prog_bar.setFixedHeight(12)
        self.prog_bar.setTextVisible(False)
        self.prog_bar.setStyleSheet("QProgressBar{background:#E5E7EB;border-radius:6px} QProgressBar::chunk{background:#10B981;border-radius:6px}")
        c_layout.addWidget(self.prog_bar)
        
        self.btn_withdraw = QPushButton("Min. $1.00 to Withdraw")
        self.btn_withdraw.setFixedHeight(55)
        self.btn_withdraw.setEnabled(False)
        self.btn_withdraw.setStyleSheet("QPushButton { background: #E5E7EB; color: #9CA3AF; border: none; border-radius: 12px; font-weight: bold; font-size: 14px; margin-top: 20px; }")
        self.btn_withdraw.clicked.connect(self.request_payout)
        c_layout.addWidget(self.btn_withdraw)
        
        h_center = QHBoxLayout()
        h_center.addStretch()
        h_center.addWidget(container)
        h_center.addStretch()
        layout.addLayout(h_center)

    def update_balance(self, amount):
        self.lbl_bal.setText(f"$ {amount:.4f}")
        min_payout = 1.0
        p = min(100, max(0, int((amount / min_payout) * 100)))
        self.prog_bar.setValue(p)
        self.lbl_prog.setText(f"Progress: ${amount:.2f} / ${min_payout:.2f}")

        if amount >= min_payout:
            self.btn_withdraw.setEnabled(True)
            self.btn_withdraw.setText("REQUEST PAYOUT")
            self.btn_withdraw.setStyleSheet("QPushButton { background: #10B981; color: #FFFFFF; border: none; border-radius: 12px; font-weight: bold; font-size: 14px; margin-top: 20px; } QPushButton:hover { background: #059669; }")
        else:
            self.btn_withdraw.setEnabled(False)
            pct = max(0, int((amount / min_payout) * 100))
            self.btn_withdraw.setText(f"Min. ${min_payout:.2f} ({pct}%)")
            self.btn_withdraw.setStyleSheet("QPushButton { background: #E5E7EB; color: #9CA3AF; border: none; border-radius: 12px; font-weight: bold; font-size: 14px; margin-top: 20px; }")

    def request_payout(self):
        wid = load_config().get("wallet_id") 
        if not wid: return
        try:
            r = requests.post("http://127.0.0.1:5000/api/wallet/withdraw", data={"address": "LINKED_ID", "wallet_id": wid})
            if r.status_code == 200:
                self.btn_withdraw.setText("REQUEST SENT")
                self.btn_withdraw.setEnabled(False)
        except Exception as e:
            print(f"[WALLET] Payout request failed: {e}")

class TerminalTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.term = QTextEdit()
        self.term.setReadOnly(True)
        self.term.setStyleSheet("QTextEdit { background-color: #111827; color: #34D399; font-family: 'Consolas', monospace; border: none; border-radius: 12px; padding: 20px; font-size: 13px; }")
        shadow = QGraphicsDropShadowEffect(self.term)
        shadow.setBlurRadius(20); shadow.setYOffset(5); shadow.setColor(QColor(0,0,0,40))
        self.term.setGraphicsEffect(shadow)
        layout.addWidget(self.term)

# --- NAVIGATION & MAIN ---

class ProfileFrame(QFrame):
    clicked = pyqtSignal()
    def __init__(self, email):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QFrame { background: #F9FAFB; border-radius: 8px; } QFrame:hover { background: #F3F4F6; }")
        pl = QHBoxLayout(self)
        pl.setContentsMargins(15, 10, 15, 10)
        
        icon = QLabel("👤")
        icon.setStyleSheet("font-size: 18px; border: none; background: transparent;")
        pl.addWidget(icon)
        
        vl = QVBoxLayout()
        vl.setSpacing(2)
        self.lbl_email = QLabel(email)
        self.lbl_email.setStyleSheet("font-weight: bold; color: #1F2937; border: none; background: transparent;")
        vl.addWidget(self.lbl_email)
        
        self.lbl_status = QLabel("●●●●●●●●")
        self.lbl_status.setStyleSheet("color: #10B981; font-size: 10px; border: none; background: transparent;")
        vl.addWidget(self.lbl_status)
        
        pl.addLayout(vl)
        pl.addStretch()

    def mousePressEvent(self, event):
        self.clicked.emit()

class ElysiumApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ELYSIUM CLIENT")
        self.resize(1100, 750)
        
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        
        self.gripSize = 5
        
        self.main_container = QFrame()
        self.main_container.setObjectName("MainFrame")
        self.main_container.setStyleSheet("#MainFrame { background-color: #F9FAFB; border-radius: 0px; border: 1px solid #F3F4F6; }")
        
        outer_layout = QVBoxLayout()
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(self.main_container)
        
        wrapper = QWidget()
        wrapper.setLayout(outer_layout)
        self.setCentralWidget(wrapper)
        
        self.layout = QVBoxLayout(self.main_container)
        self.layout.setContentsMargins(0,0,0,0)
        self.layout.setSpacing(0)
        
        self.title_bar = TitleBar(self)
        self.layout.addWidget(self.title_bar)
        
        self.root_stack = QStackedWidget()
        self.layout.addWidget(self.root_stack)
        
        self.login_ui = LoginWidget()
        self.login_ui.switch_signal.connect(lambda: self.root_stack.setCurrentIndex(1))
        self.login_ui.success_signal.connect(self.init_dashboard)
        self.root_stack.addWidget(self.login_ui)
        
        self.register_ui = RegisterWidget()
        self.register_ui.switch_signal.connect(lambda: self.root_stack.setCurrentIndex(0))
        self.register_ui.success_signal.connect(self.init_dashboard)
        self.root_stack.addWidget(self.register_ui)
        
        self.dash_container = QWidget() 
        self.root_stack.addWidget(self.dash_container)
        
        if load_config().get("wallet_id"): self.init_dashboard()
        else: self.root_stack.setCurrentIndex(0)

        self.sizegrip = QSizeGrip(self.main_container)
        self.sizegrip.setVisible(True)
        
        # --- SYSTEM TRAY SETUP ---
        # --- SYSTEM TRAY SETUP ---
        self.tray_icon = QSystemTrayIcon(self)
        
        # Load Custom Logo (Optimized)
        logo_path = Path.cwd() / "images" / "els_logo-removebg-preview.png"
        cropped_path = Path.cwd() / "images" / "els_logo_cropped.png"
        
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
        
        restore_action = QAction("Abrir/Restaurar", self)
        restore_action.triggered.connect(self.show)
        tray_menu.addAction(restore_action)
        
        quit_action = QAction("Sair Completamente", self)
        quit_action.triggered.connect(self.quit_application)
        tray_menu.addAction(quit_action)
        
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self.on_tray_icon_activated)
        self.tray_icon.show()
        
        # Gamification Variables
        self.compute_score = 1.0 # Default

    def closeEvent(self, event):
        # Intercept close event to hide window instead of exiting
        if self.tray_icon.isVisible():
            self.hide()
            event.ignore()
        else:
            event.accept()

    def quit_application(self):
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

    def init_dashboard(self):
        if self.dash_container.layout(): QWidget().setLayout(self.dash_container.layout())
            
        dash_layout = QHBoxLayout(self.dash_container)
        dash_layout.setContentsMargins(0,0,0,0)
        dash_layout.setSpacing(0)
        
        sidebar = QWidget(); sidebar.setFixedWidth(250); sidebar.setStyleSheet("background:#FFFFFF; border-right:1px solid #F3F4F6;")
        sl = QVBoxLayout(sidebar); sl.setContentsMargins(20,40,20,20); sl.setSpacing(10)
        
        self.btn_dash = SidebarButton("Dashboard", "⚡", True)
        self.btn_hw = SidebarButton("Hardware", "🔋")
        self.btn_wall = SidebarButton("Wallet", "💰")
        self.btn_term = SidebarButton("Terminal", "💻")
        
        for b in [self.btn_dash, self.btn_hw, self.btn_wall, self.btn_term]:
            sl.addWidget(b); b.clicked.connect(self.nav)
        sl.addStretch()
        
        email = load_config().get("user_email", "Worker Node")
        self.prof = ProfileFrame(email)
        self.prof.clicked.connect(self.logout)
        sl.addWidget(self.prof)
        
        dash_layout.addWidget(sidebar)
        
        self.content_stack = QStackedWidget(); self.content_stack.setContentsMargins(40,40,40,40)
        self.tab_dash = DashboardTab()
        self.tab_hw = HardwareTab()
        self.tab_wall = WalletTab()
        self.tab_term = TerminalTab()
        
        for t in [self.tab_dash, self.tab_hw, self.tab_wall, self.tab_term]: self.content_stack.addWidget(t)
        dash_layout.addWidget(self.content_stack)
        
        self.root_stack.setCurrentIndex(2)
        self.start_threads()

    def logout(self):
        save_config("wallet_id", "") 
        self.root_stack.setCurrentIndex(0)

    def start_threads(self):
        self.node_active = False
        self.node_thread = None
        self.tab_dash.btn_start.clicked.connect(self.toggle_node)
        
        self.poll = PollThread()
        self.poll.balance_sig.connect(self.tab_wall.update_balance)
        self.poll.start()
        
        self.hw = HardwareThread()
        self.hw.hw_sig.connect(self.on_hw)
        self.hw.start()


    def nav(self):
        s = self.sender()
        for b in [self.btn_dash, self.btn_hw, self.btn_wall, self.btn_term]: b.update_style(False)
        s.update_style(True)
        if s == self.btn_dash: self.content_stack.setCurrentIndex(0)
        elif s == self.btn_hw: self.content_stack.setCurrentIndex(1)
        elif s == self.btn_wall: self.content_stack.setCurrentIndex(2)
        elif s == self.btn_term: self.content_stack.setCurrentIndex(3)

    def toggle_node(self):
        if not self.node_active:
            self.node_thread = NodeThread()
            self.node_thread.log_sig.connect(self.tab_term.term.append)
            self.node_thread.wallet_id_sig.connect(self.poll.set_wallet_id)
            self.node_thread.start()
            self.node_active = True
            
            self.tab_dash.lbl_status.setText("ONLINE")
            self.tab_dash.lbl_status.setStyleSheet("color:#10B981; font-size:32px; font-weight:800")
            self.tab_dash.btn_start.setText("STOP NODE")
            self.tab_dash.btn_start.setStyleSheet("QPushButton { background-color: #FFFFFF; color: #EF4444; border: 4px solid #EF4444; border-radius: 140px; font-size: 18px; font-weight: bold; } QPushButton:hover { background-color: #FEF2F2; }")
            
        else:
            if self.node_thread: self.node_thread.stop()
            self.node_active = False
            self.tab_dash.lbl_status.setText("STANDBY")
            self.tab_dash.lbl_status.setStyleSheet("color:#9CA3AF; font-size:32px; font-weight:800")
            self.tab_dash.btn_start.setText("INITIALIZE NODE")
            self.tab_dash.btn_start.setStyleSheet("QPushButton { background-color: #FFFFFF; color: #10B981; border: 4px solid #10B981; border-radius: 140px; font-size: 18px; font-weight: bold; } QPushButton:hover { background-color: #ECFDF5; }")

    def on_hw(self, d):
        self.compute_score = d.get('score', 1.0)
        
        if d['has_gpu']:
            self.tab_hw.lbl_mode.setText("🟢 GPU MODE ACTIVE (High Efficiency)")
            self.tab_hw.lbl_mode.setStyleSheet("color:#10B981; font-weight:bold")
            self.tab_hw.gpu_bar.setValue(int(d['gpu']))
            self.tab_hw.gpu_val.setText(f"{d['gpu']}%")
            self.tab_hw.vram_bar.setValue(int(d['vram']))
            self.tab_hw.vram_val.setText(f"{d['vram']:.1f}%")
            self.tab_hw.temp_bar.setValue(min(100, int(d['temp'])))
            self.tab_hw.temp_val.setText(f"{d['temp']}")
            self.tab_hw.power_bar.setValue(min(100, int(d['power']/300*100))) 
            self.tab_hw.power_val.setText(f"{d['power']}")
        else:
            self.tab_hw.lbl_mode.setText("⚠️ CPU MODE (Low Efficiency)")
            self.tab_hw.lbl_mode.setStyleSheet("color:#F59E0B; font-weight:bold")
            self.tab_hw.gpu_bar.setValue(int(d['cpu']))
            self.tab_hw.gpu_val.setText(f"CPU: {d['cpu']}%")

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
    from pathlib import Path
    logo_path = Path.cwd() / "images" / "els_logo-removebg-preview.png"
    cropped_path = Path.cwd() / "images" / "els_logo_cropped.png"
    icon_path = cropped_path if cropped_path.exists() else logo_path
    
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
        
    win = ElysiumApp()
    win.show()
    sys.exit(app.exec_())