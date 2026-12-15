#!/bin/bash
exec > ~/Desktop/app_debug.log 2>&1
lsof -ti:8000 | xargs kill -9 2>/dev/null || true
# Run with ./start.sh The first run sets things up (needs internet, about a minute).
cd "$(dirname "$0")" || exit 1
VENV=".venv"
if ! "$VENV/bin/python" -c "import cv2, certifi, markdown_it" 2>/dev/null; then
  echo "First-time setup..."
  python3 -m venv "$VENV" &&
  "$VENV/bin/pip" install --quiet --upgrade pip &&
  "$VENV/bin/pip" install --quiet --only-binary=:all: -r requirements.txt || {
    echo "Setup failed. Copy the messages above and send them back for help."; read -r -p "Press Return to close."; exit 1; }
fi
"$VENV/bin/python" library.py
read -r -p "Press Return to close."