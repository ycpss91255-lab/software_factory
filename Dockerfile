# Development environment of software_factory (#344): the `devel` stage is the repo's own docker environment that the
# herdr-tracks sandbox ([sandbox] base_image) wraps. glibc base (Debian), with python3 (3.11, has tomllib) and git:
# enough to run the herdr-tracks and worktree-tools tests. No docker, no ssh, no credentials.
# Build: docker build --target devel -t sf:devel - < Dockerfile
FROM debian:bookworm-slim AS devel
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
