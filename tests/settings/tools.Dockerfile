# The tools image as tools/Dockerfile builds it (the base image this run built from the tree, BASE), with what DESIGN 11.1
# adds to it for the data layer, its migration runner and the cache: Ubuntu 24.04's MySQL/MariaDB and PostgreSQL drivers,
# redis-py, and PHP's command line with pdo_sqlite, pdo_mysql, pdo_pgsql and openssl. For tests/settings/run.sh until the
# tools image itself has them (deploy's part of 0.12.0).
ARG BASE
FROM ${BASE}
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-pymysql python3-pg8000 python3-redis \
       php8.3-cli php8.3-sqlite3 php8.3-mbstring php8.3-mysql php8.3-pgsql \
    && rm -rf /var/lib/apt/lists/*
ENTRYPOINT []
