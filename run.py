"""Launcher for AVELIN CODE (also used as PyInstaller entry point)."""
import sys

from avelin.main import main

if __name__ == "__main__":
    sys.exit(main())
