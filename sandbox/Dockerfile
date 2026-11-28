FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 iproute2 procps psmisc lsof nginx cron sudo acl xxd bsdextrautils \
      file less jq bc gzip tar man-db manpages coreutils findutils util-linux \
    && rm -rf /var/lib/apt/lists/*
CMD ["sleep", "infinity"]
