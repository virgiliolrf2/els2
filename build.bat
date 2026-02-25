@echo off
REM ============================================
REM Elysium Node - Full Build Pipeline
REM Stage 1: Generate .ico from PNG (Pillow)
REM Stage 2: PyInstaller -> ElysiumNode.exe
REM Stage 3: Inno Setup  -> ElysiumSetup.exe
REM ============================================

echo.
echo ========================================
echo   ELYSIUM NODE - BUILD PIPELINE
echo ========================================
echo.

REM ── Stage 1: Generate .ico ──────────────────

echo [STAGE 1/3] Generating elysium_icon.ico...

python -c "from PIL import Image; img = Image.open('images/els_logo_cropped.png').convert('RGBA'); sizes = [(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)]; imgs = [img.resize(s, Image.Resampling.LANCZOS) for s in sizes]; imgs[0].save('images/elysium_icon.ico', format='ICO', sizes=sizes, append_images=imgs[1:]); print('[ICO] Created images/elysium_icon.ico')"

if errorlevel 1 (
    echo [STAGE 1] WARNING: Could not generate .ico - checking if Pillow is installed...
    pip install Pillow
    python -c "from PIL import Image; img = Image.open('images/els_logo_cropped.png').convert('RGBA'); sizes = [(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)]; imgs = [img.resize(s, Image.Resampling.LANCZOS) for s in sizes]; imgs[0].save('images/elysium_icon.ico', format='ICO', sizes=sizes, append_images=imgs[1:]); print('[ICO] Created images/elysium_icon.ico')"
    if errorlevel 1 (
        echo [STAGE 1] ERROR: Failed to generate .ico. Ensure Pillow is installed and images/els_logo_cropped.png exists.
        pause
        exit /b 1
    )
)

echo [STAGE 1] Done.
echo.

REM ── Generate wizard BMP images for Inno Setup ─

echo [STAGE 1b] Generating Inno Setup wizard images...

python -c "from PIL import Image; img = Image.open('images/els_logo_cropped.png').convert('RGBA'); bg = Image.new('RGBA', (164, 314), (255,255,255,255)); logo = img.resize((120,120), Image.Resampling.LANCZOS); bg.paste(logo, (22, 80), logo); bg.convert('RGB').save('images/wizard_image.bmp', 'BMP'); print('[BMP] wizard_image.bmp created')"

if errorlevel 1 (
    echo [STAGE 1b] WARNING: Could not generate wizard_image.bmp - using fallback
)

python -c "from PIL import Image; img = Image.open('images/els_logo_cropped.png').convert('RGBA'); bg = Image.new('RGBA', (55, 55), (255,255,255,255)); logo = img.resize((48,48), Image.Resampling.LANCZOS); bg.paste(logo, (3, 3), logo); bg.convert('RGB').save('images/wizard_small.bmp', 'BMP'); print('[BMP] wizard_small.bmp created')"

if errorlevel 1 (
    echo [STAGE 1b] WARNING: Could not generate wizard_small.bmp - using fallback
)

echo.

REM ── Stage 2: PyInstaller ────────────────────

echo [STAGE 2/3] Building ElysiumNode.exe with PyInstaller...

python -c "import PyInstaller" 2>nul
if errorlevel 1 (
    echo [BUILD] Installing PyInstaller...
    pip install pyinstaller
)

python -c "import pystray" 2>nul
if errorlevel 1 (
    echo [BUILD] Installing pystray and pillow...
    pip install pystray pillow
)

pyinstaller --noconfirm elysium_node.spec

if errorlevel 1 (
    echo.
    echo [STAGE 2] ERROR: PyInstaller build failed!
    pause
    exit /b 1
)

if not exist "dist\ElysiumNode.exe" (
    echo [STAGE 2] ERROR: dist\ElysiumNode.exe not found after build!
    pause
    exit /b 1
)

echo [STAGE 2] Done - dist\ElysiumNode.exe created.
echo.

REM ── Stage 3: Inno Setup ────────────────────

echo [STAGE 3/3] Building ElysiumSetup.exe with Inno Setup...

REM Try common Inno Setup install paths
set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" (
    set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
) else if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" (
    set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
) else (
    where iscc >nul 2>&1
    if not errorlevel 1 (
        set ISCC=iscc
    )
)

if "%ISCC%"=="" (
    echo.
    echo [STAGE 3] WARNING: Inno Setup 6 not found!
    echo [STAGE 3] Install from: https://jrsoftware.org/isdl.php
    echo [STAGE 3] Skipping installer creation. You still have dist\ElysiumNode.exe
    echo.
    goto :done
)

"%ISCC%" elysium_setup.iss

if errorlevel 1 (
    echo.
    echo [STAGE 3] ERROR: Inno Setup compilation failed!
    echo [STAGE 3] You still have dist\ElysiumNode.exe as standalone.
    pause
    exit /b 1
)

echo [STAGE 3] Done.
echo.

:done
echo ========================================
echo   BUILD COMPLETE
echo ========================================
echo.

if exist "dist\ElysiumSetup.exe" (
    echo   Installer: dist\ElysiumSetup.exe
    echo   Standalone: dist\ElysiumNode.exe
) else (
    echo   Standalone: dist\ElysiumNode.exe
    echo   (Installer not built - Inno Setup not found)
)

echo.
pause
