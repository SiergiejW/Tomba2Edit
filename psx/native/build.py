"""Compiles r3000.c and spu.c for this machine: python -m psx.native.build
Windows uses Visual Studio's compiler, elsewhere `cc`."""

import os
import platform
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _vcvars():
    where = os.path.join(
        os.environ.get("ProgramFiles(x86)", ""), "Microsoft Visual Studio", "Installer", "vswhere.exe"
    )
    root = subprocess.run(
        [
            where,
            "-latest",
            "-products",
            "*",
            "-property",
            "installationPath",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not root:
        sys.exit("no Visual Studio C++ compiler found")
    return os.path.join(root, "VC", "Auxiliary", "Build", "vcvarsall.bat")


def build():
    from psx.native import PATH, SPU_PATH

    compile_library("r3000.c", PATH)
    compile_library("spu.c", SPU_PATH)


def compile_library(name, target):
    source = os.path.join(HERE, name)
    if sys.platform == "win32":
        arch = "x64" if platform.architecture()[0] == "64bit" else "x86"
        with tempfile.TemporaryDirectory() as work:
            script = os.path.join(work, "build.bat")
            with open(script, "w") as f:
                f.write(
                    f'@call "{_vcvars()}" {arch} >nul || exit /b 1\n'
                    f'@cl /nologo /O2 /MT /LD /W3 "{source}" /Fe:"{target}" '
                    f'/Fo:"{work}\\\\" /link /IMPLIB:"{work}\\out.lib"\n'
                )
            subprocess.run(["cmd", "/c", script], cwd=work, check=True)
    else:
        subprocess.run(
            ["cc", "-O2", "-shared", "-fPIC", "-fvisibility=hidden", "-o", target, source], check=True
        )
    print("built", target)


if __name__ == "__main__":
    build()
