# Suntagma as a web app: Python, pandoc 3, XeLaTeX, Git and the fonts the builds look for.
# Build from the repository's top folder:   docker build -f deploy/Dockerfile -t suntagma .
# (docker compose in deploy/ does this for you; see deploy/README.md)
FROM python:3.14-slim-trixie

ARG PANDOC_VERSION=3.7.0.2
# makes the PDF of a paper or chapter, as in the Mac app; LaTeX makes the others (and these when Typst cannot)
ARG TYPST_VERSION=0.14.0
# 1 adds LibreOffice (~600 MB): returned .doc/.odt/.rtf files then keep their tracked changes and comments
ARG WITH_LIBREOFFICE=0
ARG TARGETARCH

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/data \
    VE_ACCOUNTS_FILE=/data/accounts.json \
    VE_USERS_FILE=/data/users.txt \
    VE_BIND=0.0.0.0 \
    VE_PORT=8765

# TeX: Debian's XeLaTeX with the language and layout packages of engine/style-default/tex-packages.txt.
# Fonts: Libertinus (main text and Greek), Carlito (Calibri's metric twin, for the Word look), GFS Porson, Noto
# (Arabic, Hebrew, Syriac), DejaVu (in place of Menlo).
RUN apt-get update && apt-get install -y --no-install-recommends \
        git make curl xz-utils ca-certificates openssh-client tini fontconfig \
        texlive-xetex texlive-latex-recommended texlive-latex-extra texlive-plain-generic \
        texlive-lang-greek texlive-lang-arabic texlive-lang-other texlive-humanities latexmk lmodern \
        fonts-libertinus fonts-crosextra-carlito fonts-gfs-porson fonts-gfs-didot fonts-ebgaramond fonts-noto-core fonts-dejavu-core \
    && if [ "$WITH_LIBREOFFICE" = "1" ]; then apt-get install -y --no-install-recommends libreoffice-writer-nogui; fi \
    && arch="${TARGETARCH:-$(dpkg --print-architecture)}" \
    && curl -fsSL -o /tmp/pandoc.deb "https://github.com/jgm/pandoc/releases/download/${PANDOC_VERSION}/pandoc-${PANDOC_VERSION}-1-${arch}.deb" \
    && dpkg -i /tmp/pandoc.deb && rm /tmp/pandoc.deb \
    && case "$arch" in arm64) t=aarch64;; *) t=x86_64;; esac \
    && curl -fsSL "https://github.com/typst/typst/releases/download/v${TYPST_VERSION}/typst-${t}-unknown-linux-musl.tar.xz" \
       | tar -xJ -C /usr/local/bin --strip-components=1 "typst-${t}-unknown-linux-musl/typst" \
    && rm -rf /var/lib/apt/lists/* /usr/share/doc/* /usr/share/texlive/texmf-dist/doc \
    && fc-cache -f

COPY packaging/requirements.txt /tmp/requirements.txt
RUN grep -v '^pywebview' /tmp/requirements.txt > /tmp/req-web.txt && pip install -r /tmp/req-web.txt && rm /tmp/req*.txt

# The app's own files (deploy/Dockerfile.dockerignore keeps builds, the Mac wrapper and caches out)
COPY . /app
RUN useradd --uid 1000 --home-dir /data --no-create-home --shell /usr/sbin/nologin editor \
    && mkdir -p /data && chown editor:editor /data \
    && chmod +x /app/deploy/entrypoint.sh

USER editor
WORKDIR /data
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8765/webmode/health',timeout=4)"
ENTRYPOINT ["/usr/bin/tini", "--", "/app/deploy/entrypoint.sh"]
CMD ["serve"]
