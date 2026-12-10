"""Deterministic synthetic fixtures and answer keys authored before OCR runs."""

import random
from dataclasses import dataclass
from io import BytesIO

import pymupdf
from PIL import Image, ImageDraw, ImageFilter
from reportlab.pdfgen.canvas import Canvas

WIDTH, HEIGHT = 540, 720

# Project, subject, site, approver, first label/value, second label/value, scan style.
RECORDS = [
    (
        "Alder",
        "Invoice",
        "Falcon Workshop",
        "Nora Finch",
        "Invoice total",
        "4827",
        "Tax amount",
        "193",
        "clean",
    ),
    (
        "Birch",
        "Receipt",
        "Copper Market",
        "Elena Moss",
        "Amount paid",
        "3165",
        "Change due",
        "27",
        "low_resolution",
    ),
    (
        "Cedar",
        "Notes",
        "Harbor Academy",
        "Maya Ellis",
        "Observation count",
        "172",
        "Sample count",
        "48",
        "skewed",
    ),
    (
        "Dogwood",
        "Report",
        "Maple Observatory",
        "Dylan Reed",
        "Output units",
        "6932",
        "Rejected units",
        "59",
        "low_contrast",
    ),
    (
        "Elm",
        "Table",
        "North Foundry",
        "Lena Walsh",
        "Total units",
        "8294",
        "Backorder units",
        "416",
        "clean",
    ),
    (
        "Fir",
        "Invoice",
        "Granite Depot",
        "Iris Hale",
        "Invoice total",
        "7361",
        "Tax amount",
        "327",
        "noisy",
    ),
    (
        "Ginkgo",
        "Receipt",
        "Larch Exchange",
        "Evan Beck",
        "Amount paid",
        "6472",
        "Change due",
        "31",
        "rotated",
    ),
    (
        "Hawthorn",
        "Notes",
        "Willow Laboratory",
        "Amir Stein",
        "Observation count",
        "628",
        "Sample count",
        "72",
        "small_print",
    ),
    (
        "Juniper",
        "Report",
        "Silver Mill",
        "Rhea Hunt",
        "Output units",
        "2695",
        "Rejected units",
        "143",
        "clean",
    ),
    (
        "Linden",
        "Table",
        "Tamarind Pier",
        "Theo Ford",
        "Total units",
        "9473",
        "Backorder units",
        "153",
        "low_resolution",
    ),
    (
        "Magnolia",
        "Invoice",
        "Meadow Press",
        "Asha Cole",
        "Invoice total",
        "5819",
        "Tax amount",
        "238",
        "skewed",
    ),
    (
        "Oak",
        "Receipt",
        "Brook Kiosk",
        "Omar Ross",
        "Amount paid",
        "9753",
        "Change due",
        "89",
        "low_contrast",
    ),
    (
        "Pine",
        "Notes",
        "Quartz Institute",
        "Zara Shaw",
        "Observation count",
        "257",
        "Sample count",
        "38",
        "noisy",
    ),
    (
        "Poplar",
        "Report",
        "Frost Station",
        "Hana Cross",
        "Output units",
        "3597",
        "Rejected units",
        "134",
        "rotated",
    ),
    (
        "Redwood",
        "Table",
        "Spruce Terminal",
        "Eden Gray",
        "Total units",
        "7319",
        "Backorder units",
        "275",
        "small_print",
    ),
    (
        "Rowan",
        "Invoice",
        "Cobalt Annex",
        "Milo Stone",
        "Invoice total",
        "2143",
        "Tax amount",
        "147",
        "clean",
    ),
    (
        "Sequoia",
        "Receipt",
        "Amber Arcade",
        "Nia Lake",
        "Amount paid",
        "6348",
        "Change due",
        "32",
        "low_resolution",
    ),
    (
        "Spruce",
        "Notes",
        "Indigo School",
        "Leah Parks",
        "Observation count",
        "946",
        "Sample count",
        "53",
        "skewed",
    ),
    (
        "Sycamore",
        "Report",
        "Coral Office",
        "Ivan Nash",
        "Output units",
        "8462",
        "Rejected units",
        "273",
        "noisy",
    ),
    (
        "Willow",
        "Table",
        "Saffron Warehouse",
        "Cara Snow",
        "Total units",
        "4691",
        "Backorder units",
        "231",
        "low_contrast",
    ),
]

DETAILS = {
    "Invoice": (
        "The vendor prepared this invoice after delivery.",
        "The finance desk checked the charges against the order.",
    ),
    "Receipt": (
        "The cashier recorded this payment during the morning shift.",
        "The till supervisor counted the change at closing.",
    ),
    "Notes": (
        "The investigator repeated the observation after calibration.",
        "The teaching assistant logged the sample in the seminar register.",
    ),
    "Report": (
        "The analyst recorded the result in the monthly operations review.",
        "The manager separated rejected inventory during verification.",
    ),
    "Table": (
        "The first column identifies the inventory bin.",
        "The second column shows the corresponding unit count.",
    ),
}


@dataclass(frozen=True)
class Label:
    page: int
    scanned: bool
    transcript: str
    reference_terms: tuple[str, ...]
    numeric_fields: tuple[tuple[str, str], ...]
    reading_order: tuple[str, ...]


@dataclass(frozen=True)
class Case:
    name: str
    category: str
    style: str
    pages: tuple[Label, ...]
    scanned: bytes
    native: bytes


@dataclass(frozen=True)
class Question:
    prompt: str
    document: str
    page: int
    terms: tuple[str, ...]


def _native_pdf(pages, style, table):
    result = BytesIO()
    canvas = Canvas(result, pagesize=(WIDTH, HEIGHT), invariant=True)
    for index, label in enumerate(pages):
        y = HEIGHT - 55
        for line, text in enumerate(label.transcript.splitlines()):
            size = 18 if line == 0 else (8 if style == "small_print" and index % 2 == 0 else 12)
            canvas.setFont("Helvetica", size)
            if table and line in (3, 4, 5, 6) and text.startswith("Bin"):
                name, value = text.split("  ")
                canvas.drawString(36, y, name)
                canvas.drawString(145, y, value)
            else:
                canvas.drawString(36, y, text)
            y -= 24 if line < 7 else 18
        canvas.showPage()
    canvas.save()
    return result.getvalue()


def _scan(page, style, seed):
    dpi = 104 if style == "low_resolution" else 200
    raster = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    image = Image.frombytes("L", (raster.width, raster.height), raster.samples)
    if style == "low_resolution":
        image = image.filter(ImageFilter.GaussianBlur(0.65))
    if style == "low_contrast":
        image = image.point(lambda value: 143 + value // 6)
    if style in {"skewed", "rotated"}:
        image = image.rotate(
            90 if style == "rotated" else 3.5,
            expand=style == "rotated",
            resample=Image.Resampling.BICUBIC,
            fillcolor=255,
        )
    if style == "noisy":
        rng = random.Random(seed)
        draw = ImageDraw.Draw(image)
        for _ in range(8500):
            x, y = rng.randrange(image.width), rng.randrange(image.height)
            draw.point((x, y), fill=rng.randint(40, 245))
    compressed = BytesIO()
    image.save(compressed, format="PNG", optimize=True)
    return compressed.getvalue(), image.size


def corpus():
    for index, (name, category, site, approver, label1, key1, label2, key2, style) in enumerate(
        RECORDS
    ):
        mixed = index % 5 == 0
        start = 2 if mixed else 1
        detail1, detail2 = DETAILS[category]
        pages = []
        if mixed:
            pages.append(
                Label(
                    1,
                    False,
                    f"{name} cover sheet\nThis physical cover precedes the scanned record.",
                    ("cover sheet",),
                    (),
                    (),
                )
            )
        pages.append(
            Label(
                start,
                True,
                "\n".join(
                    (
                        f"{name} project {category.lower()}",
                        f"{label1}: {key1}",
                        f"Facility: {site}",
                        detail1,
                        "First review: intake verified.",
                        "Second review: ledger confirmed.",
                    )
                ),
                (site, "ledger confirmed"),
                ((label1, key1),),
                ("intake verified", "ledger confirmed"),
            )
        )
        pages.append(
            Label(
                start + 1,
                True,
                "\n".join(
                    (
                        f"{name} reconciliation {category.lower()}",
                        f"{label2}: {key2}",
                        f"Approver: {approver}",
                        detail2,
                        "First review: evidence checked.",
                        "Second review: record signed.",
                    )
                ),
                (approver, "record signed"),
                ((label2, key2),),
                ("evidence checked", "record signed"),
            )
        )
        inventory = (
            ("Bin A  14", "Bin B  29", "Bin C  37", "Bin D  58") if category == "Table" else ()
        )
        pages.append(
            Label(
                start + 2,
                True,
                "\n".join(
                    (
                        f"{name} archival appendix",
                        "First checkpoint: samples logged.",
                        "Second checkpoint: crate sealed.",
                        *inventory,
                        "Final checkpoint: archive closed.",
                        *(
                            "The calibration team confirmed the reference before the archive review."
                            for _ in range(16)
                        ),
                        "End marker: cedar mailbox.",
                    )
                ),
                ("archive closed", "cedar mailbox"),
                (("Bin A", "14"), ("Bin B", "29"), ("Bin C", "37"), ("Bin D", "58"))
                if inventory
                else (),
                ("samples logged", "crate sealed", "archive closed", "cedar mailbox"),
            )
        )
        native = _native_pdf(pages, style, category == "Table")
        with pymupdf.open(stream=native) as source, pymupdf.open() as target:
            for page, label in zip(source, pages, strict=True):
                if not label.scanned:
                    target.insert_pdf(source, from_page=page.number, to_page=page.number)
                    continue
                pixels, (w, h) = _scan(page, style, index * 10 + label.page)
                target_page = target.new_page(width=WIDTH, height=HEIGHT)
                if w > h:
                    target_page.set_mediabox(pymupdf.Rect(0, 0, HEIGHT, WIDTH))
                target_page.insert_image(target_page.rect, stream=pixels)
            yield Case(
                name,
                category,
                style,
                tuple(pages),
                target.tobytes(no_new_id=True, deflate=True),
                native,
            )


def questions():
    # Ground truth uses the authored record keys, never recognized text.
    for index, (name, _category, site, approver, label1, key1, label2, key2, _) in enumerate(
        RECORDS
    ):
        page = 2 if index % 5 == 0 else 1
        yield Question(
            f"What is the {label1.lower()} for project {name} at {site}?", name, page, (key1, site)
        )
        yield Question(
            f"What {label2.lower()} did {approver} approve for project {name}?",
            name,
            page + 1,
            (key2, approver),
        )
    for query in (
        "What was the lunar drilling depth for Selene?",
        "Who signed the dragon migration permit?",
        "Which airport records a volcano lightning tax?",
        "What did the Oriole project pay for a submarine?",
    ):
        yield Question(query, "", 0, ())


def negative_cases():
    yield "corrupt", b"%PDF-1.7\nsynthetic invalid input"
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=WIDTH, height=HEIGHT)
        yield "blank", pdf.tobytes()
        page.draw_circle(page.rect.tl + (75, 75), 30, color=(0.6, 0.6, 0.6), fill=(0.4, 0.4, 0.4))
        yield "unreadable", pdf.tobytes()
        yield (
            "encrypted",
            pdf.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                user_pw="fixture-only",
                owner_pw="fixture-owner",
            ),
        )
    with pymupdf.open() as pdf:
        pdf.new_page(width=2200, height=2200)
        yield "oversize", pdf.tobytes()
    case = next(corpus())
    with pymupdf.open(stream=case.scanned) as source, pymupdf.open() as pdf:
        for _ in range(11):
            pdf.insert_pdf(source, from_page=1, to_page=1)
        yield "excess_pages", pdf.tobytes()
