"""Keep this explicitly running evaluation awake; release when stop file appears."""
import ctypes
import os
import time
from .usable_agents import OUTPUT, write_json

write_json(OUTPUT / "awake.json", {"pid": os.getpid()})
ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
try:
    while not (OUTPUT / "stop-awake").exists():
        time.sleep(20)
finally:
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
