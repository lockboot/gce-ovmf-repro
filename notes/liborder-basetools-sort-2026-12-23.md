# BaseTools library-sort (liborder) hypothesis log — cracking the ~14-module wall

Goal: find what orders constructor-less NULL libraries in a module's `.text`, so the
~14 modules blocked only by link order (PeiCore-389, GSetup, the SEV cluster) can be
flipped to byte-identical. Oracle = PeiCore's three null libs:
our `.lst` order 25 `BasePerformanceLibNull`, 26 `OemHookStatusCodeLibNull`,
27 `BasePeCoffExtraActionLibNull`; the image wants `PeCoffExtraActionLibNull` BEFORE
`BasePerformanceLibNull` (genorder target). See [[sev-cluster-liborder-wall]].

## The sort (BaseTools/Source/Python/Workspace/WorkspaceCommon.py GetModuleLibInstances)
- Kahn topological sort; final `SortedLibraryList.reverse()` (line 255).
- NULL libs injected first (lines 103-111) from `Platform.LibraryClasses.GetKeys()`
  (DSC order) and module overrides.
- Normal libs discovered by DFS: `LibraryConsumerList` LIFO stack, iterating
  `M.LibraryClasses` (InfBuildData.LibraryClasses = OrderedDict in INF source order).
- `LibraryInstance` (OrderedDict) insertion order = discovery order; feeds `LibraryList`,
  the initial `Q` (no-incoming nodes, line 189-190), and the `for Item in LibraryList`
  edge-removal loops. `Q.insert(0,...)` + `Q.pop()` (from end).

## Ruled out
- **Per-module INF [LibraryClasses] order** — NO EFFECT. Moved PerformanceLib in
  PeiMain.inf (pos 6 -> after PeCoffLib), `make genmake`, `.lst` order unchanged
  (25/26/27). (PeCoffExtraAction/OemHook aren't INF-listed anyway; transitive.)

## Ruled out (continued, all empirical on the PeiCore 3-lib oracle)
- **PYTHONHASHSEED** — NO EFFECT. `make genmake` with seeds 0/1/2/7 all give
  Perf(25)/OemHook(26)/ExtraAction(27). So no hash-ordered set/dict iteration feeds the
  order (InfBuildData.LibraryClasses is an OrderedDict; the Kahn queues are lists). Not a
  Python-version/hash-randomisation artifact.
- **DSC [LibraryClasses] line order** — NO EFFECT. Our `.lst` order happens to match the
  DSC line order (PerformanceLib@182 < OemHookStatusCodeLib@204 < PeCoffExtraActionLib@242)
  but that is COINCIDENCE: moved the BasePeCoffExtraActionLibNull resolution line above the
  BasePerformanceLibNull line in OvmfPkgX64.dsc, re-ran genmake, order unchanged. Reverted.
- **Forcing a constructor** on any of the three (liborder.py --ctor BasePerformanceLibNull /
  OemHookStatusCodeLibNull / BasePeCoffExtraActionLibNull) — does NOT change their relative
  order. (A ctor only changes a lib's own topo handling, not these leaves' tiebreak here.)

## Conclusion (lane4)
No editable source-level lever moves these libraries. The order (Perf, OemHook, ExtraAction)
is a deterministic product of BaseTools' Kahn sort (GetModuleLibInstances: Q.insert(0)/pop +
final reverse) operating on the module's dependency GRAPH, which is identical to the image's
as far as our INFs express it. `tools/liborder.py` reproduces our order exactly offline and
is the fast oracle. The only things that WOULD change it are a different dependency graph
(GCE's library INFs declaring different [LibraryClasses] edges — a --edge hypothesis, but an
unconstrained search without GCE's actual INFs) or a Google-local BaseTools sort patch
(unverifiable). Both are outside our source. This matches and hardens [[sev-cluster-liborder-wall]]:
the ~14-module liborder residue has no per-module or shared-DSC fix; it needs GCE's BaseTools
or library INFs. Recommend parking PeiCore-389 and GSetup as this wall. liborder.py --edge
remains the only untried avenue, but needs a concrete hypothesis about which GCE lib consumes
which class differently.

## --edge avenue TESTED (lane4, on PvUefiLib.inf -- our reconstruction, #28 in PeiCore)
Hypothesis (lane1-coord): our GooglePkg lib INFs declare edges GCE's don't. PvUefiLib.inf sits
right after the three null libs and G84 gave it a PerformanceLib edge, so test edge variants.
Oracle (liborder.py, offline) on PeiCore's three null libs (baseline order Perf, OemHook, ExtraAction):
- `--drop PvUefiLib:PerformanceLib`  -> OemHook, ExtraAction, ... , Performance (Perf to the end)
- `--edge PvUefiLib:PeCoffExtraActionLib` -> **ExtraAction, Performance, OemHook** (ExtraAction before Perf = genorder target!)
- `--edge PvUefiLib:ReportStatusCodeLib` -> OemHook, Performance, ReportStatusCode, ExtraAction

So edges on our own INF DO move the null libs (the mechanism works). BUT the build does not confirm:
added `PeCoffExtraActionLib` to PvUefiLib.inf [LibraryClasses], full build -> PeiCore ndiff
389 -> **385** only (4 bytes; not a flip), gate unchanged 85/29/5 (no regression, no other module
moved). Reverted.
Why it fails: the image's TRUE order of the four functions, by unique-body target address, is
[stubX, PeCoffLoaderRelocateImageExtraAction, stubY, LogPerformanceMeasurementEnabled] -- i.e. two
SINGLE `xorl %eax,%eax; retq` stubs BRACKETING PeCoffRelocate, then LogPerf last. Our OemHookStatusCodeLibNull
contributes TWO ADJACENT stubs (Initialize, Report); a contiguous-library reorder can never split them
to bracket PeCoffRelocate. So the image's layout implies a different library SET/composition here (two
distinct single-stub null libs, or OemHook not present as our two-function instance), not a mere edge on
PvUefiLib. A single --edge cannot reproduce it.

## Final conclusion (lane4)
No lever in OUR source -- INF order, DSC order, PYTHONHASHSEED, forced constructors, or a single
dependency edge on our GooglePkg INFs -- reproduces the image's library layout for PeiCore. The oracle
shows edges move libraries, but the target order requires a library composition we don't have (interleaved
single stubs). Reproducing it needs GCE's actual library INFs (their PvUefiLib/GooglePkg [LibraryClasses],
and possibly a different OemHook/null-lib set), which we don't have. Recommend the ~14-module liborder
residue (PeiCore-389, GSetup, SEV cluster) be recorded as FINAL wall pending GCE's BaseTools/library INFs.
