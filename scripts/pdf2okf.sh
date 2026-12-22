#!/usr/bin/env bash
# Finds Python 3.11+ and starts the plugin launcher. Usage: pdf2okf.sh [--data DIR] <pdf2okf arguments>
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
check='import sys; sys.exit(sys.version_info < (3, 11))'

if [ -n "$PDF2OKF_PYTHON" ]; then
  exec "$PDF2OKF_PYTHON" "$here/launcher.py" "$@"
fi
# Each candidate is run, not just located: on Windows "python3" may be a Microsoft Store placeholder.
for candidate in python3 python python3.13 python3.12 python3.11; do
  if "$candidate" -c "$check" >/dev/null 2>&1; then
    exec "$candidate" "$here/launcher.py" "$@"
  fi
done
if py -3 -c "$check" >/dev/null 2>&1; then
  exec py -3 "$here/launcher.py" "$@"
fi

[ "$1" = "hook-read" ] && exit 0  # a hint is not worth an error
echo "Error: PDF2OKF needs Python 3.11 or newer, and none was found." >&2
echo "Hint: Install it from https://www.python.org/downloads/ or set PDF2OKF_PYTHON to the executable." >&2
exit 3
