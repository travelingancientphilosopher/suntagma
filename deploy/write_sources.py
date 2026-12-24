#!/usr/bin/env python3
"""write_sources.py FILE LIBERTINUS_VERSION --- lists the programs in the server image, their exact versions and where their source code is.

The Dockerfile runs it at the end of the build. Many of the programs are under the GPL or the AGPL, whose terms ask that
the source of the very versions that are given out can be had: this list goes along in the image, and the release
workflow attaches it to the release (see THIRD-PARTY-NOTICES.md).
"""
import importlib.metadata as md
import platform
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote


def out(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def main(dest: str, libertinus: str) -> None:
    pandoc = out("pandoc", "--version").split()[1]
    typst = out("typst", "--version").split()[1]
    py = platform.python_version()
    lines = ["Programs inside the Suntagma server image, their versions, and where their source code is.",
             "Their license texts are in the image: /usr/share/doc/<package>/copyright, /app/licenses, and, for the Python",
             "packages, /usr/local/lib/python*/site-packages/<package>.dist-info.", "",
             "Suntagma itself: https://github.com/travelingancientphilosopher/suntagma",
             f"pandoc {pandoc}: https://github.com/jgm/pandoc/archive/refs/tags/{pandoc}.tar.gz",
             f"typst {typst}: https://github.com/typst/typst/archive/refs/tags/v{typst}.tar.gz",
             f"Libertinus fonts {libertinus}: https://github.com/alerque/libertinus/archive/refs/tags/v{libertinus}.tar.gz",
             f"Python {py}: https://www.python.org/ftp/python/{py}/Python-{py}.tgz", "", "Python packages:"]
    for d in sorted(md.distributions(), key=lambda d: d.metadata["Name"].lower()):
        lines.append(f"{d.metadata['Name']} {d.version}: https://pypi.org/project/{d.metadata['Name']}/{d.version}/#files")
    import pymupdf
    lines.append(f"MuPDF {pymupdf.mupdf_version} (inside PyMuPDF): https://mupdf.com/downloads/archive/mupdf-{pymupdf.mupdf_version}-source.tar.gz")
    lines += ["", "Debian packages (source package, version; Debian keeps every version at snapshot.debian.org):"]
    got = set()
    for ln in out("dpkg-query", "-W", "-f", "${binary:Package}\t${source:Package}\t${source:Version}\n").splitlines():
        name, src, ver = ln.split("\t")
        if name.split(":")[0] != "pandoc":              # pandoc's own .deb, listed above; the rest is Debian's
            got.add((src, ver))
    lines += [f"{s} {v}: https://snapshot.debian.org/package/{quote(s, safe='')}/{quote(v, safe='')}/" for s, v in sorted(got)]
    Path(dest).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{dest}: {len(got)} Debian source packages")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
