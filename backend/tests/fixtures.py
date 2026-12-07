"""Builds real test files in memory (no binary fixtures in the repo)."""

import io
import zipfile

import docx
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def pdf_with_text(pages: list[str]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for text in pages:
        y = 800
        for line in text.split("\n"):
            c.drawString(72, y, line)
            y -= 16
        c.showPage()
    c.save()
    return buf.getvalue()


def pdf_scanned_like(n: int = 1) -> bytes:
    """Pages with only a drawn rectangle — no text layer, like a scan."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for _ in range(n):
        c.rect(100, 100, 300, 300, fill=1)
        c.showPage()
    c.save()
    return buf.getvalue()


def docx_with(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    if table:
        t = d.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def zip_not_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    return buf.getvalue()


FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def scanned_image(
    lines: list[tuple[str, str]],
    *,
    noise: float = 0.0,
    blur: float = 0.0,
    size: int = 40,
    width: int = 2480,
    height: int = 3508,
):
    """A page image like a 300-dpi A4 scan. lines: (text, "rtl"|"ltr")."""
    import random

    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, size)
    y = 250
    for text, direction in lines:
        if direction == "rtl":
            draw.text((width - 200, y), text, font=font, fill=0, anchor="ra", direction="rtl")
        else:
            draw.text((200, y), text, font=font, fill=0)
        y += int(size * 2.2)
    if noise:
        rnd = random.Random(42)  # noqa: S311 - deterministic test noise
        px = img.load()
        for _ in range(int(width * height * noise)):
            x, yy = rnd.randrange(width), rnd.randrange(height)
            px[x, yy] = 0 if px[x, yy] > 128 else 255
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    return img


def scanned_pdf(pages: list[list[tuple[str, str]]], **kw) -> bytes:  # type: ignore[no-untyped-def]
    images = [scanned_image(p, **kw).convert("RGB") for p in pages]
    buf = io.BytesIO()
    images[0].save(buf, format="PDF", save_all=True, append_images=images[1:], resolution=300.0)
    return buf.getvalue()


def image_png(lines: list[tuple[str, str]], **kw) -> bytes:  # type: ignore[no-untyped-def]
    buf = io.BytesIO()
    scanned_image(lines, width=1600, height=900, **kw).save(buf, format="PNG")
    return buf.getvalue()
