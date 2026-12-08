"""Write the file SHA256SUMS of a release, and sign its installers (DESIGN.md 60.5, 89.11).

    python tools/make_release.py FOLDER              the sums only: the release is not signed
    python tools/make_release.py --sign FOLDER       a NAME.sig for each installer, then the sums
    python tools/make_release.py --new-key [--replace]
    python tools/make_release.py --export-key FILE
    python tools/make_release.py --import-key FILE [--replace]

FOLDER holds what a release publishes: the two installers and the source of binutils. The file
SHA256SUMS is written there, one line for each file, in the form `sha256sum -c` reads.
`bogo upgrade` and the PyPI starter read the installers from it.

The signing key lives in the protected store of the system (service bogolang-release, name
signing-key). --new-key makes it and prints only its public half. --export-key writes it to a
file, for the offline copy the owner keeps. --import-key puts that copy back into the store,
for a new PC or a lost store, and prints only its public half. --new-key and --import-key
refuse when a key is stored already, unless --replace is given. The three run only at a keyboard.
"""
from __future__ import annotations

import base64
import hashlib
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

try:
    from bogolang import project, upgrade
except ModuleNotFoundError:  # another Python than the one of the development environment
    sys.exit("Run this tool with the Python of the development environment, which holds Bogolang:\n"
             "  .venv\\Scripts\\python.exe tools\\make_release.py ...   (Windows)\n"
             "  .venv/bin/python tools/make_release.py ...            (Linux)")

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

INSTALLER = re.compile(r"^bogolang-\d+\.\d+\.\d+-(windows-x64\.exe|linux-x64\.run)$")
SERVICE = "bogolang-release"
KEY_NAME = "signing-key"


class ReleaseError(RuntimeError):
    """The release could not be made. The message says why."""


def _sha256(file: Path) -> str:
    h = hashlib.sha256()
    with open(file, "rb") as data:
        while block := data.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def write_sums(folder: Path) -> list[str]:
    """Write SHA256SUMS over every file of the folder but itself. The names of the installers."""
    files = sorted(f for f in folder.iterdir() if f.is_file() and f.name != upgrade.SUMS)
    lines = [f"{_sha256(f)}  {f.name}" for f in files]
    (folder / upgrade.SUMS).write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    print(f"written: {folder / upgrade.SUMS} ({len(files)} files, {len([f for f in files if INSTALLER.match(f.name)])} installers)")
    return [f.name for f in files if INSTALLER.match(f.name)]


def public_of(key: Ed25519PrivateKey) -> bytes:
    """The 32 raw bytes of the public half of key."""
    from cryptography.hazmat.primitives import serialization

    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def sig_line(key: Ed25519PrivateKey, digest: str, name: str) -> str:
    """The line of NAME.sig for the installer NAME with the sum digest."""
    signature = key.sign(upgrade.signed_text(digest, name))
    return f"ed25519 {upgrade.key_id(public_of(key))} {base64.b64encode(signature).decode('ascii')}\n"


def sign(folder: Path, key: Ed25519PrivateKey, keys: dict[str, str] | None = None) -> list[Path]:
    """Write NAME.sig for each installer of folder, then SHA256SUMS over every file, the .sig files
    included. Then verify each .sig against the lines of SHA256SUMS with keys (default:
    upgrade.KEYS). ReleaseError when one does not verify: the .sig files and SHA256SUMS just
    written are removed. The key is never printed or written."""
    names = sorted(f.name for f in folder.iterdir() if f.is_file() and INSTALLER.match(f.name))
    if not names:
        raise ReleaseError(f"There is no installer in {folder}.")
    sigs = []
    for name in names:
        sig = folder / f"{name}.sig"
        sig.write_text(sig_line(key, _sha256(folder / name), name), encoding="ascii", newline="\n")
        sigs.append(sig)
    write_sums(folder)
    listed = {}
    for line in (folder / upgrade.SUMS).read_text(encoding="ascii").splitlines():
        digest, _, name = line.partition("  ")
        listed[name] = digest
    bad = [s.name for s in sigs
           if not upgrade.verify(upgrade.signed_text(listed[s.name[:-4]], s.name[:-4]), s.read_bytes(), keys)]
    if bad:
        for s in sigs:
            s.unlink(missing_ok=True)
        (folder / upgrade.SUMS).unlink(missing_ok=True)
        raise ReleaseError(f"{', '.join(bad)} does not verify: the public key of the signing key "
                           f"({upgrade.key_id(public_of(key))}) is not in KEYS of bogolang/upgrade.py. "
                           "The .sig files and SHA256SUMS were removed.")
    return sigs


# --- the key in the protected store ----------------------------------------------------------------

def _keyring() -> Any:
    import keyring

    return keyring


def stored_key() -> Ed25519PrivateKey:
    """The signing key from the protected store. ReleaseError when none is stored."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    text = _keyring().get_password(SERVICE, KEY_NAME)
    if not text:
        raise ReleaseError(f"No signing key is stored (service {SERVICE}, name {KEY_NAME}). Make one with --new-key.")
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(text))


def _private_raw(key: Ed25519PrivateKey) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())


def new_key(replace: bool) -> int:
    """Make a key, store its private half, print only its public half."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    store = _keyring()
    if store.get_password(SERVICE, KEY_NAME) and not replace:
        raise ReleaseError("A signing key is already stored. Give --replace too to make a new one in its place.")
    key = Ed25519PrivateKey.generate()
    store.set_password(SERVICE, KEY_NAME, base64.b64encode(_private_raw(key)).decode("ascii"))
    _print_public(key, "A new signing key is stored.")
    return 0


def import_key(file: Path, replace: bool) -> int:
    """Put back a key written by --export-key: read it from file, store it, print only its public
    half. The file is not changed. Nothing of it is shown when it is not a key of the right kind."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    try:
        data = file.read_bytes()
    except OSError:
        raise ReleaseError(f"{file} could not be read.") from None
    try:
        key = serialization.load_pem_private_key(data, password=None)
    except Exception:  # cryptography raises several kinds for a file that is not a key; none may show the file
        key = None
    if not isinstance(key, Ed25519PrivateKey):
        raise ReleaseError(f"{file} is not an Ed25519 private key in PEM without a password, as --export-key writes it.")
    store = _keyring()
    if store.get_password(SERVICE, KEY_NAME) and not replace:
        raise ReleaseError("A signing key is already stored. Give --replace too to put this one in its place.")
    store.set_password(SERVICE, KEY_NAME, base64.b64encode(_private_raw(key)).decode("ascii"))
    _print_public(key, "The signing key is stored.")
    return 0


def _print_public(key: Ed25519PrivateKey, said: str) -> None:
    """Print the KEYID and the line for KEYS. Only the public half."""
    public = public_of(key)
    print(f"{said} Its KEYID is {upgrade.key_id(public)}.")
    print("Write this line into KEYS in bogolang/upgrade.py:")
    print(f'    "{upgrade.key_id(public)}": "{base64.b64encode(public).decode("ascii")}",')


def refused_place(file: Path) -> str:
    """Why the private key may not be written to file, or "": not inside a git repository, not
    inside the folder of Bogolang (its source, its package, its installation, its home)."""
    where = file.resolve()
    if any((d / ".git").exists() for d in where.parents):
        return f"{file} is inside a git repository."
    folders = [Path(__file__).resolve().parent.parent, Path(upgrade.__file__).resolve().parent, project.home().resolve()]
    installed = project.install_dir()
    if installed is not None:
        folders.append(installed.resolve())
    if any(where.is_relative_to(d) for d in folders):
        return f"{file} is inside the folder of Bogolang."
    return ""


def export_key(file: Path, key: Ed25519PrivateKey) -> None:
    """Write key to file as PEM (PKCS 8, no password), for the owner's offline copy. The file must not exist."""
    from cryptography.hazmat.primitives import serialization

    why = refused_place(file)
    if why:
        raise ReleaseError(f"{why} The key is not written there.")
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    try:
        with open(file, "xb") as f:  # never over another file
            f.write(pem)
    except FileExistsError:
        raise ReleaseError(f"{file} exists already. The key is not written over it.") from None


def _is_console() -> bool:
    """True when the standard input is a real terminal. On Windows isatty() is also True for the
    null device, so a console is told apart by GetConsoleMode. A closed or missing input is not one."""
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
        if sys.platform == "win32":
            import ctypes
            import msvcrt

            mode = ctypes.c_uint32()
            return bool(ctypes.windll.kernel32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(mode)))
        return True
    except (OSError, ValueError):
        return False


def _at_keyboard(what: str) -> None:
    """Refuse an owner command when no one types at a terminal. It comes before the store is reached."""
    if not _is_console():
        raise ReleaseError(f"{what} runs only at the owner's keyboard: the standard input is not a terminal.")


def main(argv: list[str]) -> int:
    try:
        if argv[:1] in (["--sign"], ["--export-key"], ["--import-key"]) and len([a for a in argv[1:] if a != "--replace"]) > 1:
            raise ReleaseError("One path is expected. A path with spaces is written in quotes.")
        if argv[:1] == ["--new-key"] and argv[1:] in ([], ["--replace"]):
            _at_keyboard("--new-key")
            return new_key(replace=bool(argv[1:]))
        if argv[:1] == ["--import-key"] and len(argv) in (2, 3) and argv[2:] in ([], ["--replace"]):
            _at_keyboard("--import-key")
            return import_key(Path(argv[1]), replace=len(argv) == 3)
        if len(argv) == 2 and argv[0] == "--export-key":
            _at_keyboard("--export-key")
            file = Path(argv[1])
            why = refused_place(file)
            if why:
                raise ReleaseError(f"{why} The key is not written there.")
            print("This writes the private signing key to a file. Type the word export to go on: ", end="", flush=True)
            if input().strip() != "export":
                print("Nothing was written.")
                return 1
            export_key(file, stored_key())
            print(f"written: {file}. Keep it offline, away from this PC.")
            return 0
        signing = argv[:1] == ["--sign"]
        rest = argv[1:] if signing else argv
        if len(rest) != 1 or not Path(rest[0]).is_dir():
            print(__doc__)
            return 2
        folder = Path(rest[0])
        if signing:
            sigs = sign(folder, stored_key())
            print(f"signed: {len(sigs)} installers, each verified with KEYS")
            installers = [s.name[:-4] for s in sigs]
        else:
            installers = write_sums(folder)
            print("This release is not signed: bogo upgrade 0.2.0 and later refuses it. Sign with --sign.")
    except ReleaseError as e:
        print(e, file=sys.stderr)
        return 1
    for kind in ("windows-x64.exe", "linux-x64.run"):
        if not any(n.endswith(kind) for n in installers):
            print(f"warning: no installer for {kind} in this folder")
    if not any("binutils" in f.name for f in folder.iterdir()):
        print("warning: no source of binutils in this folder; the Linux installer carries objdump, and its licence asks for the source")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
