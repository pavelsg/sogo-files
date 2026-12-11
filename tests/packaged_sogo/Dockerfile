FROM ubuntu:26.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y --no-install-recommends sogo=5.12.4-1.2 libsope1 sope-bin mariadb-server memcached openssl python3 python3-fastapi python3-httpx && rm -rf /var/lib/apt/lists/*
RUN touch /etc/sogo-files-disposable-fixture
