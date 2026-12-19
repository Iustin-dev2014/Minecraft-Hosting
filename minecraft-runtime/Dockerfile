ARG JAVA_VERSION=21
FROM eclipse-temurin:${JAVA_VERSION}-jre-jammy

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libcurl4 libssl3 libstdc++6 libgcc-s1 libatomic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /data
CMD ["tail", "-f", "/dev/null"]
