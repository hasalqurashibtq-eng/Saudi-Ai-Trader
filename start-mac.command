#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then echo "ثبّت Python 3 من python.org ثم أعد المحاولة"; read -r; exit 1; fi
( sleep 2; open "http://localhost:8000/?key=$(python3 -c 'import json;print(json.load(open("config.json"))["access_key"])' 2>/dev/null)" ) &
python3 run.py
