#!/bin/bash
cd "$(dirname "$0")"

VENV_DIR=".venv"

if [ ! -d "$VENV_DIR" ]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
fi

echo "Checking the requirements (the first start downloads them, which can take a few minutes)..."
"$VENV_DIR/bin/pip" install -q --disable-pip-version-check -r requirements.txt

"$VENV_DIR/bin/python" audio_detector_gui.py "$@"
