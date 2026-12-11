FROM ubuntu:26.04 AS packaged
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y --no-install-recommends sogo=5.12.4-1.2 libsope1 sope-bin mariadb-server memcached openssl python3 python3-fastapi python3-httpx && rm -rf /var/lib/apt/lists/*
RUN touch /etc/sogo-files-disposable-fixture

FROM packaged AS preview
RUN apt-get update -qq \
    && apt-get install -y --no-install-recommends dovecot-imapd python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 19999 sogo-preview-mail \
    && useradd --no-create-home --uid 19999 --gid 19999 --shell /usr/sbin/nologin sogo-preview-mail \
    && touch /etc/sogo-files-local-preview
COPY requirements.txt /tmp/sogo-files-requirements.txt
RUN python3 -m venv /opt/sogo-files-preview \
    && /opt/sogo-files-preview/bin/python -m pip install --no-cache-dir -r /tmp/sogo-files-requirements.txt \
    && rm /tmp/sogo-files-requirements.txt

FROM packaged AS probe
