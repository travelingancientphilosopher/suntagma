#!/bin/sh
# patchelf for linuxdeploy (the AppImage; PATCHELF in .github/workflows/desktop.yml): leaves statically linked
# programs alone. They need no libraries, and patchelf breaks them: Typst then crashed as soon as it started.
for file; do :; done      # the last argument is the file
[ -n "$(patchelf --print-needed "$file" 2> /dev/null)" ] || exit 0
exec patchelf "$@"
