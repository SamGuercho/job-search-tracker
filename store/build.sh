#!/bin/sh
# Builds the Chrome Web Store / Edge Add-ons package: store/dist/ezri-extension-<version>.zip
set -eu
cd "$(dirname "$0")/.."
version=$(python3 -c "import json; print(json.load(open('extension/manifest.json'))['version'])")
mkdir -p store/dist
out="store/dist/ezri-extension-$version.zip"
rm -f "$out"
(cd extension && zip -qr -X "../$out" . -x "README.md" -x ".*" -x "*/.*")
echo "$out"
unzip -l "$out" | tail -n +4 | sed '$d' | sed '$d' | awk '{print "  " $4}'
