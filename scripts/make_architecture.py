"""Draws the architecture diagram as an SVG file, without any dependency.

    python3 scripts/make_architecture.py

The layout follows the conventions of AWS architecture diagrams: an AWS Cloud group, a Region
group, one icon per service or resource, and numbered steps. The icons are the AWS Architecture
Icons, copied unchanged to `docs/aws-icons` (see the README there) and placed inline in the output.
"""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
OUT = ROOT / "docs" / "architecture.svg"
ICON_DIR = ROOT / "docs" / "aws-icons"

FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
SURFACE = "#fcfcfb"
INK = "#16191f"
MUTED = "#545b64"
LINE = "#545b64"

STORAGE = "#7aa116"
CLOUD = "#232f3e"
REGION = "#00a4a6"

HALF = 28  # half the side of an icon as drawn

ICONS = {
    "lambda": "Arch_AWS-Lambda_48.svg",
    "sqs": "Arch_Amazon-Simple-Queue-Service_48.svg",
    "queue": "Res_Amazon-Simple-Queue-Service_Queue_48.svg",
    "bucket": "Res_Amazon-Simple-Storage-Service_Bucket_48.svg",
    "glue": "Arch_AWS-Glue_48.svg",
    "catalog": "Res_AWS-Glue_Data-Catalog_48.svg",
    "athena": "Arch_Amazon-Athena_48.svg",
    "lake_formation": "Arch_AWS-Lake-Formation_48.svg",
    "secrets": "Arch_AWS-Secrets-Manager_48.svg",
    "user": "Res_User_48_Light.svg",
    "role": "Res_AWS-Identity-Access-Management_Role_48.svg",
    "internet": "Res_Internet-alt1_48_Light.svg",
    "code": "Res_Source-Code_48_Light.svg",
    "cloud": "AWS-Cloud_32.svg",
    "region": "Region_32.svg",
}


def icon(name: str, x: float, y: float, size: float) -> str:
    """One icon file as a nested SVG element, with its own coordinate system."""
    source = (ICON_DIR / ICONS[name]).read_text()
    view_box = re.search(r'viewBox="([^"]+)"', source).group(1)
    inner = source[source.index(">", source.index("<svg")) + 1 : source.rindex("</svg>")]
    inner = re.sub(r"<title>.*?</title>", "", inner, flags=re.S)
    # The files repeat generic ids such as "Rectangle"; nothing refers to them.
    inner = re.sub(r'\sid="[^"]*"', "", inner)
    inner = re.sub(r">\s+<", "><", inner).strip()
    return f'<svg x="{x}" y="{y}" width="{size}" height="{size}" viewBox="{view_box}">{inner}</svg>'


def text(x: float, y: float, content: str, size: int = 12, colour: str = INK, anchor: str = "middle", weight: str = "400") -> str:
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="{FONT}" font-size="{size}" '
        f'font-weight="{weight}" fill="{colour}">{content}</text>'
    )


def tile(cx: float, cy: float, name: str, title: str, notes: tuple[str, ...] = (), above: bool = False) -> str:
    """One service or resource: its icon, its name, and notes in a lighter colour."""
    parts = [icon(name, cx - HALF, cy - HALF, 2 * HALF)]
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


def group(x: float, y: float, w: float, h: float, colour: str, label: str, corner: str = "", dashed: bool = False) -> str:
    """A group box. AWS diagrams put the group's icon in the top left corner, the label next to it."""
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    parts = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="{colour}" stroke-width="1.6"{dash}/>']
    indent = 10
    if corner:
        parts.append(icon(corner, x, y, 28))
        indent = 38
    parts.append(text(x + indent, y + 19, label, 12, colour, anchor="start", weight="600"))
    return "".join(parts)


def diagram() -> str:
    width, height = 1160, 670
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        'role="img" aria-label="Architecture: GH Archive files are downloaded to Amazon S3, loaded into an Apache Iceberg '
        'table by an AWS Glue job, and queried with Amazon Athena under AWS Lake Formation filters">',
        f'<defs><marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M0,0 L10,5 L0,10 Z" fill="{LINE}"/></marker></defs>',
        f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
        group(148, 30, 992, 620, CLOUD, "AWS Cloud", corner="cloud"),
        group(166, 70, 784, 562, REGION, "Region: eu-central-1", corner="region", dashed=True),
        group(490, 108, 140, 492, STORAGE, "Amazon S3 bucket", dashed=True),
    ]

    # Ingestion.
    parts += [
        tile(70, 170, "internet", "GH Archive", ("hourly files",)),
        tile(330, 170, "lambda", "AWS Lambda", ("downloader",), above=True),
        tile(225, 330, "lambda", "AWS Lambda", ("seeder,", "run by hand")),
        tile(330, 330, "sqs", "Amazon SQS", ("one message", "per hour")),
        tile(435, 330, "queue", "Dead-letter", ("queue, after", "3 failures")),
        arrow([(102, 170), (298, 170)]),
        arrow([(257, 330), (298, 330)]),
        arrow([(330, 298), (330, 202)]),
        arrow([(362, 330), (403, 330)], dashed=True),
        arrow([(362, 170), (528, 170)]),
    ]

    # The lake: three prefixes of one bucket.
    parts += [
        tile(560, 170, "bucket", "raw/", ("deleted after", "7 days")),
        tile(560, 350, "bucket", "warehouse/", ("Iceberg table", "events")),
        tile(560, 500, "bucket", "reference/", ("API counts,", "repository list")),
    ]

    # Loading.
    parts += [
        tile(720, 170, "glue", "AWS Glue job", ("PySpark, MERGE",), above=True),
        tile(860, 170, "secrets", "AWS Secrets Manager", ("HMAC key",), above=True),
        arrow([(592, 170), (688, 170)]),
        arrow([(828, 170), (752, 170)]),
        arrow([(720, 202), (720, 340), (592, 340)]),
    ]

    # The comparison data comes from outside.
    parts += [
        tile(70, 500, "code", "Local script", ("GitHub search API",)),
        arrow([(102, 500), (528, 500)]),
    ]

    # Query and access control.
    parts += [
        tile(720, 425, "catalog", "AWS Glue", ("Data Catalog",)),
        tile(860, 425, "athena", "Amazon Athena", ("three workgroups",)),
        tile(860, 290, "lake_formation", "AWS Lake Formation", ("row and column filter",), above=True),
        arrow([(592, 362), (650, 362), (650, 425), (688, 425)]),
        arrow([(592, 500), (650, 500), (650, 425)], head=False),
        arrow([(752, 425), (828, 425)]),
        arrow([(860, 322), (860, 393)]),
        tile(1050, 290, "user", "IAM user", ("unrestricted",), above=True),
        tile(1050, 425, "role", "Organisation role", ("7 owners' rows",)),
        tile(1050, 560, "role", "No-user-name role", ("no actor_login",)),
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
