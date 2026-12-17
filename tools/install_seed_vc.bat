@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ==============================================================
echo   MUSE AGENT STUDIO — Cai Dat Seed-VC Voice Unifier (Tuy Chon)
echo ==============================================================
echo.

REM 1. Clone Plachtaa/seed-vc into tools\seed-vc if missing
if not exist "seed-vc\hf_utils.py" (
    where git >nul 2>&1
    if errorlevel 1 (
        echo [LOI] Chua cai Git! Cai nhanh: winget install Git.Git
        pause
        exit /b 1
    )
    echo [1/4] Dang clone repository Plachtaa/seed-vc...
    git clone https://github.com/Plachtaa/seed-vc.git seed-vc
    if errorlevel 1 (
        echo [LOI] Clone Seed-VC that bai!
        pause
        exit /b 1
    )
) else (
    echo [1/4] Da co san thu muc tools\seed-vc.
)

REM 2. Copy custom Muse unify_scenes.py wrapper into tools\seed-vc
echo [2/4] Dang cap nhat script dong nhat giong unify_scenes.py...
copy /Y "seed_vc_unify_scenes.py" "seed-vc\unify_scenes.py" >nul
if errorlevel 1 (
    echo [LOI] Khong copy duoc seed_vc_unify_scenes.py!
    pause
    exit /b 1
)

REM 3. Create isolated .venv inside tools\seed-vc
set "USE_UV="
set "PY_CMD="
where uv >nul 2>&1 && set "USE_UV=1"
where python >nul 2>&1 && set "PY_CMD=python"
if not defined PY_CMD where py >nul 2>&1 && set "PY_CMD=py -3"

if not exist "seed-vc\.venv\Scripts\python.exe" (
    echo [3/4] Dang tao moi truong ao tools\seed-vc\.venv...
    if defined USE_UV (
        uv venv "seed-vc\.venv" --python 3.12 || uv venv "seed-vc\.venv"
    ) else if defined PY_CMD (
        %PY_CMD% -m venv "seed-vc\.venv"
    ) else (
        echo [LOI] Khong tim thay Python 3.10+ hoac uv!
        pause
        exit /b 1
    )
) else (
    echo [3/4] Da co san tools\seed-vc\.venv.
)

REM 4. Install PyTorch CUDA 12.4 + minimal deps required by unify_scenes.py
echo [4/4] Dang cai PyTorch + thu vien Seed-VC (co the mat vai phut)...
if defined USE_UV (
    uv pip install --python "seed-vc\.venv\Scripts\python.exe" torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu124
    if errorlevel 1 (
        echo [CANH BAO] Cai ban CUDA that bai, thu chuyen sang ban mac dinh...
        uv pip install --python "seed-vc\.venv\Scripts\python.exe" torch==2.5.1 torchaudio==2.5.1
    )
    uv pip install --python "seed-vc\.venv\Scripts\python.exe" numpy==1.26.4 scipy librosa soundfile pyyaml "huggingface-hub>=0.28.1" transformers==4.46.3 munch==4.0.0 einops==0.8.0 descript-audio-codec==1.0.0 safetensors tqdm
) else (
    "seed-vc\.venv\Scripts\python.exe" -m pip install --upgrade pip
    "seed-vc\.venv\Scripts\python.exe" -m pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu124
    if errorlevel 1 (
        echo [CANH BAO] Cai ban CUDA that bai, thu chuyen sang ban mac dinh...
        "seed-vc\.venv\Scripts\python.exe" -m pip install torch==2.5.1 torchaudio==2.5.1
    )
    "seed-vc\.venv\Scripts\python.exe" -m pip install numpy==1.26.4 scipy librosa soundfile pyyaml "huggingface-hub>=0.28.1" transformers==4.46.3 munch==4.0.0 einops==0.8.0 descript-audio-codec==1.0.0 safetensors tqdm
)
if errorlevel 1 (
    echo [LOI] Cai dat thu vien Seed-VC that bai!
    pause
    exit /b 1
)

"seed-vc\.venv\Scripts\python.exe" -m py_compile "seed-vc\unify_scenes.py"
if errorlevel 1 (
    echo [LOI] Kiem tra cu phap unify_scenes.py that bai!
    pause
    exit /b 1
)

echo.
echo ==============================================================
echo   CAI DAT SEED-VC HOAN TAT!
echo   - Model AI (~3GB) se tu dong tai ve tools\seed-vc\checkpoints\hf_cache
echo     trong lan render dong nhat giong dau tien.
echo   - Muse Agent Studio se tu dong nhan dien tools\seed-vc\unify_scenes.py.
echo ==============================================================
pause
