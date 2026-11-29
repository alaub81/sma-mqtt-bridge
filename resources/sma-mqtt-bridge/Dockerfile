# Intentionally follow stable 3.15 patches; refresh the base at build time.
FROM python:3.15-slim-trixie

# Apply Debian security fixes that are newer than the published Python base.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --requirement requirements.txt \
    && python -m pip check \
    && python -m pip uninstall --yes pip \
    && python -c 'import shutil, sysconfig; shutil.rmtree(sysconfig.get_path("stdlib") + "/ensurepip")' \
    && groupadd --gid 10001 smab \
    && useradd --uid 10001 --gid smab --no-create-home smab \
    && mkdir -p /data/sma-mqtt-bridge/state \
    && chown -R smab:smab /data/sma-mqtt-bridge
COPY sma_mqtt_bridge/ ./sma_mqtt_bridge/
COPY profiles/ ./profiles/
COPY translate/ ./translate/

ARG SMAB_BUILD_VERSION=0.0.0+unknown
RUN python -c 'import os, pathlib; from sma_mqtt_bridge.version import VERSION; value = os.environ["SMAB_BUILD_VERSION"]; assert VERSION.fullmatch(value), "Invalid build version"; pathlib.Path("sma_mqtt_bridge/_build_version.txt").write_text(value + "\n", encoding="utf-8")'

ENV SMAB_STATE_DIR=/data/sma-mqtt-bridge/state
USER 10001:10001
VOLUME ["/data/sma-mqtt-bridge/state"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-m", "sma_mqtt_bridge", "--healthcheck"]
ENTRYPOINT ["python", "-m", "sma_mqtt_bridge"]
