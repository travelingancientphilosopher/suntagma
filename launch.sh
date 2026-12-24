#!/bin/bash
# launch.sh --- start the app: find a suitable Python, give it the PATH a double-clicked program lacks
# (Homebrew, MacTeX, the volume's own .venv), and run `volume.py app`. Used by "Suntagma.command" and by the
# Suntagma.app that make_app.sh builds. Everything it prints goes to ~/Library/Logs/Suntagma.log when
# it was not started from a terminal.
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -t 1 ]; then
  mkdir -p "$HOME/Library/Logs"
  exec >>"$HOME/Library/Logs/Suntagma.log" 2>&1
  echo; echo "=== $(date) starting"
fi

for d in /opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin /Library/TeX/texbin /usr/texbin \
         /usr/local/texlive/*/bin/* "$HOME"/Library/TinyTeX/bin/*; do
  [ -d "$d" ] && case ":$PATH:" in *":$d:"*) ;; *) PATH="$PATH:$d";; esac
done
export PATH

ok_python() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; }

# the app's settings folder; from before the change of name it is still under the old one (appfolder.py moves it below)
CONF="$HOME/.config/suntagma"
[ ! -e "$CONF" ] && [ -d "$HOME/.config/volume-editor" ] && CONF="$HOME/.config/volume-editor"

PY=""
for c in "$VOLUME_PYTHON" "$APPDIR/../.venv/bin/python3" "$CONF/python" \
         /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3)"; do
  [ -n "$c" ] && [ -x "$c" ] && ok_python "$c" && { PY="$c"; break; }
done

if [ -z "$PY" ]; then
  MSG="Suntagma needs Python 3.10 or newer, and none was found. Install it from python.org (or with Homebrew: brew install python), then open the app again."
  echo "$MSG"
  if [ "$(uname)" = "Darwin" ]; then
    osascript -e "display dialog \"$MSG\" buttons {\"OK\"} default button 1 with icon caution with title \"Suntagma\"" >/dev/null 2>&1
  fi
  exit 1
fi

"$PY" "$APPDIR/appfolder.py"
[ -d "$HOME/.config/suntagma" ] && CONF="$HOME/.config/suntagma"
case "$PY" in "$HOME/.config/volume-editor/"*) [ -x "$CONF/python" ] && PY="$CONF/python";; esac

# The scripts need a few packages (PyYAML, bibtexparser, ...). Homebrew's and the system's Python refuse `pip install`
# (PEP 668), so the app keeps its own virtualenv, made once from the Python found above, shared by every project:
# ~/.config/suntagma/venv, with ~/.config/suntagma/python starting it (looked for first next time).
APPVENV="$CONF/venv"
if ! "$PY" -c 'import yaml, bibtexparser' 2>/dev/null; then
  if [ ! -x "$APPVENV/bin/python3" ]; then
    echo "setting up the app's Python packages in $APPVENV (once; needs the internet)"
    "$PY" -m venv "$APPVENV" && "$APPVENV/bin/python3" -m pip install --quiet --disable-pip-version-check -r "$APPDIR/packaging/requirements.txt" \
      || echo "could not install every package; see above (the app still starts)"
  fi
  if [ -x "$APPVENV/bin/python3" ]; then
    # a small script, not a symlink: Python finds its venv only when started by the venv's own path
    rm -f "$CONF/python"
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$APPVENV/bin/python3" > "$CONF/python"
    chmod +x "$CONF/python"
    PY="$APPVENV/bin/python3"
  fi
fi

export GIT_TERMINAL_PROMPT=0
echo "python: $PY"
# the native launcher (VOLUME_NATIVE=1) shows the page itself: only the server runs here
if [ -n "$VOLUME_NATIVE" ]; then
  exec "$PY" "$APPDIR/volume.py" app "$@"
fi
# its own window when pywebview is installed (pip3 install pywebview), otherwise the browser
if "$PY" -c 'import webview' 2>/dev/null; then
  echo "window: pywebview"
  exec "$PY" "$APPDIR/volume.py" app --window "$@"
fi
exec "$PY" "$APPDIR/volume.py" app "$@"
