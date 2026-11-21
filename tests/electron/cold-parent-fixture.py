"""Block an actual sidecar import so stdin EOF must work before app readiness."""
import asyncio
import builtins
import importlib.util
from pathlib import Path
import time

spec = importlib.util.spec_from_file_location("desktop_backend", Path(__file__).resolve().parents[2] / "desktop/backend_server.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
original = builtins.__import__
def blocked(name, *args, **kwargs):
    if name == "uvicorn":
        print("IMPORT_BLOCKED", flush=True)
        time.sleep(60)
    return original(name, *args, **kwargs)
builtins.__import__ = blocked
asyncio.run(module.serve())
