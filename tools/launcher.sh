#!/bin/sh
# bogo: the command of the installed Bogolang on Linux (DESIGN.md 40.5, 44.4).
# It starts the engine that sits beside it, by its full path and in Python's isolated mode.
# tools/build_installer.py writes the engine version in place of @ENGINE@.
here=$(dirname "$(readlink -f "$0")")
exec "$here/../engine/@ENGINE@/bin/python3" -I -m bogolang "$@"
