# The tools image as tools/Dockerfile builds it (BASE), its entry point off: tests/settings/run.sh runs the admin service,
# the migrations' runner and the flows on it by their own commands.
ARG BASE
FROM ${BASE}
ENTRYPOINT []
