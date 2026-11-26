# The Python the cache's tests run in as the Windows zip has it (DESIGN.md 11.3): CPython 3.12 with the newest redis-py,
# 8.2.0, the wheel the zip's requirements pin by its hash (pure Python, no dependency of its own on 3.11.3 and later).
FROM python:3.12-slim
# pip takes a hash only in a requirements file: requirements.txt beside this file.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
