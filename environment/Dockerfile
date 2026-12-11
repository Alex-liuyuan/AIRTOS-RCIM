# Reproducible Linux base environment for Deterministic DMA Fault Containment artifact.
# All core verification and runtime benchmarks require only GCC (C11 + pthreads) and Python 3 stdlib.
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        build-essential \
        gcc \
        libc6-dev \
        python3 \
    && rm -rf /var/lib/apt/lists/*
