# Minimal runtime for Perchcape. No third-party packages, no build step.
FROM python:3.11-slim-bookworm

ARG PUID=1000
ARG PGID=1000
ARG UID_NAME=perch

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PERCHCAPE_STATE=/state

RUN groupadd --gid "${PGID}" "${UID_NAME}" \
    && useradd --uid "${PUID}" --gid "${PGID}" --home-dir /app --no-create-home \
       --shell /usr/sbin/nologin "${UID_NAME}" \
    && install -d -m 0755 /app /state

WORKDIR /app
COPY perchcape ./perchcape
COPY examples ./examples
COPY docker/entrypoint.sh /usr/local/bin/perchcape-entrypoint

RUN chmod 0755 /app/perchcape/web/* /usr/local/bin/perchcape-entrypoint \
    && python3 -m compileall -q perchcape \
    && chown -R "${PUID}:${PGID}" /app

USER ${PUID}:${PGID}
EXPOSE 8768

HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python3", "-c", "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8768/api/perchcape/health', timeout=2).read()"]

ENTRYPOINT ["/usr/local/bin/perchcape-entrypoint"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8768", "--state-dir", "/state"]
