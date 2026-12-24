#!/usr/bin/env python3
"""filmcli - kept as an alias for the nkfilm command.

The code now lives in the nkfilm package (nkfilm/cli.py and friends):
  venv/bin/python -m nkfilm <command> ...
or with this file, unchanged:
  venv/bin/python filmcli.py <command> ...
"""
import sys

from nkfilm.cli import main

if __name__ == "__main__":
    sys.exit(main())
