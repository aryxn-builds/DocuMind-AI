"""Fresh synthetic OCR release fixtures with labels written before recognition."""

from dataclasses import dataclass

import pymupdf
from ocr_corpus import HEIGHT, WIDTH, Case, Label, _native_pdf, _scan


@dataclass(frozen=True)
class HeldOut:
    case: Case
    expected_rotation: int | None


# Text, answers and scan recipe are explicit. Numeric codes are intentionally
# different from the original benchmark.
SAMPLES = (
    (
        "Upright",
        0,
        "",
        "Shipping note\nThe north loading dock opens at seven.\nGate number: 2864",
        "north loading dock",
        "Gate number",
        "2864",
    ),
    (
        "Clockwise",
        90,
        "",
        "Equipment check\nThe mechanic approved the water pump.\nService order: 7936",
        "water pump",
        "Service order",
        "7936",
    ),
    (
        "Inverted",
        180,
        "",
        "Kitchen inventory\nThe cook counted the steel containers.\nTray count: 265",
        "steel containers",
        "Tray count",
        "265",
    ),
    (
        "Counterclockwise",
        270,
        "",
        "Garden report\nThe school planted a meadow near the road.\nSeed batch: 1918",
        "planted a meadow",
        "Seed batch",
        "1918",
    ),
    (
        "Footer",
        0,
        "footer",
        "Delivery record\nA courier left the parcel at the east counter.\nTracking code: 7615",
        "east counter",
        "Tracking code",
        "7615",
    ),
    (
        "Header",
        0,
        "header",
        "Workshop booking\nThe wood shop reserved a bench for Monday.\nBooking number: 5139",
        "reserved a bench",
        "Booking number",
        "5139",
    ),
    (
        "Hidden",
        0,
        "hidden",
        "Meeting record\nThe tenants approved a replacement lamp.\nResolution number: 4286",
        "replacement lamp",
        "Resolution number",
        "4286",
    ),
)


def positive_cases():
    for name, rotation, overlay, body, term, field, value in SAMPLES:
        if overlay == "footer":
            body += "\nPage 1"
        if overlay == "header":
            body = "Operations\n" + body
        label = Label(1, True, body, (term,), ((field, value),), (term,))
        visible = body.removeprefix("Operations\n").removesuffix("\nPage 1")
        native = _native_pdf((Label(1, False, visible, (), (), ()),), "", False)
        with pymupdf.open(stream=native) as source, pymupdf.open() as output:
            pix = source[0].get_pixmap(dpi=200, colorspace=pymupdf.csRGB)
            width, height = (HEIGHT, WIDTH) if rotation in (90, 270) else (WIDTH, HEIGHT)
            page = output.new_page(width=width, height=height)
            page.insert_image(page.rect, pixmap=pix, rotate=rotation)
            if overlay == "footer":
                page.insert_text((38, height - 35), "Page 1", fontsize=10)
            if overlay == "header":
                page.insert_text((37, 17), "Operations", fontsize=10)
            if overlay == "hidden":
                page.insert_text(
                    (40, 600), "qzxwr ghlwk ztcrv fbdhs xykrp " * 3, fontsize=7, render_mode=3
                )
            yield HeldOut(
                Case(
                    name,
                    "Held-out",
                    overlay or "rotated",
                    (label,),
                    output.tobytes(no_new_id=True, deflate=True),
                    native,
                ),
                (-rotation) % 360,
            )


def native_cases():
    with pymupdf.open() as native:
        page = native.new_page(width=WIDTH, height=HEIGHT)
        page.insert_text((50, 580), "Approved", fontsize=13)
        yield "short_plain", native.tobytes(no_new_id=True)
        page = native.new_page(width=WIDTH, height=HEIGHT)
        with pymupdf.open() as background:
            bg = background.new_page(width=WIDTH, height=HEIGHT)
            bg.draw_circle((WIDTH / 2, HEIGHT / 2), 100, fill=(0.85, 0.9, 0.9))
            image, _ = _scan(bg, "clean", 0)
        page.insert_image(page.rect, stream=image)
        page.insert_text((220, 365), "Certificate", fontsize=18)
        yield "short_with_background", native.tobytes(no_new_id=True)


def unreadable_cases():
    with pymupdf.open() as source, pymupdf.open() as scan:
        page = source.new_page(width=WIDTH, height=HEIGHT)
        # Readable-looking glyphs in a deliberately meaningless pattern.
        page.insert_text((35, 100), "XQZV LTRPK RYZX FZVD QKPX", fontsize=20)
        page.insert_text((35, 145), "QKJX VZNFT PXZLK RZHT 6372", fontsize=20)
        image = page.get_pixmap(dpi=200)
        target = scan.new_page(width=WIDTH, height=HEIGHT)
        target.insert_image(target.rect, pixmap=image)
        yield "nonwords", scan.tobytes(no_new_id=True, deflate=True)
