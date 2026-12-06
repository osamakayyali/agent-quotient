#!/usr/bin/env python3
"""Run AQ straight from this folder, with nothing installed: python3 run_aq.py scan"""
import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("AQ needs Python 3.9 or newer; this is %d.%d." % sys.version_info[:2])

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aq.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
