# Reproduce GCE's OVMF build (edk2 fork). The edk2 tree (./edk2) is bind-mounted at the exact
# workspace path Google built in, so every embedded path matches the target image.
#
#   make image                      build the toolchain image (several clang majors)
#   make fetch-clang                fetch the pinned LLVM trunk snapshot (default SNAP)
#   make build [MODULE=MdeModulePkg/.../X.inf]   build OVMF.fd (or one module) with the pinned
#                                   toolchain; extracts the no-source GCE blobs first (make blobs)
#   make build CLANG_VER=17 SNAP=   build with a distro clang instead
#   make compare CLANG_VER=17       compare built modules against the target .fd
#   make asmdiff CLANG_VER=17 MOD=EnglishDxe   normalized disassembly diff, target vs built
#   make fnmatch CLANG_VER=17 MOD=EnglishDxe   per-function exact/similarity match vs target
#   make fetch-clang SNAP=<name>    download a Chromium LLVM trunk snapshot into toolchains/<name>
#   make build SNAP=<name> ...      build with that snapshot instead of a distro clang
#                                   (<name> e.g. clang-llvmorg-19-init-8091-gab037c4f-1)
#   make libobj SNAP=.. LIB=OvmfPkg/Library/X/X OBJ=File FUNC=Name   recompile one library after a
#                                   full build and disassemble one function (fast source iteration)
#   make baseline                   exact-image baseline: source build, then every module whose FFS
#                                   does not match yet is assembled from the target's sections
#                                   (list in $(OUT)/baseline-blobs.txt), GenFds re-run, SHA-256 checked
#   make shell                      interactive shell in the build env

IMAGE      ?= goog-edk2:build
CLANG_VER  ?= 17
TARGET_FD  ?= images/gce-ovmf-tdx-624ac419.fd
BUILD_HASH ?= eeea154c3ea9f6621a3a6be172c940339747
WS         := /build/work/$(BUILD_HASH)/google3/blaze-out/k8-fastbuild/genfiles/third_party/edk2/ovmf_x64_csm_debug_workspace_dir/ovmf_x64_csm_debug_edk2_files_dir
DSC        ?= OvmfPkg/OvmfPkgX64.dsc
# GCE feature set (PATCHES.md B8); GCE_BLOBS=TRUE includes the extracted binary stand-ins (F4).
DEFINES    ?= -D FD_SIZE_2MB -D CSM_ENABLE -D TPM2_ENABLE -D TPM1_ENABLE=FALSE -D CC_MEASUREMENT_ENABLE=TRUE -D NETWORK_ISCSI_ENABLE=FALSE -D GCE_BLOBS=TRUE
MODULE     ?=
# Pinned toolchain (PATCHES.md B5): LLVM trunk 2026-08-11, Chromium prebuilt.
SNAP       ?= clang-llvmorg-24-init-3796-g20e97c4b-1
CHROMIUM_CLANG := https://commondatastorage.googleapis.com/chromium-browser-clang/Linux_x64

ifeq ($(SNAP),)
OUT        := out/clang$(CLANG_VER)
CLANG_BIN  := /usr/lib/llvm-$(CLANG_VER)/bin/
CLANG_MNT  :=
else
OUT        := out/$(SNAP)
CLANG_BIN  := /opt/clang/bin/
CLANG_MNT  := -v $(CURDIR)/toolchains/$(SNAP):/opt/clang:ro
endif

NASM_ENV   := -e NASM_PREFIX=/opt/nasm/bin/ -e IASL_PREFIX=/opt/iasl/bin/

RUN = docker run --rm -u $(shell id -u):$(shell id -g) \
	-v $(CURDIR)/edk2:$(WS) -v $(CURDIR):/repro -w $(WS) $(CLANG_MNT) \
	-e WORKSPACE=$(WS) -e CLANG_BIN=$(CLANG_BIN) -e HOME=/tmp $(NASM_ENV) \
	-e SOURCE_DATE_EPOCH=1736499600 $(IMAGE)

.PHONY: image basetools blobs genfv build baseline compare asmdiff fnmatch fetch-clang libobj shell clean

image:
	docker build -t $(IMAGE) .

basetools:
	$(RUN) make -C BaseTools -j$(shell nproc)

# CLEAN=0 keeps Build/ and $(OUT) between runs (per-module builds that share libraries).
CLEAN      ?= 1

# Binary stand-ins for GCE modules without source, taken from the published image (PATCHES.md F4).
blobs:
	python3 -I tools/extract-blobs.py $(TARGET_FD) edk2 >/dev/null

build: basetools blobs
	$(if $(filter 1,$(CLEAN)),rm -rf edk2/Build/OvmfX64)
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && build -q -n $(shell nproc) -t CLANGDWARF -a X64 -b DEBUG \
		-p $(DSC) $(DEFINES) $(if $(MODULE),-m $(MODULE))'
	$(if $(filter 1,$(CLEAN)),rm -rf $(OUT) &&) mkdir -p $(OUT) && cp -a edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64/*.efi $(OUT)/ \
		&& { cp edk2/Build/OvmfX64/DEBUG_CLANGDWARF/FV/OVMF.fd $(OUT)/ 2>/dev/null || true; } \
		&& find edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64 -path '*/DEBUG/*.map' -exec cp {} $(OUT)/ \;

compare:
	python3 -I tools/compare.py $(TARGET_FD) $(OUT)

asmdiff:
	mkdir -p $(OUT)/diff/tgt
	python3 -I tools/extract-modules.py $(TARGET_FD) $(OUT)/diff/tgt $(MOD) >/dev/null
	docker run --rm -u $(shell id -u):$(shell id -g) -v $(CURDIR)/$(OUT):/o $(IMAGE) bash -c '\
		/usr/lib/llvm-20/bin/llvm-objdump -d --no-show-raw-insn /o/diff/tgt/$(MOD).efi > /o/diff/$(MOD).tgt.s && \
		/usr/lib/llvm-20/bin/llvm-objdump -d --no-show-raw-insn /o/$(MOD).efi > /o/diff/$(MOD).built.s'
	python3 -I tools/asmdiff.py $(OUT)/diff/$(MOD).tgt.s $(OUT)/diff/$(MOD).built.s > $(OUT)/diff/$(MOD).diff
	head -1 $(OUT)/diff/$(MOD).diff

fnmatch: asmdiff
	python3 -I tools/funcmatch.py $(OUT)/diff/$(MOD).tgt.s $(OUT)/diff/$(MOD).built.s $(OUT)/$(MOD).map > $(OUT)/diff/$(MOD).fn
	tail -1 $(OUT)/diff/$(MOD).fn

fetch-clang:
	test -n "$(SNAP)"
	test -d toolchains/$(SNAP) || { mkdir -p toolchains/$(SNAP).tmp && \
		curl -sSf $(CHROMIUM_CLANG)/$(SNAP).tar.xz | tar -xJ -C toolchains/$(SNAP).tmp && \
		mv toolchains/$(SNAP).tmp toolchains/$(SNAP); }
	ls toolchains/$(SNAP)/bin

libobj:
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && \
		cd Build/OvmfX64/DEBUG_CLANGDWARF/X64/$(LIB) && make -s -f GNUmakefile tbuild >/dev/null && \
		/usr/lib/llvm-20/bin/llvm-objdump -d --no-show-raw-insn --disassemble-symbols=$(FUNC) OUTPUT/$(OBJ).obj' | sed -n '/<$(FUNC)>:/,$$p'

# Exact-image baseline (see header). The blob list is the remaining from-source work.
baseline: build
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && python3 -I /repro/tools/baseline-build.py \
		/repro/$(TARGET_FD) /repro/$(OUT)/OVMF.fd Build/OvmfX64/DEBUG_CLANGDWARF/X64 /repro/$(OUT)/baseline-blobs.txt -- \
		-q -n $(shell nproc) -t CLANGDWARF -a X64 -b DEBUG -p $(DSC) $(DEFINES) --no-genfds-multi-thread fds'
	cp edk2/Build/OvmfX64/DEBUG_CLANGDWARF/FV/OVMF.fd $(OUT)/OVMF-baseline.fd
	python3 -I tools/hashcheck.py $(TARGET_FD) $(OUT)/OVMF-baseline.fd $(OUT)/baseline-blobs.txt

# GenFv on arbitrary inputs (used by tools/fvreassemble.py)
genfv:
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && GenFv $(GENFV_ARGS)'

shell:
	docker run -it --rm -u $(shell id -u):$(shell id -g) -v $(CURDIR)/edk2:$(WS) -v $(CURDIR):/repro -w $(WS) \
		$(CLANG_MNT) -e WORKSPACE=$(WS) -e CLANG_BIN=$(CLANG_BIN) -e HOME=/tmp $(IMAGE) bash

clean:
	rm -rf edk2/Build out
