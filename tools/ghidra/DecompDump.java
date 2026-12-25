// DecompDump.java -- Ghidra headless GhidraScript: decompile the function at a given RVA and write
// its pseudo-C. Args: <rva_hex> <out_path>. Used by tools/ghidradiff.sh.
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileOptions;
import ghidra.app.decompiler.DecompileResults;
import ghidra.program.model.listing.Function;
import ghidra.program.model.address.Address;
import java.io.FileWriter;
import java.io.PrintWriter;

public class DecompDump extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        if (a.length < 2) { println("GHIDRADIFF_FAIL need <rva_hex> <out_path>"); return; }
        long rva = Long.decode(a[0]);
        String out = a[1];
        Address addr = currentProgram.getImageBase().add(rva);
        Function fn = getFunctionAt(addr);
        if (fn == null) {
            // not auto-detected: force-create so the decompiler has a function boundary
            disassemble(addr);
            fn = createFunction(addr, "FN_" + Long.toHexString(rva));
        }
        if (fn == null) { println("GHIDRADIFF_FAIL no function at " + addr); return; }
        DecompInterface di = new DecompInterface();
        di.setOptions(new DecompileOptions());
        if (!di.openProgram(currentProgram)) { println("GHIDRADIFF_FAIL openProgram"); return; }
        DecompileResults r = di.decompileFunction(fn, 180, monitor);
        if (r == null || !r.decompileCompleted() || r.getDecompiledFunction() == null) {
            println("GHIDRADIFF_FAIL decompile: " + (r == null ? "null" : r.getErrorMessage()));
            return;
        }
        try (PrintWriter w = new PrintWriter(new FileWriter(out))) {
            w.print(r.getDecompiledFunction().getC());
        }
        println("GHIDRADIFF_OK wrote " + out + " (fn " + fn.getName() + " @ " + addr + ")");
    }
}
