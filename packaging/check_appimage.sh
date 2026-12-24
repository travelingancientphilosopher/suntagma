#!/bin/sh
# Unpacks a built AppImage and starts the programs inside it: packaging can break them without an error.
#   sh packaging/check_appimage.sh Suntagma_0.1.0_amd64.AppImage
set -e
app=$(realpath "$1")
dir=$(mktemp -d)
cd "$dir"
"$app" --appimage-extract > /dev/null
in=squashfs-root/usr/lib/Suntagma
"$in/bin/pandoc" --version | head -1
"$in/bin/make" --version | head -1
"$in/bin/typst" --version
"$in/python/bin/python3" -B -c "import ssl, sqlite3, lxml.etree, yaml, bibtexparser, pymupdf; print('Python and its packages start')"
printf 'A test.[^1]\n\n[^1]: With a note.\n' > a.md
"$in/bin/pandoc" a.md -o a.pdf --pdf-engine="$PWD/$in/bin/typst"
test "$(head -c 4 a.pdf)" = %PDF && echo "a PDF is made"
cd / && rm -rf "$dir"
