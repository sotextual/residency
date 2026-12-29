"""Example portable app: the state persists when its code is offloaded."""
from pathlib import Path
import os

state = Path(os.environ["RESIDENCY_STATE"]) / "counter.txt"
value = int(state.read_text()) if state.exists() else 0
value += 1
state.write_text(str(value))
print(f"Opened {value} time(s).")
