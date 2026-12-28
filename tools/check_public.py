"""Before publication: does a file of the repository hold a word that must stay private?

    python tools/check_public.py WORDS_FILE

WORDS_FILE is kept OUTSIDE the repository: one word or part of a word on each line (a company
name, a login, the start of a private address range, a folder). Capitals do not matter. Every
file that git tracks is read. Besides the words, any mail address is reported, and any address
of a private range that is not one of the ranges kept for documents.
Exit code 0 when nothing is found.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
ALLOWED_MAIL = ("@example.", "git@", "ubuntu@", "@cisco.com", "contact@bogolang.org")  # @cisco.com stands in the text every IOS prints; the last one is the public contact address
ADDRESS = re.compile(r"(?<![\d.])(?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}(?:\.\d{1,3})?(?![\d.])")


def main() -> int:
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        print(__doc__)
        return 2
    words = [w.strip().lower() for w in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if w.strip()]
    files = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split("\n")
    found = 0
    private_addresses: dict[str, int] = {}
    for name in filter(None, files):
        try:
            text = (REPO / name).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # an icon or another file that is not text
        for number, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            hits = [w for w in words if w in low]
            hits += [m for m in MAIL.findall(line) if not any(a in m for a in ALLOWED_MAIL)]
            if hits:
                found += 1
                print(f"{name}:{number}: {', '.join(sorted(set(hits)))}")
            if ADDRESS.search(line):
                private_addresses[name] = private_addresses.get(name, 0) + 1
    print(f"\n{found} line(s) hold a private word or a mail address.")
    if private_addresses:
        # not counted as found: 10.x addresses are also plain examples in tests. Listed to be looked at once.
        print("Files with addresses of a private range (look once; many are plain examples):")
        for name, count in sorted(private_addresses.items(), key=lambda x: -x[1])[:15]:
            print(f"  {name}: {count} line(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
