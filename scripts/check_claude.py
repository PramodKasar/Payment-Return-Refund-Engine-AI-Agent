"""Kept for backwards compatibility: use scripts/check_llm.py."""
import runpy
import sys
from pathlib import Path

sys.exit(runpy.run_path(str(Path(__file__).with_name("check_llm.py")), run_name="__main__") or 0)
