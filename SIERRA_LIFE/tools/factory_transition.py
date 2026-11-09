"""Compatibility command; reviewed coordinator resides in the application root."""
import runpy
from pathlib import Path
if __name__=="__main__":runpy.run_path(str(Path(__file__).resolve().parents[2]/"tools/factory_transition.py"),run_name="__main__")
