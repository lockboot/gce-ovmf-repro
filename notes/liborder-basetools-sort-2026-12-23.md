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
