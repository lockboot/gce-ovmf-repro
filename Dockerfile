# Build environment for reproducing GCE's OVMF (edk2 fork, CLANGDWARF DEBUG X64).
# The pinned compiler is a Chromium LLVM snapshot mounted at /opt/clang (make fetch-clang); NASM and
# iasl are built here at the pinned versions. Optional sweep toolchains at the end.
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential uuid-dev python3 python3-distutils python3-cryptography git ca-certificates wget \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/bin/python3 /usr/bin/python

# llvm-objdump (+ nm, dwarfdump) from the same Chromium LLVM revision as the pinned compiler, for
# make asmdiff/fnmatch/libobj and ad-hoc disassembly (the clang snapshot itself has no objdump).
# On PATH as llvm-objdump.
ARG LLVM_TOOLS_REV=llvmorg-24-init-211-g4584a648-1
ARG LLVM_TOOLS_SHA256=33dfd9bf88c2ba1fb5a870f177165933f5ea80cf94a83a1b5077e582c56d5f1d
RUN wget -qO /tmp/llvmobjdump.tar.xz https://commondatastorage.googleapis.com/chromium-browser-clang/Linux_x64/llvmobjdump-${LLVM_TOOLS_REV}.tar.xz \
    && echo "${LLVM_TOOLS_SHA256}  /tmp/llvmobjdump.tar.xz" | sha256sum -c - \
    && mkdir -p /opt/llvm-tools && tar -xJf /tmp/llvmobjdump.tar.xz -C /opt/llvm-tools \
    && rm /tmp/llvmobjdump.tar.xz
ENV PATH=/opt/llvm-tools/bin:$PATH

# NASM 3.x: GCE's build encodes `rep insw` as 66 f3 6d; NASM 2.13-2.16 emit f3 66 6d, NASM
# 3.00-3.02 emit 66 f3 6d (notes/PATCHES.md B5). Pinned and checksum-verified; edk2 finds it through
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

# Compiler-sweep toolchains (tools/clang-sweep.sh, make build SNAP= CLANG_VER=N). Not needed for
# the pinned build: CI builds with --build-arg SWEEP_TOOLCHAINS=0 (make image-ci).
ARG SWEEP_TOOLCHAINS=1
ARG LLVM_VERSIONS="15 16 17 18 19 20"
RUN if [ "$SWEEP_TOOLCHAINS" = 1 ]; then \
        apt-get update && apt-get install -y --no-install-recommends gnupg lsb-release software-properties-common \
        && wget -qO /tmp/llvm.sh https://apt.llvm.org/llvm.sh && chmod +x /tmp/llvm.sh \
        && for v in $LLVM_VERSIONS; do /tmp/llvm.sh $v && apt-get install -y --no-install-recommends lld-$v llvm-$v; done \
        && apt-get install -y --no-install-recommends clang-13 lld-13 llvm-13 clang-14 lld-14 llvm-14 \
        && rm -rf /var/lib/apt/lists/* /tmp/llvm.sh; \
    fi
