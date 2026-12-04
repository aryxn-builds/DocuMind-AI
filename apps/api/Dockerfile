FROM python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d AS dependencies

WORKDIR /build
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip==26.3 \
    && python -m pip install --no-cache-dir --prefix /install -r requirements.txt \
    && PYTHONPATH=/install/lib/python3.13/site-packages python -m pip check

FROM dependencies AS qualification-dependencies
RUN python -m pip install --no-cache-dir --target /qualification pytest==9.0.2

FROM dependencies AS runtime-security
# Supply the Debian security update that the pinned Distroless base lacks.
# Keep the official control record and file checksum inventory for Trivy.
RUN set -eu; \
    mkdir -p /patch/libssl /runtime-patch/var/lib/dpkg/status.d; \
    cd /patch/libssl; \
    apt-get update; \
    apt-get download 'libssl3t64=3.5.10-1~deb13u1'; \
    set -- libssl3t64_*.deb; \
    dpkg-deb -x "$1" /runtime-patch; \
    dpkg-deb -f "$1" > /runtime-patch/var/lib/dpkg/status.d/libssl3t64; \
    dpkg-deb -e "$1" /patch/libssl/control; \
    cp /patch/libssl/control/md5sums /runtime-patch/var/lib/dpkg/status.d/libssl3t64.md5sums

# Match the builder's Debian distribution and Python ABI. Keep package
# metadata from the supported runtime for vulnerability scanning.
FROM gcr.io/distroless/python3-debian13:nonroot@sha256:1929816372bb66828cc6f57c9bb2458d6fb07b5ec0dd50de33429a999cbb007d AS runtime
WORKDIR /app
COPY --from=runtime-security /runtime-patch/ /

# CPython's uuid module falls back to the standard-library implementation.
# Remove the unused native library and its package metadata together.
USER 0:0
RUN ["/usr/bin/python3", "-c", "from pathlib import Path\nlibs = tuple(Path('/usr/lib/x86_64-linux-gnu').glob('libuuid.so.1*'))\nassert libs, 'Expected libuuid from the pinned base'\nfor lib in libs:\n    lib.unlink()\nstatus = Path('/var/lib/dpkg/status.d/libuuid1')\nstatus.unlink()\nstatus.with_suffix('.md5sums').unlink(missing_ok=True)"]

COPY --from=dependencies /install/lib/python3.13/site-packages/ /opt/python/
COPY app ./app

ENV PYTHONPATH=/app:/opt/python \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=2

USER 65532:65532
EXPOSE 8000
ENTRYPOINT ["/usr/bin/python3"]
CMD ["-c", "import os; import uvicorn; uvicorn.run('app.main:app', host='0.0.0.0', port=int(os.environ.get('PORT', '8000')))"]

# CI alone adds test tools. The default image remains the production runtime.
FROM runtime AS qualification
COPY --from=qualification-dependencies /qualification/ /opt/qualification/
ENV PYTHONPATH=/app:/opt/python:/opt/qualification

FROM runtime AS production
