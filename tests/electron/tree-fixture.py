"""Test-only engine child: deliberately bypass Python cleanup to exercise OS containment."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

spec = importlib.util.spec_from_file_location("electron_backend", Path(__file__).resolve().parents[2] / "desktop/backend_server.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.contain_process_tree()
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(json.dumps({"enginePid": child.pid}), flush=True)
sys.stdin.readline()
os._exit(0)
