# The Python the cache's tests run in as the tools image has it in 0.12.0 (DESIGN.md 11.1): Ubuntu 24.04's python3 3.12
# with the distribution's redis-py (python3-redis 4.3.4), the oldest redis-py the cache works with.
FROM ubuntu:24.04
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-redis \
    && rm -rf /var/lib/apt/lists/*
