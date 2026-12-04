"""Draws the README charts as SVG files from the aggregated results in docs/charts/results (issue #13).

No dependency beyond the standard library: the charts are two line charts, written as SVG text.

    python3 scripts/make_charts.py

The data files are results of the queries in sql/analysis.sql and sql/source_coverage.sql,
downloaded from Athena on 2026-12-04. They hold counts per repository and month and no user.
"""

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs" / "charts" / "results"
OUT = ROOT / "docs" / "charts"

# Colours: one chart surface, three text and line tones, and four series colours that stay
# apart for colour-blind readers when used in this order. A fifth highlighted series is refused.
SURFACE = "#fcfcfb"
TEXT = "#0b0b0b"
TEXT_SECONDARY = "#52514e"
GRID = "#e4e3df"
CONTEXT = "#c9c8c2"  # the repositories that are not highlighted
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]

WIDTH, HEIGHT = 860, 440
LEFT, RIGHT, TOP, BOTTOM = 56, 210, 56, 44
FONT = "font-family=\"-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif\""


def highlighted_repositories(rows: list[dict]) -> list[str]:
    """The repositories the growth chart draws in colour and labels, at most four.

    `rows` are the rows of star_share.csv: `full_name`, `month` (YYYY-MM), `stars` (int) and
    `star_share` (float), one row per repository and month. Every other repository is drawn
    as a thin grey line behind them.
    """
    import math

    best_share: dict[str, float] = {}
    for row in rows:
        share = row["star_share"]
        name = row["full_name"]
        if math.isnan(share):
            continue
        if name not in best_share or share > best_share[name]:
            best_share[name] = share

    top_4_names: list[str] = [
        name
        for name, _ in sorted(best_share.items(), key=lambda item: item[1], reverse=True)[:4]
    ]

    return top_4_names

def read_star_share() -> list[dict]:
    with (DATA / "star_share.csv").open() as file:
        return [
            {**row, "stars": int(row["stars"]), "star_share": float(row["star_share"])}
            for row in csv.DictReader(file)
        ]


def read_coverage() -> list[dict]:
    with (DATA / "source_coverage_by_month.csv").open() as file:
        return [{**row, "coverage": float(row["coverage"])} for row in csv.DictReader(file)]


def spread(positions: list[float], gap: float) -> list[float]:
    """Moves labels apart so that no two are closer than `gap`, keeping their order.

    `positions` must be sorted. Labels are pushed down first; if that runs past nothing in
    particular it is fine, the chart leaves room below the plot.
    """
    result: list[float] = []
    for position in positions:
        result.append(max(position, result[-1] + gap) if result else position)
    return result


class Plot:
    """A plot area with months on the x axis and a share between 0 and `y_max` on the y axis."""

    def __init__(self, months: list[str], y_max: float, title: str, subtitle: str) -> None:
        self.months = months
        self.y_max = y_max
        self.parts: list[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
            f'width="{WIDTH}" height="{HEIGHT}" role="img" aria-label="{title}">',
            f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{SURFACE}"/>',
            f'<text x="{LEFT}" y="24" {FONT} font-size="15" font-weight="600" fill="{TEXT}">{title}</text>',
            f'<text x="{LEFT}" y="42" {FONT} font-size="12" fill="{TEXT_SECONDARY}">{subtitle}</text>',
        ]

    def x(self, month: str) -> float:
        step = (WIDTH - LEFT - RIGHT) / (len(self.months) - 1)
        return LEFT + self.months.index(month) * step

    def y(self, value: float) -> float:
        return HEIGHT - BOTTOM - value / self.y_max * (HEIGHT - TOP - BOTTOM)

    def axes(self, y_ticks: list[float]) -> None:
        for tick in y_ticks:
            y = self.y(tick)
            self.parts.append(
                f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}" stroke-width="1"/>'
            )
            self.parts.append(
                f'<text x="{LEFT - 8}" y="{y + 4:.1f}" {FONT} font-size="11" text-anchor="end" '
                f'fill="{TEXT_SECONDARY}">{tick:.0%}</text>'
            )
        for index, month in enumerate(self.months):
            # Every second month is labelled; the year is shown where it starts.
            if index % 2:
                continue
            label = month if index == 0 or month.endswith("-01") else month[5:]
            self.parts.append(
                f'<text x="{self.x(month):.1f}" y="{HEIGHT - BOTTOM + 18}" {FONT} font-size="11" '
                f'text-anchor="middle" fill="{TEXT_SECONDARY}">{label}</text>'
            )

    def line(self, values: dict[str, float], colour: str, width: float) -> None:
        points = " ".join(f"{self.x(month):.1f},{self.y(values[month]):.1f}" for month in self.months)
        self.parts.append(
            f'<polyline points="{points}" fill="none" stroke="{colour}" stroke-width="{width}" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
        )

    def band(self, first: str, last: str, label: str) -> None:
        """Shades the months from `first` to `last` and writes `label` above them."""
        x1, x2 = self.x(first) - 14, self.x(last) + 14
        self.parts.append(
            f'<rect x="{x1:.1f}" y="{TOP}" width="{x2 - x1:.1f}" height="{HEIGHT - TOP - BOTTOM}" '
            f'fill="{GRID}" opacity="0.55"/>'
        )
        self.parts.append(
            f'<text x="{(x1 + x2) / 2:.1f}" y="{TOP + 14}" {FONT} font-size="11" text-anchor="middle" '
            f'fill="{TEXT_SECONDARY}">{label}</text>'
        )

    def text(self, x: float, y: float, content: str, *, colour: str = TEXT, anchor: str = "start") -> None:
        self.parts.append(
            f'<text x="{x:.1f}" y="{y:.1f}" {FONT} font-size="12" text-anchor="{anchor}" fill="{colour}">{content}</text>'
        )

    def dot(self, x: float, y: float, colour: str) -> None:
        self.parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{colour}" stroke="{SURFACE}" stroke-width="2"/>')

    def save(self, path: Path) -> None:
        path.write_text("\n".join([*self.parts, "</svg>"]) + "\n")


def growth_chart(rows: list[dict]) -> Plot:
    months = sorted({row["month"] for row in rows})
    by_repository: dict[str, dict[str, float]] = {}
    for row in rows:
        by_repository.setdefault(row["full_name"], {})[row["month"]] = row["star_share"]

    highlighted = highlighted_repositories(rows)
    unknown = [name for name in highlighted if name not in by_repository]
    if unknown:
        raise ValueError(f"not in star_share.csv: {unknown}")
    if len(set(highlighted)) != len(highlighted):
        raise ValueError(f"a repository is highlighted more than once: {highlighted}")
    if not 1 <= len(highlighted) <= len(SERIES):
        raise ValueError(f"highlight between 1 and {len(SERIES)} repositories, not {len(highlighted)}")

    y_max = 0.1 * (int(max(row["star_share"] for row in rows) * 10) + 1)
    plot = Plot(
        months,
        y_max,
        "Share of the stars the 31 repositories received each month",
        "GH Archive, November 2025 to October 2026. Grey: the other repositories.",
    )
    plot.axes([tick / 10 for tick in range(0, round(y_max * 10) + 1)])
    # The months in which the source holds under 1% of the pull requests (ADR-0007).
    plot.band("2026-07", "2026-08", "few events")
    for name, values in by_repository.items():
        if name not in highlighted:
            plot.line(values, CONTEXT, 1)
    for name, colour in zip(highlighted, SERIES):
        plot.line(by_repository[name], colour, 2)

    # Labels at the right end of each line, moved apart where the lines end close together.
    last = months[-1]
    ends = sorted(((plot.y(by_repository[name][last]), name) for name in highlighted))
    label_ys = spread([y for y, _ in ends], 16)
    for (line_y, name), label_y in zip(ends, label_ys):
        colour = SERIES[highlighted.index(name)]
        plot.dot(plot.x(last), line_y, colour)
        share = by_repository[name][last]
        plot.text(plot.x(last) + 12, label_y + 4, f"{name.split('/')[1]}  {share:.0%}")
    return plot


def coverage_chart(rows: list[dict]) -> Plot:
    months = [row["month"] for row in rows]
    values = {row["month"]: row["coverage"] for row in rows}
    plot = Plot(
        months,
        0.5,
        "Share of opened pull requests that GH Archive holds",
        "Pull requests in GH Archive divided by the GitHub API's count, all 32 repositories.",
    )
    plot.axes([0, 0.1, 0.2, 0.3, 0.4, 0.5])
    plot.line(values, SERIES[0], 2)
    # Labels on the highest month, the lowest months and the last one: enough to read the fall.
    for month, dy in (("2025-12", -10), ("2026-07", -10), ("2026-09", -10), ("2026-10", -10)):
        plot.dot(plot.x(month), plot.y(values[month]), SERIES[0])
        plot.text(plot.x(month), plot.y(values[month]) + dy, f"{values[month]:.1%}", anchor="middle")
    return plot


def main() -> None:
    coverage_chart(read_coverage()).save(OUT / "source_coverage.svg")
    growth_chart(read_star_share()).save(OUT / "star_share.svg")


if __name__ == "__main__":
    main()
