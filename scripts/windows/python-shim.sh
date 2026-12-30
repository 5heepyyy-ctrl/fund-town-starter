#!/bin/sh
# setup.cmd copies this to .venv/bin/python, so the commands in the notes work in Git Bash on Windows too.
export PYTHONUTF8=1
exec "$(dirname "$0")/../Scripts/python.exe" "$@"
