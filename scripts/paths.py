"""Default locations, shared with scripts/lib.sh: everything lives under AF_DIR (default ~/.cache/alert-fatigue)."""
import os

AF_DIR = os.environ.get("AF_DIR") or os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "alert-fatigue")
BIN = os.environ.get("BIN") or os.path.join(AF_DIR, "bin")
LIVE = os.environ.get("LIVE") or os.path.join(AF_DIR, "live")
