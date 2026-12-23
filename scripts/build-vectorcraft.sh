#!/usr/bin/env bash
# Build the VectorCraft download: a zip holding the helper, the panel and a
# double-clickable launcher. Nothing in it is compiled or signed.
#
#   scripts/build-vectorcraft.sh
#
# Like the .zxp, it carries the libusb of the machine that builds it, so build
# the one you publish on macOS.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST="$REPO_ROOT/dist"

VERSION="$(sed -n 's/.*ExtensionBundleVersion="\([^"]*\)".*/\1/p' \
  "$REPO_ROOT/cep/CSXS/manifest.xml" | head -1)"
[[ -n "$VERSION" ]] || { echo "Could not read version from the manifest." >&2; exit 1; }

NAME="cameo-vectorcraft-$VERSION"
STAGE="$DIST/$NAME"
OUTPUT="$DIST/$NAME.zip"

if [[ ! -d "$REPO_ROOT/helper/vendor/pydeps" ]]; then
  echo "==> Vendored Python packages are missing; building them"
  "$REPO_ROOT/scripts/vendor-pydeps.sh"
fi

echo "==> Staging"
rm -rf "$STAGE" "$OUTPUT"
mkdir -p "$STAGE/cep/css" "$STAGE/cep/js" "$STAGE/vectorcraft"

rsync -a \
  --exclude 'tests/' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '.venv/' \
  --exclude 'bin/' \
  "$REPO_ROOT/helper/" "$STAGE/helper/"

cp "$REPO_ROOT/cep/index.html" "$STAGE/cep/"
cp "$REPO_ROOT/cep/css/style.css" "$STAGE/cep/css/"
cp "$REPO_ROOT/cep/js/main.js" "$STAGE/cep/js/"
cp "$REPO_ROOT/vectorcraft/host-web.js" "$STAGE/vectorcraft/"
cp "$REPO_ROOT/vectorcraft/send-to-silhouette.command" "$STAGE/Send to Silhouette.command"
chmod +x "$STAGE/Send to Silhouette.command"

# GPL-2.0: the licence travels with the code.
cp "$REPO_ROOT/LICENSE" "$STAGE/LICENSE.txt"
cp "$REPO_ROOT/README.md" "$STAGE/README.md"

echo "==> Checking the staged package"
# -B: leave no __pycache__ behind in what is about to be zipped.
PYTHONPATH="$STAGE/helper" "${PYTHON:-python3}" -B -m cameo_helper.web --check

echo "==> Zipping"
(cd "$DIST" && zip -qr -X "$OUTPUT" "$NAME")

echo
echo "Built $OUTPUT ($(du -h "$OUTPUT" | cut -f1))"
