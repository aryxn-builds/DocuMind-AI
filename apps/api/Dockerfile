FROM python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d AS dependencies

WORKDIR /build
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip==26.3 \
    && python -m pip install --no-cache-dir --prefix /install -r requirements.txt \
    && PYTHONPATH=/install/lib/python3.13/site-packages python -m pip check

FROM dependencies AS qualification-dependencies
RUN python -m pip install --no-cache-dir --target /qualification pytest==9.0.2 pytest-asyncio==1.4.0

FROM dependencies AS bge-artifacts
COPY app/ai/embedding_profile.py ./app/ai/embedding_profile.py
COPY scripts/prepare_bge.py ./scripts/prepare_bge.py
RUN PYTHONPATH=/build python scripts/prepare_bge.py /model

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

# Update glibc and its loader together while retaining the runtime file allowlist.
RUN set -eu; \
    mkdir -p /patch/glibc /glibc-patch/var/lib/dpkg/status.d; \
    cd /patch/glibc; \
    apt-get download 'libc6=2.41-12+deb13u6' 'libc-bin=2.41-12+deb13u6'; \
    for package in libc6 libc-bin; do \
        dpkg-deb -x "${package}_"*.deb /glibc-patch; \
        dpkg-deb -f "${package}_"*.deb > "/glibc-patch/var/lib/dpkg/status.d/$package"; \
        dpkg-deb -e "${package}_"*.deb "$package"; \
        cp "$package/md5sums" "/glibc-patch/var/lib/dpkg/status.d/$package.md5sums"; \
    done

# Build upstream fixes for native libraries that still lack trixie updates.
# Only the resulting shared objects are copied into the runtime.
FROM runtime-security AS native-libraries
RUN apt-get install -y --no-install-recommends cmake gcc libc6-dev make xz-utils
WORKDIR /build/native
RUN python -c "from hashlib import sha3_256; from pathlib import Path; from urllib.request import urlopen; payload = urlopen('https://sqlite.org/2026/sqlite-amalgamation-3540100.zip', timeout=60).read(); assert sha3_256(payload).hexdigest() == '92281c86e2957f9b9305890f9ac04204caa7b677cc868dc326d942689df28e30'; Path('sqlite.zip').write_bytes(payload)" \
    && python -m zipfile -e sqlite.zip sqlite \
    && mkdir -p /native/usr/lib/x86_64-linux-gnu \
    && gcc -shared -fPIC -O2 -Wl,-soname,libsqlite3.so.0,-z,relro,-z,now \
        -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_SESSION -DSQLITE_ENABLE_PREUPDATE_HOOK \
        sqlite/sqlite-amalgamation-3540100/sqlite3.c -ldl -lm -pthread \
        -o /native/usr/lib/x86_64-linux-gnu/libsqlite3.so.0
# Pin the upstream Expat commit containing the four merged security fixes
# that are newer than the 2.11.0 release archive.
RUN python -c "from hashlib import sha256; from pathlib import Path; from urllib.request import urlopen; payload = urlopen('https://codeload.github.com/libexpat/libexpat/tar.gz/c878885fe8fbee8b63ab2d7068be70c83cd7f1b4', timeout=60).read(); assert sha256(payload).hexdigest() == 'b842107833af970c7bf2a8b77648a69edc00610af83b9d27c25028009a178b4c'; Path('expat.tar.gz').write_bytes(payload)" \
    && mkdir -p expat \
    && tar -xzf expat.tar.gz --strip-components=1 -C expat \
    && cmake -S expat/expat -B expat-build -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_INSTALL_LIBDIR=lib/x86_64-linux-gnu \
        -DEXPAT_SHARED_LIBS=ON -DEXPAT_BUILD_TOOLS=OFF -DEXPAT_BUILD_TESTS=OFF \
        -DEXPAT_BUILD_EXAMPLES=OFF -DEXPAT_BUILD_DOCS=OFF \
    && cmake --build expat-build --parallel 2 \
    && DESTDIR=/expat-install cmake --install expat-build \
    && cp -a /expat-install/usr/lib/x86_64-linux-gnu/libexpat.so.1* /native/usr/lib/x86_64-linux-gnu/

# Build the supported upstream CPython patch release. Link its extensions
# against the same libraries whose actual versions are checked in CI.
FROM native-libraries AS python-runtime
RUN apt-get install -y --no-install-recommends \
    libbz2-dev libexpat1-dev libffi-dev liblzma-dev libsqlite3-dev libssl-dev zlib1g-dev
RUN python -c "from hashlib import sha256; from pathlib import Path; from urllib.request import urlopen; payload = urlopen('https://www.python.org/ftp/python/3.13.18/Python-3.13.18.tar.xz', timeout=60).read(); assert sha256(payload).hexdigest() == 'abb0102e6d4ae027509bcb82327d9dd85515b44a3ba8ad538cfc5e9847029f68'; Path('cpython.tar.xz').write_bytes(payload)" \
    && tar -xJf cpython.tar.xz \
    && cd Python-3.13.18 \
    && printf '*disabled*\nreadline\n_curses\n_curses_panel\n' > Modules/Setup.local \
    && ./configure --prefix=/opt/cpython --enable-shared --with-system-expat \
        --without-ensurepip --without-readline --disable-test-modules \
    && make -j2 \
    && make altinstall

# Match the builder's Debian distribution and Python ABI. Keep package
# metadata from the supported runtime for vulnerability scanning.
FROM gcr.io/distroless/python3-debian13:nonroot@sha256:1929816372bb66828cc6f57c9bb2458d6fb07b5ec0dd50de33429a999cbb007d AS runtime
WORKDIR /app
COPY --from=runtime-security /runtime-patch/ /

# Remove superseded libraries and optional terminal libraries as well as
# their package records. No application command needs an interactive shell.
USER 0:0
RUN --mount=type=bind,from=runtime-security,source=/glibc-patch,target=/glibc-patch \
    --mount=type=bind,source=scripts/patch_glibc.py,target=/patch_glibc.py \
    ["/usr/bin/python3", "/patch_glibc.py"]
RUN ["/usr/bin/python3", "-c", "from pathlib import Path\nimport shutil\nsystem_libs = Path('/usr/lib/x86_64-linux-gnu')\npackage_status = Path('/var/lib/dpkg/status.d')\npackage_libraries = {'libuuid1': ['libuuid.so.1'], 'libsqlite3-0': ['libsqlite3.so.0'], 'libexpat1': ['libexpat.so.1'], 'libncursesw6': ['libformw.so.6', 'libmenuw.so.6', 'libncursesw.so.6', 'libpanelw.so.6'], 'libtinfo6': ['libtic.so.6', 'libtinfo.so.6'], 'libreadline8t64': ['libhistory.so.8', 'libreadline.so.8']}\nfor package, patterns in package_libraries.items():\n    for soname in patterns:\n        for library in system_libs.glob(soname + '*'):\n            library.unlink()\n    (package_status / package).unlink()\n    (package_status / (package + '.md5sums')).unlink(missing_ok=True)\nshutil.rmtree('/usr/lib/python3.13')\nfor binary in ('/usr/bin/python3', '/usr/bin/python3.13'):\n    Path(binary).unlink()\nfor library in system_libs.glob('libpython3.13.so*'):\n    library.unlink()\nfor package in ('libpython3.13-minimal', 'libpython3.13-stdlib', 'python3.13-minimal', 'python3.13-venv'):\n    (package_status / package).unlink()\n    (package_status / (package + '.md5sums')).unlink(missing_ok=True)"]
COPY --from=native-libraries /native/ /
COPY --from=python-runtime /opt/cpython/bin/python3.13 /opt/cpython/bin/python3.13
COPY --from=python-runtime /opt/cpython/lib/libpython3.13.so.1.0 /opt/cpython/lib/libpython3.13.so.1.0
COPY --from=python-runtime /opt/cpython/lib/python3.13/ /opt/cpython/lib/python3.13/
COPY --from=dependencies /install/lib/python3.13/site-packages/ /opt/python/
COPY --from=bge-artifacts /model/ /opt/bge/
COPY app ./app

ENV PYTHONPATH=/app:/opt/python \
    LD_LIBRARY_PATH=/opt/cpython/lib \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=2

USER 65532:65532
EXPOSE 8000
ENTRYPOINT ["/opt/cpython/bin/python3.13"]
CMD ["-c", "import os; import uvicorn; uvicorn.run('app.main:app', host='0.0.0.0', port=int(os.environ.get('PORT', '8000')))"]

# CI alone adds test tools. The default image remains the production runtime.
FROM runtime AS qualification
COPY --from=qualification-dependencies /qualification/ /opt/qualification/
ENV PYTHONPATH=/app:/opt/python:/opt/qualification

FROM runtime AS production
