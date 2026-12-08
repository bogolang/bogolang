"""Make the VS Code extension file from editors/vscode (DESIGN.md 60.4, 89.9), on the build machine.

    python tools/make_vsix.py OUT_FOLDER

It needs Node and two downloads from the public npm registry: the language client package of
the extension with what it brings (`npm ci --omit=dev`, the exact versions of package-lock.json),
and Microsoft's packing tool, vsce (through npx). Both go into a working copy inside OUT_FOLDER,
never into the repository. OUT_FOLDER must be a plain folder: under the temporary folder of a
PC vsce was seen to pack an empty file with no error (DESIGN.md 61.1). So the file is read back
here before it is trusted.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "editors" / "vscode"


def packages_inside(names: set[str]) -> dict[str, str]:
    """Each package folder in the file (extension/node_modules/NAME/package.json), by name: the path of its package.json."""
    pkg = r"(?:@[^/]+/)?[^/]+"
    found: dict[str, str] = {}
    for n in names:
        m = re.fullmatch(rf"extension/(?:node_modules/{pkg}/)*node_modules/({pkg})/package\.json", n)
        if m:
            found[m[1]] = n
    return found


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    out = Path(sys.argv[1]).resolve()
    npx = shutil.which("npx")
    npm = shutil.which("npm")
    if npx is None or npm is None:
        print("npm and npx were not found: install Node on the build machine.")
        return 2
    package = json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((SOURCE / "package-lock.json").read_text(encoding="utf-8"))
    work = out / "vsix-src"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(SOURCE, work, ignore=shutil.ignore_patterns("node_modules", "*.vsix"), dirs_exist_ok=True)  # a folder still held by another program is written over
    if subprocess.run([npm, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=work).returncode != 0:
        print("npm ci did not install the packages of package-lock.json.")
        return 1
    target = out / f"bogolang-{package['version']}.vsix"
    target.unlink(missing_ok=True)
    done = subprocess.run([npx, "--yes", "@vscode/vsce", "package", "--out", str(target)], cwd=work)
    if done.returncode != 0 or not target.is_file():
        print("vsce did not make the file.")
        return 1
    with zipfile.ZipFile(target) as z:
        inside = set(z.namelist())
        packages = packages_inside(inside)
        versions = {name: json.loads(z.read(p))["version"] for name, p in packages.items()}
    # every file package.json names, by the names vsce gives them inside
    wanted = {"extension/package.json", "extension/icon.png", "extension/icon.svg", "extension/extension.js", "extension/lib.js",
              "extension/language-configuration.json", "extension/snippets/bogo.json",
              "extension/syntaxes/bogo.tmLanguage.json", "extension/syntaxes/bogo.injection.tmLanguage.json",
              "extension/node_modules/vscode-languageclient/node.js"}  # what extension.js requires
    missing = sorted(wanted - inside)
    # every package of package-lock.json, at its locked version, and nothing else
    locked = {k.split("node_modules/")[-1]: v["version"] for k, v in lock["packages"].items() if k}
    wrong = sorted(f"{name} {version}" for name, version in locked.items() if versions.get(name) != version)
    extra = sorted(set(versions) - set(locked))
    if missing or wrong or extra:
        if missing:
            print(f"The file {target} lacks: {', '.join(missing)}. Use a plain folder, not one under the temporary folder.")
        if wrong:
            print(f"Packages of package-lock.json missing or at another version in the file: {', '.join(wrong)}")
        if extra:
            print(f"Packages in the file that package-lock.json does not name: {', '.join(extra)}")
        return 1
    shutil.rmtree(work, ignore_errors=True)
    print(f"made: {target} ({len(inside)} entries, {target.stat().st_size} bytes)")
    print(f"{len(versions)} packages inside: " + ", ".join(f"{n} {versions[n]}" for n in sorted(versions)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
