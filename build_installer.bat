@echo off
REM ============================================
REM Elysium Node - Build Script for Windows
REM Creates one-click installer EXE
REM ============================================

echo.
echo ========================================
echo   ELYSIUM NODE - BUILD INSTALLER
echo ========================================
echo.

REM Check if pyinstaller is installed
python -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo [BUILD] Installing PyInstaller...
    pip install pyinstaller
)

REM Check for pystray and pillow (needed for system tray)
python -c "import pystray" 2>nul
if errorlevel 1 (
    echo [BUILD] Installing pystray for system tray...
    pip install pystray pillow
)

REM Create images folder if not exists
if not exist "images" mkdir images

REM Build the EXE
echo.
echo [BUILD] Building ElysiumNode.exe...
echo.

pyinstaller --noconfirm elysium_node.spec

if errorlevel 1 (
    echo.
    echo [BUILD] ERROR: Build failed!
    echo [BUILD] Trying simple build...
    echo.
    
    pyinstaller --noconfirm ^
        --onefile ^
        --windowed ^
        --name "ElysiumNode" ^
        --add-data "elysium_config.json;." ^
        --add-data "els;els" ^
        --hidden-import pystray ^
        --hidden-import PIL ^
        --hidden-import elysium_node ^
        --hidden-import elysium_crypto ^
        --hidden-import elysium_security ^
        --hidden-import elysium_geo ^
        elysium_launcher.py
)

echo.
if exist "dist\ElysiumNode.exe" (
    echo ========================================
    echo   BUILD SUCCESSFUL!
    echo ========================================
    echo.
    echo   Output: dist\ElysiumNode.exe
    echo.
    echo   To distribute:
    echo   1. Copy dist\ElysiumNode.exe to users
    echo   2. Users double-click to run
    echo   3. First run shows setup wizard
    echo.
) else (
    echo [BUILD] Build may have failed. Check output above.
)

pause
