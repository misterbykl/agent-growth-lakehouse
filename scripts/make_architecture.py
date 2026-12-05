"""Draws the architecture diagram as an SVG file, without any dependency.

    python3 scripts/make_architecture.py

The layout follows the conventions of AWS architecture diagrams: an AWS Cloud group, a Region
group, one tile per service in the colour of its category, and numbered steps. The glyphs on the
tiles are simple drawings made for this file; they are not the official AWS Architecture Icons.
"""

from pathlib import Path

OUT = Path(__file__).parents[1] / "docs" / "architecture.svg"

FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
SURFACE = "#fcfcfb"
INK = "#16191f"
MUTED = "#545b64"
LINE = "#545b64"

# Category colours of AWS architecture diagrams.
COMPUTE = "#ed7100"
STORAGE = "#7aa116"
ANALYTICS = "#8c4fff"
INTEGRATION = "#e7157b"
SECURITY = "#dd344c"
EXTERNAL = "#7d8998"
CLOUD = "#232f3e"
REGION = "#00a4a6"

HALF = 28  # half the side of a tile
WHITE = 'fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"'

GLYPHS = {
    "lambda": f'<text y="11" text-anchor="middle" font-family="{FONT}" font-size="32" font-weight="700" fill="#fff">λ</text>',
    "bucket": f'<path d="M-14,-11 L-10,14 H10 L14,-11" {WHITE}/><ellipse cx="0" cy="-11" rx="14" ry="4.5" {WHITE}/>',
    "queue": f'<rect x="-17" y="-8" width="9" height="16" {WHITE}/><rect x="-4.5" y="-8" width="9" height="16" {WHITE}/>'
    f'<rect x="8" y="-8" width="9" height="16" {WHITE}/>',
    "job": f'<path d="M-15,-13 H15 L4,1 V14 H-4 V1 Z" {WHITE}/>',
    "catalog": f'<rect x="-14" y="-12" width="28" height="24" {WHITE}/><path d="M-14,-4 H14 M-14,4 H14 M-4,-12 V12" {WHITE}/>',
    "query": f'<circle cx="-3" cy="-3" r="9.5" {WHITE}/><path d="M4,4 L14,14" {WHITE}/>',
    "shield": f'<path d="M0,-15 L13,-9 V2 C13,9 6,14 0,16 C-6,14 -13,9 -13,2 V-9 Z" {WHITE}/><path d="M-6,1 L-1,6 L7,-4" {WHITE}/>',
    "lock": f'<rect x="-10" y="-2" width="20" height="15" rx="2" {WHITE}/><path d="M-6,-2 V-7 A6,6 0 0 1 6,-7 V-2" {WHITE}/>',
    "person": f'<circle cx="0" cy="-7" r="6" {WHITE}/><path d="M-12,14 C-12,4 12,4 12,14" {WHITE}/>',
    "globe": f'<circle cx="0" cy="0" r="13" {WHITE}/><ellipse cx="0" cy="0" rx="5.5" ry="13" {WHITE}/><path d="M-13,0 H13" {WHITE}/>',
    "script": f'<path d="M-6,-8 L-14,0 L-6,8 M6,-8 L14,0 L6,8" {WHITE}/>',
}


def text(x: float, y: float, content: str, size: int = 12, colour: str = INK, anchor: str = "middle", weight: str = "400") -> str:
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="{FONT}" font-size="{size}" '
        f'font-weight="{weight}" fill="{colour}">{content}</text>'
    )


def tile(cx: float, cy: float, glyph: str, colour: str, title: str, notes: tuple[str, ...] = (), above: bool = False) -> str:
    """One service: a coloured square with a glyph, its name, and notes in a lighter colour."""
    parts = [
        f'<rect x="{cx - HALF}" y="{cy - HALF}" width="{2 * HALF}" height="{2 * HALF}" rx="5" fill="{colour}"/>',
        f'<g transform="translate({cx},{cy})">{GLYPHS[glyph]}</g>',
    ]
    lines = [(title, INK, "600"), *((note, MUTED, "400") for note in notes)]
    if above:
        y = cy - HALF - 9 - 15 * (len(lines) - 1)
    else:
        y = cy + HALF + 17
    for content, colour_, weight in lines:
        parts.append(text(cx, y, content, 12, colour_, weight=weight))
        y += 15
    return "".join(parts)


def arrow(points: list[tuple[float, float]], dashed: bool = False, head: bool = True) -> str:
    path = " ".join(f"{x},{y}" for x, y in points)
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    marker = ' marker-end="url(#head)"' if head else ""
    return f'<polyline points="{path}" fill="none" stroke="{LINE}" stroke-width="1.6"{dash}{marker}/>'


def step(x: float, y: float, number: int) -> str:
    return f'<circle cx="{x}" cy="{y}" r="10" fill="{CLOUD}"/>' + text(x, y + 4, str(number), 11, "#fff", weight="700")


def group(x: float, y: float, w: float, h: float, colour: str, label: str, dashed: bool = False) -> str:
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="none" stroke="{colour}" stroke-width="1.6"{dash}/>'
        + text(x + 10, y + 18, label, 12, colour, anchor="start", weight="600")
    )


def diagram() -> str:
    width, height = 1160, 670
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        'role="img" aria-label="Architecture: GH Archive files are downloaded to Amazon S3, loaded into an Apache Iceberg '
        'table by an AWS Glue job, and queried with Amazon Athena under AWS Lake Formation filters">',
        f'<defs><marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M0,0 L10,5 L0,10 Z" fill="{LINE}"/></marker></defs>',
        f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
        group(148, 30, 992, 620, CLOUD, "AWS Cloud"),
        group(166, 62, 784, 570, REGION, "Region: eu-central-1", dashed=True),
        group(490, 100, 140, 500, STORAGE, "Amazon S3 bucket", dashed=True),
    ]

    # Ingestion.
    parts += [
        tile(70, 170, "globe", EXTERNAL, "GH Archive", ("hourly files",)),
        tile(330, 170, "lambda", COMPUTE, "AWS Lambda", ("downloader",), above=True),
        tile(225, 330, "lambda", COMPUTE, "AWS Lambda", ("seeder,", "run by hand")),
        tile(330, 330, "queue", INTEGRATION, "Amazon SQS", ("one message", "per hour")),
        tile(435, 330, "queue", INTEGRATION, "Dead-letter", ("queue, after", "3 failures")),
        arrow([(102, 170), (298, 170)]),
        arrow([(257, 330), (298, 330)]),
        arrow([(330, 298), (330, 202)]),
        arrow([(362, 330), (403, 330)], dashed=True),
        arrow([(362, 170), (528, 170)]),
    ]

    # The lake: three prefixes of one bucket.
    parts += [
        tile(560, 170, "bucket", STORAGE, "raw/", ("deleted after", "7 days")),
        tile(560, 350, "bucket", STORAGE, "warehouse/", ("Iceberg table", "events")),
        tile(560, 500, "bucket", STORAGE, "reference/", ("API counts,", "repository list")),
    ]

    # Loading.
    parts += [
        tile(720, 170, "job", ANALYTICS, "AWS Glue job", ("PySpark, MERGE",), above=True),
        tile(860, 170, "lock", SECURITY, "AWS Secrets Manager", ("HMAC key",), above=True),
        arrow([(592, 170), (688, 170)]),
        arrow([(828, 170), (752, 170)]),
        arrow([(720, 202), (720, 340), (592, 340)]),
    ]

    # The comparison data comes from outside.
    parts += [
        tile(70, 500, "script", EXTERNAL, "Local script", ("GitHub search API",)),
        arrow([(102, 500), (528, 500)]),
    ]

    # Query and access control.
    parts += [
        tile(720, 425, "catalog", ANALYTICS, "AWS Glue", ("Data Catalog",)),
        tile(860, 425, "query", ANALYTICS, "Amazon Athena", ("three workgroups",)),
        tile(860, 290, "shield", SECURITY, "AWS Lake Formation", ("row and column filter",), above=True),
        arrow([(592, 362), (650, 362), (650, 425), (688, 425)]),
        arrow([(592, 500), (650, 500), (650, 425)], head=False),
        arrow([(752, 425), (828, 425)]),
        arrow([(860, 322), (860, 393)]),
        tile(1050, 290, "person", SECURITY, "IAM user", ("unrestricted",), above=True),
        tile(1050, 425, "person", SECURITY, "Organisation role", ("7 owners' rows",)),
        tile(1050, 560, "person", SECURITY, "No-user-name role", ("no actor_login",)),
        arrow([(892, 425), (1018, 425)]),
        arrow([(985, 425), (985, 290), (1018, 290)]),
        arrow([(985, 425), (985, 560), (1018, 560)]),
    ]

    parts += [
        step(278, 312, 1),
        step(445, 152, 2),
        step(640, 152, 3),
        step(300, 482, 4),
        step(790, 407, 5),
        step(878, 358, 6),
    ]
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main() -> None:
    OUT.write_text(diagram())
    print(f"wrote {OUT.relative_to(OUT.parents[1])}")


if __name__ == "__main__":
    main()
