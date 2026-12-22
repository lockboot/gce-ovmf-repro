# Build environment for reproducing GCE's OVMF (edk2 fork, CLANGDWARF DEBUG X64).
# Several clang/lld majors side by side; pick one per build with CLANG_VER (see Makefile).
FROM ubuntu:22.04

ARG LLVM_VERSIONS="15 16 17 18 19 20"
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential uuid-dev nasm acpica-tools python3 python3-distutils \
        git ca-certificates wget gnupg lsb-release software-properties-common \
    && wget -qO /tmp/llvm.sh https://apt.llvm.org/llvm.sh && chmod +x /tmp/llvm.sh \
    && for v in $LLVM_VERSIONS; do /tmp/llvm.sh $v && apt-get install -y --no-install-recommends lld-$v llvm-$v; done \
    && rm -rf /var/lib/apt/lists/* /tmp/llvm.sh \
    && ln -s /usr/bin/python3 /usr/bin/python

# Older majors from the Ubuntu archive (apt.llvm.org no longer serves these for jammy).
RUN apt-get update && apt-get install -y --no-install-recommends clang-13 lld-13 llvm-13 clang-14 lld-14 llvm-14 \
    && rm -rf /var/lib/apt/lists/*

# NASM 3.x: GCE's build encodes `rep insw` as 66 f3 6d; NASM 2.13-2.16 emit f3 66 6d, NASM
# 3.00-3.02 emit 66 f3 6d (PATCHES.md B5). Pinned and checksum-verified; edk2 finds it through
# NASM_PREFIX=/opt/nasm/bin/ (set by the Makefile).
ARG NASM_VERSION=3.01
ARG NASM_SHA256=b7324cbe86e767b65f26f467ed8b12ad80e124e3ccb89076855c98e43a9eddd4
RUN wget -qO /tmp/nasm.tar.xz https://www.nasm.us/pub/nasm/releasebuilds/${NASM_VERSION}/nasm-${NASM_VERSION}.tar.xz \
    && echo "${NASM_SHA256}  /tmp/nasm.tar.xz" | sha256sum -c - \
    && mkdir /tmp/nasm && tar -xJf /tmp/nasm.tar.xz -C /tmp/nasm --strip-components=1 \
    && cd /tmp/nasm && ./configure --prefix=/opt/nasm >/dev/null && make -j"$(nproc)" nasm ndisasm >/dev/null \
    && mkdir -p /opt/nasm/bin && cp nasm ndisasm /opt/nasm/bin/ \
    && cd / && rm -rf /tmp/nasm /tmp/nasm.tar.xz

# iasl 20250807: the GCE image's ACPI tables carry Creator ID "INTL" with Creator Revision
# 0x20250807 (e.g. RamDiskDxe's SSDT); Ubuntu 22.04's acpica-tools is 20200925, which changes that
# field and the checksum. Installed to /opt/iasl/bin, selected via IASL_PREFIX=/opt/iasl/bin/.
ARG ACPICA_VERSION=20250807
ARG ACPICA_SHA256=eaca4c0248db872a055ab38b0deab4f5f577d1a0cada0fcbc0d80955e2a98e33
RUN apt-get update && apt-get install -y --no-install-recommends bison flex m4 && rm -rf /var/lib/apt/lists/* \
    && wget -qO /tmp/acpica.tar.gz https://github.com/open-acpica/acpica/releases/download/${ACPICA_VERSION}/acpica-unix-${ACPICA_VERSION}.tar.gz \
    && echo "${ACPICA_SHA256}  /tmp/acpica.tar.gz" | sha256sum -c - \
    && mkdir /tmp/acpica && tar -xzf /tmp/acpica.tar.gz -C /tmp/acpica --strip-components=1 \
    && make -C /tmp/acpica -j"$(nproc)" iasl >/dev/null \
    && mkdir -p /opt/iasl/bin && cp /tmp/acpica/generate/unix/bin/iasl /opt/iasl/bin/ \
    && rm -rf /tmp/acpica /tmp/acpica.tar.gz
