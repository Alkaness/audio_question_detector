@echo off
echo Starting Audio Question Detector...
cd /d "%~dp0"

if not exist .venv (
    echo Creating virtual environment...
    python -m venv .venv
)
call .venv\Scripts\activate.bat

echo Checking the requirements (the first start downloads them, which can take a few minutes)...
pip install -q --disable-pip-version-check -r requirements.txt

python audio_detector_gui.py
pause
