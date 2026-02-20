# Elysium Master Server - Quick Start Guide

## 🚀 How to Start the Master Server on Windows

### Option 1: Use the Startup Script (Easiest)

```powershell
.\start_master.ps1
```

### Option 2: Manual Start

```powershell
$env:ELYSIUM_TEST="1"; python elysium_master.py
```

## ⚠️ Important Notes

### DO NOT Run Without ELYSIUM_TEST

**❌ WRONG:**
```powershell
py elysium_master.py
```
This will hang trying to use WSL!

**✅ CORRECT:**
```powershell
$env:ELYSIUM_TEST="1"; py elysium_master.py
```

### Why ELYSIUM_TEST is Required

The `ELYSIUM_TEST` environment variable tells the script to:
- Skip the WSL bootloader (which hangs on Windows)
- Run directly on Windows Python
- Use reduced mode without Hivemind P2P (which requires Linux)

### Expected Output

When starting correctly, you should see:

```
[BOOT] ⚠️ Hivemind not found (Windows?). Running in reduced mode without P2P DHT.
[CACHE] 🚀 Redis Online.
[MASTER] 🔑 Generating Payment Keys...
 * Running on http://192.168.0.9:5000
```

The "Hivemind not found" warning is **normal and expected** on Windows.

## 🔍 Verify Server is Running

Open your browser and go to:
- http://localhost:5000

You should see the Elysium Cloud Sign In page.

## 🛑 Stop the Server

Press `Ctrl+C` in the terminal where the server is running.

## 🐛 Troubleshooting

### Server Hangs at "Configurando Ambiente Virtual no WSL"

**Problem:** You forgot to set `ELYSIUM_TEST=1`

**Solution:** 
1. Press `Ctrl+C` to stop
2. Use the startup script or set the environment variable
3. Restart

### Multiple Instances Running

Kill all Python processes:
```powershell
Get-Process python* | Stop-Process -Force
```

Then restart using the correct method.
