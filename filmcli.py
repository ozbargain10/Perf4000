#!/usr/bin/env python3
"""filmcli - kept as an alias for the perf4000 (formerly nkfilm) command.

The code now lives in the perf4000 package (perf4000/cli.py and friends):
  venv/bin/python -m perf4000 <command> ...
or with this file, unchanged:
  venv/bin/python filmcli.py <command> ...
"""
import sys

from perf4000.cli import main

if __name__ == "__main__":
    sys.exit(main())
