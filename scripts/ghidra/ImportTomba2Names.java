// Names the functions and data of Tomba! 2 (US retail, SCUS-94454) from tomba2_names.tsv.
// Only default names (FUN_..., DAT_...) are replaced. Names that were set by hand are kept,
// and a different name in the file is printed to the console. The last column of a line is a wrong
// name from an earlier version of the file, which is replaced too. So are names this script gave
// while the routine's purpose was unknown, such as f_UpdateObject13Actor.
// Script arguments (optional): path of the .tsv, which is otherwise expected next to this script.
// Sources: Tomba2Edit (SiergiejW, Tomba Club) and 2Tombi2Decomp (afsenovilla).
//@category Tomba2
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.List;
import java.util.TreeMap;
import java.util.regex.Pattern;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSpace;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.Symbol;

public class ImportTomba2Names extends GhidraScript {

    private static final Pattern PARTIAL =
            Pattern.compile("f_.*(Object[0-9]|State[0-9]|(Part|Step|Actor)_80[0-9A-F]{6}$).*");

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File file = args.length > 0 ? new File(args[0])
                : new File(getSourceFile().getParentFile().getAbsolutePath(), "tomba2_names.tsv");
        if (!file.isFile()) {
            file = askFile("tomba2_names.tsv", "Import");
        }
        List<String> lines = Files.readAllLines(file.toPath(), StandardCharsets.UTF_8);
        int labels = 0, renamed = 0, created = 0, same = 0, different = 0, missing = 0;
        TreeMap<String, Integer> skipped = new TreeMap<>();
        for (String line : lines) {
            monitor.checkCancelled();
            String[] row = line.split("\t");
            if (row.length < 4) {
                continue;
            }
            Address at = address(row[0], Long.parseLong(row[1], 16));
            if (at == null) {
                skipped.merge(row[0], 1, Integer::sum);
                continue;
            }
            String name = row[3];
            if (row[2].equals("data")) {
                Symbol symbol = getSymbolAt(at);
                if (symbol == null || symbol.getSource() == SourceType.DEFAULT) {
                    createLabel(at, name, true, SourceType.IMPORTED);
                    labels++;
                }
                else if (symbol.getName().equals(name)) {
                    same++;
                }
                else {
                    different++;
                    println("Kept " + symbol.getName() + " at " + at + ", file: " + name);
                }
                continue;
            }
            Function function = getFunctionAt(at);
            if (function == null && getUndefinedDataAt(at) != null) {
                disassemble(at);
            }
            if (function == null && getFunctionContaining(at) == null && getInstructionAt(at) != null) {
                function = createFunction(at, null);
                if (function != null) {
                    created++;
                }
            }
            if (function == null) {
                missing++;
                println("No function at " + at + ": " + name);
            }
            else if (function.getName().equals(name)) {
                same++;
            }
            else if (function.getSymbol().getSource() == SourceType.DEFAULT
                    || function.getName().startsWith("FUN_")
                    || row.length > 5 && function.getName().equals(row[5])
                    || function.getSymbol().getSource() == SourceType.IMPORTED
                            && PARTIAL.matcher(function.getName()).matches()) {
                function.setName(name, SourceType.IMPORTED);
                renamed++;
            }
            else {
                different++;
                println("Kept " + function.getName() + " at " + at + ", file: " + name);
            }
        }
        println("Renamed " + renamed + ", labels added " + labels + ", already named " + same + ", kept " + different
                + ", functions created " + created + ", no function " + missing);
        if (!skipped.isEmpty()) {
            println("Images that are not in this program: " + skipped);
        }
    }

    /** MAIN is in the default address space, and each overlay in a space with its own name. */
    private Address address(String image, long offset) {
        AddressSpace space = image.equals("MAIN") ? currentProgram.getAddressFactory().getDefaultAddressSpace()
                : currentProgram.getAddressFactory().getAddressSpace(image);
        if (space == null) {
            return null;
        }
        Address at = space.getAddress(offset);
        return currentProgram.getMemory().contains(at) ? at : null;
    }
}
