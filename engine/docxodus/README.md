# Docxodus (comparing two Word files)

`_framework/` is the WebAssembly build of [Docxodus](https://github.com/JSv4/Docxodus) 17.3.0 (MIT, see `LICENSE`), taken
from the npm package `docxodus`, folder `dist/wasm/_framework/`, each file gzipped. `server.py` serves the files with
`Content-Encoding: gzip` under `/static/docxodus/`, and `compare.js` runs them in a worker on the Send out page. Nothing is
sent to another server, and no program has to be installed, on a Mac, Windows, Linux or in the web version.

To update it:

    npm pack docxodus@<version> && tar xzf docxodus-<version>.tgz
    rm engine/docxodus/_framework/*
    for f in package/dist/wasm/_framework/*; do case "$f" in *.br|*.map) ;; *) gzip -9nc "$f" > "engine/docxodus/_framework/$(basename "$f").gz";; esac; done

then run `tests/test_tracked.py` and send yourself one tracked file as a check in Word.
