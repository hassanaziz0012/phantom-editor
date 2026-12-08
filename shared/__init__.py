"""
Small helpers used from more than one top-level directory of the repo
(timecodes, SRT parsing, terminal output, ffmpeg/ffprobe, crash-safe JSON).

Modules here import only the standard library (shared/launch.py also uses python-dotenv,
shared/terminal.py pygments), so any script with the repo root on sys.path can use them.
"""
