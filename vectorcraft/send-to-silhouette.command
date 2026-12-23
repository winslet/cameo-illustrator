#!/usr/bin/env bash
# Start the Send to Silhouette panel for VectorCraft.
#
# Double-click it in Finder. The Terminal window that opens is the helper: close
# it, or close the panel's browser tab, to stop.
#
# Works from the release zip, where it sits beside helper/, and from a checkout,
# where it lives in vectorcraft/.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -d "$HERE/helper" ]]; then
  ROOT="$HERE"
else
  ROOT="$(dirname "$HERE")"
fi
HELPER="$ROOT/helper"

ARCH=x86_64
[[ "$(uname -m)" == arm64 ]] && ARCH=arm64

# The same interpreters, in the same order, that the Illustrator panel tries.
CANDIDATES=(
  "$HELPER/runtime/macos-$ARCH/bin/python3"
  "$ROOT/.venv/bin/python3"
  /opt/homebrew/bin/python3
  /usr/local/bin/python3
  /usr/bin/python3
  python3
)

new_enough() {
  command -v "$1" >/dev/null 2>&1 &&
    "$1" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null
}

drives_usb() {
  PYTHONPATH="$HELPER/vendor/pydeps:$HELPER" "$1" -c 'import usb1, usb.core' \
    >/dev/null 2>&1
}

PYTHON=""
for candidate in "${CANDIDATES[@]}"; do
  new_enough "$candidate" || continue
  # Failing everything else, start anyway: the panel then says why USB failed.
  [[ -n "$PYTHON" ]] || PYTHON="$candidate"
  if drives_usb "$candidate"; then
    PYTHON="$candidate"
    break
  fi
done

if [[ -z "$PYTHON" ]]; then
  echo "Python 3.9 or newer is needed: https://www.python.org/downloads/" >&2
  read -r -p "Press Return to close." || true
  exit 1
fi

export PYTHONPATH="$HELPER"
export PYTHONUNBUFFERED=1
export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib:/usr/local/lib:${DYLD_FALLBACK_LIBRARY_PATH:-}"
exec "$PYTHON" -m cameo_helper.web "$@"
