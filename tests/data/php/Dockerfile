# The PHP the data layer's tests run in (tests/data/run.sh builds it): the server image's PHP (php:8.3, SQLite3 and
# pdo_sqlite built in) with the two PDO drivers the network databases need, as the server image gets them (DESIGN: the
# server image adds pdo_mysql and pdo_pgsql with libpq5 kept and libpq-dev only for the build). The command line image,
# not Apache's: the tests are programs, and the layer is the same code under both.
FROM php:8.3-cli

# libpq-dev only for the build (pdo_pgsql links libpq), libpq5 kept for the run; the package lists go with the build.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq-dev libpq5 \
    && docker-php-ext-install pdo_mysql pdo_pgsql \
    && apt-get purge -y --auto-remove libpq-dev \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Every warning is an error a test sees: the layer must never leave one in a server's log.
RUN printf 'error_reporting = E_ALL\ndisplay_errors = stderr\nmemory_limit = 512M\n' > /usr/local/etc/php/conf.d/tests.ini
