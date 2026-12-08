"""Build icon.ico and the PNG files from the two SVG drawings in bogolang/data.
Run from the repository root: python tools/make_icon.py CHROME_EXE WORK_FOLDER. Needs Chrome or Edge and Pillow."""
import subprocess
import sys
from pathlib import Path

from PIL import Image

chrome, work = sys.argv[1], Path(sys.argv[2])
data = Path("bogolang/data").resolve()


def draw(svg: Path) -> Image.Image:
    page = work / (svg.stem + ".html")
    page.write_text('<body style="margin:0;background:transparent">'
                    f'<img src="{svg.as_uri()}" width="1024" height="1024" style="display:block">', encoding="utf-8")
    shot = work / (svg.stem + "-1024.png")
    subprocess.run([chrome, "--headless", "--disable-gpu", "--hide-scrollbars", "--default-background-color=00000000",
                    "--window-size=1024,1024", f"--screenshot={shot}", page.as_uri()],
                   check=True, capture_output=True)
    img = Image.open(shot).convert("RGBA")
    assert img.size == (1024, 1024), img.size
    assert img.getpixel((2, 2))[3] == 0, "the corners must be see-through"
    return img


big, small = draw(data / "icon.svg"), draw(data / "icon-small.svg")


def at(size: int) -> Image.Image:
    return (small if size <= 16 else big).resize((size, size), Image.LANCZOS)


at(256).save(data / "icon-256.png")
at(48).save(data / "icon-48.png")
at(256).save(data / "icon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)],
             append_images=[at(16), at(32), at(48)])
ico = Image.open(data / "icon.ico")
print("sizes in icon.ico:", sorted(ico.info["sizes"]))
# a sheet to look at: each size, enlarged without smoothing, so the real pixels show
sheet = Image.new("RGBA", (16 * 12 + 32 * 6 + 48 * 4 + 256 + 50, 256 + 20), "white")
x = 10
for size, zoom in ((16, 12), (32, 6), (48, 4), (256, 1)):
    ico.size = (size, size)
    ico.load()
    piece = ico.convert("RGBA").resize((size * zoom, size * zoom), Image.NEAREST)
    sheet.paste(piece, (x, 10), piece)
    x += size * zoom + 10
    ico = Image.open(data / "icon.ico")
sheet.save(work / "icon-sheet.png")
