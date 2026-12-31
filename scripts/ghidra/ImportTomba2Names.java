// Names the functions and data of Tomba! 2 (US retail, SCUS-94454) from tomba2_names.tsv.
// Only default names (FUN_..., DAT_...) are replaced. Names that were set by hand are kept,
// and a different name in the file is printed to the console. The last column of a line is a wrong
// name from an earlier version of the file, which is replaced too. So are names this script gave
// while the routine's purpose was unknown, such as f_UpdateObject13Actor, and the library labels that
// name an object file and an offset, such as INTR_OBJ_26C.
// A function that Ghidra split in two is joined again first. NotCode_ marks data taken for a function.
// Script arguments (optional): path of the .tsv, which is otherwise expected next to this script.
// Sources: Tomba2Edit (SiergiejW, Tomba Club) and 2Tombi2Decomp (afsenovilla).
//@category Tomba2
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;
import java.util.TreeMap;
import java.util.regex.Pattern;

import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSpace;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.Symbol;

public class ImportTomba2Names extends GhidraScript {

    private static final Pattern PARTIAL =
            Pattern.compile("f_.*(Object[0-9]|State[0-9]|_80[0-9A-F]{6}$).*|f_RunScriptStep"
                    + "|f_LoadAreaExtraDataWorker|f_ClearDmaCallbacks|f_DrawTownCreatureModelPrimitives"
                    + "|f_UpdateInteriorRoomState1|f_UpdatePipeAreaInteriorSceneryAssemblyState1"
                    + "|f_UpdateDonglinInteriorEnvironmentState1");

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File file = args.length > 0 ? new File(args[0])
                : new File(getSourceFile().getParentFile().getAbsolutePath(), "tomba2_names.tsv");
        if (!file.isFile()) {
            file = askFile("tomba2_names.tsv", "Import");
        }
        int joined = joinSplitFunctions();
        List<String> lines = Files.readAllLines(file.toPath(), StandardCharsets.UTF_8);
        int labels = 0, renamed = 0, created = 0, same = 0, different = 0, missing = 0;
        TreeMap<Long, List<String>> areaNames = new TreeMap<>();
        TreeMap<String, Integer> skipped = new TreeMap<>();
        for (String line : lines) {
            monitor.checkCancelled();
            String[] row = line.split("\t");
            if (row.length < 4) {
                continue;
            }
            if (row[2].equals("area")) {
                areaNames.computeIfAbsent(Long.parseLong(row[1], 16), k -> new ArrayList<>()).add(row[0] + " " + row[3]);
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
                else if (row.length > 5 && symbol.getName().equals(row[5])) {
                    symbol.setName(name, SourceType.IMPORTED);
                    renamed++;
                }
                else {
                    different++;
                    println("Kept " + symbol.getName() + " at " + at + ", file: " + name);
                }
                continue;
            }
            Function function = getFunctionAt(at);
            if (function == null && name.startsWith("NotCode_")) {
                continue;
            }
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
                    || function.getName().matches("[A-Z0-9_]+_OBJ_[0-9A-F]+")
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
        // An address has one label, so what each area uses the variable for goes into a comment.
        for (var entry : areaNames.entrySet()) {
            Address at = address("MAIN", entry.getKey());
            String comment = at == null ? null : getEOLComment(at);
            if (at != null && (comment == null || comment.startsWith("By area: "))) {
                setEOLComment(at, "By area: " + String.join(", ", entry.getValue()));
            }
        }
        println("Renamed " + renamed + ", labels added " + labels + ", already named " + same + ", kept " + different
                + ", functions created " + created + ", no function " + missing
                + ", split functions joined " + joined);
        if (!skipped.isEmpty()) {
            println("Images that are not in this program: " + skipped);
        }
    }

    /**
     * Joins an unnamed function to the one before it when no function calls it and the code before it
     * runs on into it. Returns the number of functions joined.
     */
    private int joinSplitFunctions() throws Exception {
        List<Address> unnamed = new ArrayList<>();
        for (Function function : currentProgram.getFunctionManager().getFunctions(true)) {
            if (function.getSymbol().getSource() == SourceType.DEFAULT
                    && (function.getEntryPoint().getAddressSpace().isOverlaySpace()
                            || function.getEntryPoint().getOffset() < 0x80100000L)
                    && getInstructionAt(function.getEntryPoint()) != null) {
                unnamed.add(function.getEntryPoint());
            }
        }
        int joined = 0;
        for (Address entry : unnamed) {
            monitor.checkCancelled();
            Function before = getFunctionBefore(entry);
            if (before == null || !before.getEntryPoint().getAddressSpace().equals(entry.getAddressSpace())
                    || isCalled(entry)) {
                continue;
            }
            removeFunctionAt(entry);
            CreateFunctionCmd.fixupFunctionBody(currentProgram, before, monitor);
            if (before.getBody().contains(entry)) {
                joined++;
            }
            else {
                createFunction(entry, null);
            }
        }
        return joined;
    }

    private boolean isCalled(Address entry) {
        for (Reference reference : getReferencesTo(entry)) {
            if (reference.getReferenceType().isCall() && getFunctionContaining(reference.getFromAddress()) != null) {
                return true;
            }
        }
        return false;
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
