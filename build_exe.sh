#!/bin/bash
# Windows 版の PathOpen.exe を作る (Git Bash で動かす) → dist/PathOpen.exe
#
# 前提: PyInstaller を入れた Python。既定は .venv/Scripts/python.exe。ほかの物を使うときは環境変数 PYTHON に書く
set -eu
cd "$(dirname "$0")"
PYTHON="${PYTHON:-.venv/Scripts/python.exe}"
ROOT="$(cygpath -m "$PWD")"
"$PYTHON" -m PyInstaller --noconfirm --onefile --noconsole --name PathOpen \
  --runtime-tmpdir '%LOCALAPPDATA%\PathOpen\runtime' --icon "$ROOT/path_open.ico" --version-file "$ROOT/win_version.txt" \
  --add-data "$ROOT/path_open_icon.png;." \
  --distpath dist --workpath build/work --specpath build/spec "$ROOT/path_open.py"
sha256sum dist/PathOpen.exe
