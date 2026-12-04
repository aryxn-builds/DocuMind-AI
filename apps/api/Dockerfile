FROM python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d AS dependencies

WORKDIR /build
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip==26.3 \
    && python -m pip install --no-cache-dir --prefix /install -r requirements.txt \
    && PYTHONPATH=/install/lib/python3.13/site-packages python -m pip check

FROM dependencies AS qualification-dependencies
RUN python -m pip install --no-cache-dir --target /qualification pytest==9.0.2

FROM scratch AS qualification-tools
COPY --from=qualification-dependencies /qualification/ /

# Match the builder's Debian distribution and Python ABI. Keep package
# metadata from the supported runtime for vulnerability scanning.
FROM gcr.io/distroless/python3-debian13:nonroot@sha256:1929816372bb66828cc6f57c9bb2458d6fb07b5ec0dd50de33429a999cbb007d AS runtime
WORKDIR /app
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
