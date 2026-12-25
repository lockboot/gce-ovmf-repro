# Reproduce GCE's OVMF build (edk2 fork). The edk2 tree (./edk2) is bind-mounted at the exact
# workspace path Google built in, so every embedded path matches the target image.
#
#   make image                      build the toolchain image (with the compiler-sweep toolchains)
#   make image-ci                   the same without the sweep toolchains (enough for build/baseline)
#   make fetch-clang                fetch the pinned LLVM trunk snapshot (default SNAP), checksum-verified
#   make fetch-target               fetch the target image from Google's bucket, checked against SHA256SUMS
#                                   (build and baseline fetch both automatically)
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
# GCE feature set (notes/PATCHES.md B8); GCE_BLOBS=TRUE includes the extracted binary stand-ins (F4).
DEFINES    ?= -D FD_SIZE_2MB -D CSM_ENABLE -D TPM2_ENABLE -D TPM1_ENABLE=FALSE -D CC_MEASUREMENT_ENABLE=TRUE -D NETWORK_ISCSI_ENABLE=FALSE -D GCE_BLOBS=TRUE
MODULE     ?=
# Pinned toolchain (notes/PATCHES.md B5): LLVM trunk, Chromium prebuilt of 2026-07-17 (24-init-211..455 equivalent).
SNAP       ?= clang-llvmorg-24-init-211-g4584a648-1
CHROMIUM_CLANG := https://commondatastorage.googleapis.com/chromium-browser-clang/Linux_x64
# sha256 of the pinned snapshot's tarball; other snapshots (compiler sweeps) are fetched unchecked.
CLANG_SHA256 := $(if $(filter clang-llvmorg-24-init-211-g4584a648-1,$(SNAP)),031f009ad13375a1891ed4d19681c348491527e5832896fb9ec6d14f873f6121)

# Google's public transparency bucket (https, no auth). Objects are named by the SHA-384 the image
# is endorsed under; we name them by role and checksum them against SHA256SUMS.
BUCKET     := https://storage.googleapis.com/gce_tcb_integrity/ovmf_x64_csm
OBJ_gce-ovmf-tdx-624ac419 := 624ac419f063f0d17a261e6ba512174cd174194ffd06e72531dce3514ec7e148aa876331b95dfa20cd4341004b280fb1
OBJ_gce-ovmf-snp-3cf4e1fe := 3cf4e1feb18c4e7eca34e7e7c2fc15579cdb1c79cc3923214b6cbc3dc3c362b86d465386f33204794ed01aba3b34b3b3

ifeq ($(SNAP),)
OUT        := out/clang$(CLANG_VER)
CLANG_BIN  := /usr/lib/llvm-$(CLANG_VER)/bin/
CLANG_MNT  :=
else
OUT        := out/$(SNAP)
CLANG_BIN  := /opt/clang/bin/
CLANG_MNT  := --mount type=bind,src=$(CURDIR)/toolchains/$(SNAP),dst=/opt/clang,readonly
endif

NASM_ENV   := -e NASM_PREFIX=/opt/nasm/bin/ -e IASL_PREFIX=/opt/iasl/bin/

RUN = docker run --rm -u $(shell id -u):$(shell id -g) \
	-v $(CURDIR)/edk2:$(WS) -v $(CURDIR):/repro -w $(WS) $(CLANG_MNT) \
	-e WORKSPACE=$(WS) -e CLANG_BIN=$(CLANG_BIN) -e HOME=/tmp $(NASM_ENV) \
	-e SOURCE_DATE_EPOCH=1736499600 $(IMAGE)

.PHONY: image image-ci basetools blobs patches genfv build genmake baseline verify progress metrics compare asmdiff fnmatch fetch-clang fetch-target libobj shell clean

image:
	docker build -t $(IMAGE) .

image-ci:
	docker build --build-arg SWEEP_TOOLCHAINS=0 -t $(IMAGE) .

fetch-target: $(TARGET_FD)

images/%.fd:
	mkdir -p images
	test -n "$(OBJ_$*)" || { echo "no bucket object known for $*" >&2; exit 1; }
	curl -sSfo $@.tmp $(BUCKET)/$(OBJ_$*).fd
	echo "$$(awk '$$2 == "$@" {print $$1}' SHA256SUMS)  $@.tmp" | sha256sum -c -
	mv $@.tmp $@

basetools: $(if $(SNAP),fetch-clang)
	$(RUN) make -C BaseTools -j$(shell nproc)

# CLEAN=0 keeps Build/ and $(OUT) between runs (per-module builds that share libraries).
CLEAN      ?= 1

# Binary stand-ins for GCE modules without source, taken from the published image (notes/PATCHES.md F4).
blobs: $(TARGET_FD)
	python3 -I tools/extract-blobs.py $(TARGET_FD) edk2 >/dev/null

# GCE dependency patches (notes/PATCHES.md B-rows): the submodule stays pinned at its upstream commit and
# each patch rides on top, applied to the submodule's working tree before the build compiles it.
# Idempotent: a patch that already applies in reverse is skipped. .gitmodules marks the submodule
# ignore=dirty, so the applied patch does not dirty `git -C edk2 status` (resync/merge stay clean).
BORINGSSL := edk2/CryptoPkg/Library/BoringSslLib/boringssl
patches:
	@for p in patches/boringssl/*.patch; do \
		[ -e "$$p" ] || continue; \
		if git -C $(BORINGSSL) apply --reverse --check "$(CURDIR)/$$p" 2>/dev/null; then continue; fi; \
		git -C $(BORINGSSL) apply --check "$(CURDIR)/$$p" && git -C $(BORINGSSL) apply "$(CURDIR)/$$p" \
			&& echo "patches: applied $$p" || { echo "patches: FAILED to apply $$p" >&2; exit 1; }; \
	done

build: basetools blobs patches
	$(if $(filter 1,$(CLEAN)),rm -rf edk2/Build/OvmfX64)
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && build -q -n $(shell nproc) -t CLANGDWARF -a X64 -b DEBUG \
		-p $(DSC) $(DEFINES) $(if $(MODULE),-m $(MODULE))'
	$(if $(filter 1,$(CLEAN)),rm -rf $(OUT) &&) mkdir -p $(OUT) && cp -a edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64/*.efi $(OUT)/ \
		&& { cp edk2/Build/OvmfX64/DEBUG_CLANGDWARF/FV/OVMF.fd $(OUT)/ 2>/dev/null || true; } \
		&& find edk2/Build/OvmfX64/DEBUG_CLANGDWARF/X64 -path '*/DEBUG/*.map' -exec cp {} $(OUT)/ \;

# README progress block: byte-identical / functionally equivalent / remaining (notes/module-status.txt)
progress:
	python3 -I tools/compare.py $(TARGET_FD) $(OUT) > $(OUT)/compare.txt
	python3 -I tools/progress.py $(OUT)/compare.txt --write README.md

# Differing bytes and non-exact functions per non-identical module: notes/metrics.md, history in
# notes/metrics.csv, totals in README.md (tools/metrics.py; about a minute).
metrics:
	python3 -I tools/compare.py $(TARGET_FD) $(OUT) > $(OUT)/compare.txt
	python3 -I tools/metrics.py $(TARGET_FD) $(OUT) $(OUT)/compare.txt --tip $$(git -C edk2 rev-parse --short=10 HEAD) --write
	-python3 -I tools/fddiff.py $(TARGET_FD) $(OUT)/OVMF.fd --headline

# AutoGen + makefile generation only (no compile): writes each module's
# OUTPUT/static_library_files.lst (the real link order) in ~seconds. Oracle for
# tools/genorder.py. CLEAN=1 wipes Build first for a from-scratch order.
genmake: basetools blobs patches
	$(if $(filter 1,$(CLEAN)),rm -rf edk2/Build/OvmfX64)
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && build genmake -q -n $(shell nproc) -t CLANGDWARF -a X64 -b DEBUG \
		-p $(DSC) $(DEFINES)'

compare:
	python3 -I tools/compare.py $(TARGET_FD) $(OUT)

# Build tree the compiler writes to (X64 outputs, FV/Ffs per-copy maps).
BUILDROOT := edk2/Build/OvmfX64/DEBUG_CLANGDWARF

# MOD is a base name (Tcg2Pei) or a compare.py duplicate copy (CpuMpPei@EDADEB9D). copyresolve
# maps either to the built artifact basename and the matching per-copy .map; a copy's target is
# extracted by FFS GUID (extract-module-guid.py) since extract-modules.py overwrites duplicates.
asmdiff:
	@mkdir -p $(OUT)/diff/tgt
	@eval "$$(python3 -I tools/copyresolve.py $(OUT) $(BUILDROOT) '$(MOD)')"; \
	if [ "$$EXTRACT" = guid ]; then \
		python3 -I tools/extract-module-guid.py $(TARGET_FD) $(OUT)/diff/tgt "$$TGTNAME" >/dev/null; \
	else \
		python3 -I tools/extract-modules.py $(TARGET_FD) $(OUT)/diff/tgt $(MOD) >/dev/null; \
	fi; \
	docker run --rm -u $(shell id -u):$(shell id -g) -v $(CURDIR)/$(OUT):/o $(IMAGE) bash -c "\
		llvm-objdump -d --no-show-raw-insn /o/diff/tgt/$$TGTNAME.efi > /o/diff/$$BUILTEFI.tgt.s && \
		llvm-objdump -d --no-show-raw-insn /o/$$BUILTEFI.efi > /o/diff/$$BUILTEFI.built.s"; \
	python3 -I tools/asmdiff.py $(OUT)/diff/$$BUILTEFI.tgt.s $(OUT)/diff/$$BUILTEFI.built.s > $(OUT)/diff/$$BUILTEFI.diff; \
	head -1 $(OUT)/diff/$$BUILTEFI.diff

fnmatch: asmdiff
	@eval "$$(python3 -I tools/copyresolve.py $(OUT) $(BUILDROOT) '$(MOD)')"; \
	python3 -I tools/funcmatch.py $(OUT)/diff/$$BUILTEFI.tgt.s $(OUT)/diff/$$BUILTEFI.built.s "$$MAP" > $(OUT)/diff/$$BUILTEFI.fn; \
	tail -1 $(OUT)/diff/$$BUILTEFI.fn

fetch-clang:
	test -n "$(SNAP)"
	test -d toolchains/$(SNAP)/bin || { mkdir -p toolchains/$(SNAP).tmp && \
		curl -sSfo toolchains/$(SNAP).tar.xz $(CHROMIUM_CLANG)/$(SNAP).tar.xz && \
		{ test -z "$(CLANG_SHA256)" || echo "$(CLANG_SHA256)  toolchains/$(SNAP).tar.xz" | sha256sum -c -; } && \
		tar -xJf toolchains/$(SNAP).tar.xz -C toolchains/$(SNAP).tmp && \
		mv toolchains/$(SNAP).tmp toolchains/$(SNAP); }
	ls toolchains/$(SNAP)/bin

libobj:
	$(RUN) bash -c '. ./edksetup.sh BaseTools >/dev/null && \
		cd Build/OvmfX64/DEBUG_CLANGDWARF/X64/$(LIB) && make -s -f GNUmakefile tbuild >/dev/null && \
		llvm-objdump -d --no-show-raw-insn --disassemble-symbols=$(FUNC) OUTPUT/$(OBJ).obj' | sed -n '/<$(FUNC)>:/,$$p'

# Release gate: the from-source OVMF.fd must be an image Google signed. Fetches the endorsement
# <sha384>.fd.signed for OUR digest from Google's public bucket (no data sent), verifies the RSA-PSS
# signature and the chain to the pinned GCE-cc-tcb-root, and checks the signed digest equals ours.
# Fails (exit 2/3) if our bytes differ from any image Google endorsed. Writes $(OUT)/measurements.json.
# Note: Csm16 (SeaBIOS) is still copied from Google's image by `blobs`; the claim is source + that blob.
verify:
	$(RUN) python3 -I /repro/tools/release-verify.py /repro/$(OUT)/OVMF.fd --fetch --verify-signature \
		--root-cert /repro/tools/trust/GCE-cc-tcb-root_1.crt --require-reproduced --json /repro/$(OUT)/measurements.json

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
