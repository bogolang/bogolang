"""Write docs/reference.md from the code (DESIGN.md 60.3). Run it after a built-in name changes:

    python tools/make_reference.py

tests/test_docs.py fails when the page is older than the code.
"""
from pathlib import Path

from bogolang import docs

page = Path(__file__).resolve().parent.parent / "docs" / "reference.md"
page.parent.mkdir(exist_ok=True)
page.write_text(docs.reference(), encoding="utf-8", newline="\n")
print(f"written: {page} ({len(docs.names())} names)")
