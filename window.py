"""window.py --- show the app in its own window instead of a browser tab (macOS: a native window around the system's web view).

Needs one package, pywebview:      pip3 install pywebview
Start:                             python3 app/volume.py app --window          (launch.sh does this by itself when pywebview is installed)

The same local server runs underneath; the window is only a frame around  http://127.0.0.1:<port>/workspace .
Closing the window stops the app. Without pywebview, the app opens in the browser as before.
"""
from __future__ import annotations

import threading
import webbrowser

import wording as WD


def available() -> bool:
    try:
        import webview  # noqa: F401
        return True
    except Exception:                                      # noqa: BLE001
        return False


def run(url: str, srv, title: str = WD.APP) -> None:
    """Block until the window is closed, then stop the server. `srv` is already serving in a thread."""
    try:
        import webview
    except Exception:                                      # noqa: BLE001
        webbrowser.open(url)
        threading.Event().wait()
        return
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    except Exception:                                      # noqa: BLE001  (older pywebview: the settings do not exist)
        pass
    webview.create_window(title, url, width=1360, height=880, min_size=(900, 600), text_select=True, confirm_close=False)
    webview.start()                                        # returns when the last window closes
    threading.Thread(target=srv.shutdown, daemon=True).start()
