"""pdfpic.py --- the first page of a PDF as a PNG:  python3 pdfpic.py in.pdf out.png [longest side in pixels]

Made with PyMuPDF (in the packaged app), else Ghostscript, else the Mac's sips (less sharp). Not with qlmanage: that is
Quick Look, which handles every kind of file, music and video too. It is the likely reason macOS asked, in the app's name, for
access to Apple Music while a look's preview was being made (Dec 24 2026; not confirmed in the system log).
"""
from __future__ import annotations

import shutil
import subprocess
import sys


def first_page(pdf: str, png: str, side: int = 1100) -> bool:
    try:
        try:
            import pymupdf
        except ImportError:
            import fitz as pymupdf                            # its older name
        with pymupdf.open(pdf) as doc:
            r = doc[0].rect
            z = side / max(r.width, r.height)
            doc[0].get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False).save(png)
        return True
    except ImportError:
        pass
    if shutil.which("gs"):
        cmd = ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r110", "-dFirstPage=1", "-dLastPage=1", "-o", png, pdf]
    elif shutil.which("sips"):
        cmd = ["sips", "-s", "format", "png", "-Z", str(side), pdf, "--out", png]
    else:
        print("No picture of the page: this needs PyMuPDF (pip install pymupdf) or Ghostscript.")
        return False
    return subprocess.run(cmd, stdout=subprocess.DEVNULL).returncode == 0


if __name__ == "__main__":
    sys.exit(0 if first_page(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 1100) else 1)
