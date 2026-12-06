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
# A fifth colour, for the stacked chart only: its segments are labelled, so the weaker contrast
# of this pink on the surface is not the only way to tell it apart.
STACK = [*SERIES, "#e87ba4"]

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
        # Space left free at both ends of the x axis; bars need half their width there.
        self.pad = 0.0
        self.parts: list[str] = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
            f'width="{WIDTH}" height="{HEIGHT}" role="img" aria-label="{title}">',
            f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{SURFACE}"/>',
            f'<text x="{LEFT}" y="24" {FONT} font-size="15" font-weight="600" fill="{TEXT}">{title}</text>',
            f'<text x="{LEFT}" y="42" {FONT} font-size="12" fill="{TEXT_SECONDARY}">{subtitle}</text>',
        ]

    def x(self, month: str) -> float:
        step = (WIDTH - LEFT - RIGHT - 2 * self.pad) / (len(self.months) - 1)
        return LEFT + self.pad + self.months.index(month) * step

    def y(self, value: float) -> float:
        return HEIGHT - BOTTOM - value / self.y_max * (HEIGHT - TOP - BOTTOM)

    def axes(self, y_ticks: list[float], fmt: str = ".0%") -> None:
        for tick in y_ticks:
            y = self.y(tick)
            self.parts.append(
                f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}" stroke-width="1"/>'
            )
            self.parts.append(
                f'<text x="{LEFT - 8}" y="{y + 4:.1f}" {FONT} font-size="11" text-anchor="end" '
                f'fill="{TEXT_SECONDARY}">{format(tick, fmt)}</text>'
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


def case_study_chart(case: list[dict], cohort: list[dict]) -> Plot:
    months = [row["month"] for row in case]
    openclaw = {row["month"]: int(row["stars"]) for row in case}
    main_cohort = {month: 0 for month in months}
    for row in cohort:
        main_cohort[row["month"]] += row["stars"]

    plot = Plot(
        months,
        50_000,
        "Stars per month: one repository against the 31 of the main cohort",
        "GH Archive, counts as recorded. openclaw/openclaw is kept out of the shares.",
    )
    plot.axes([0, 10_000, 20_000, 30_000, 40_000, 50_000], ",.0f")
    plot.line(main_cohort, SERIES[0], 2)
    plot.line(openclaw, SERIES[1], 2)
    peak = max(months, key=lambda month: openclaw[month])
    for values, colour in ((main_cohort, SERIES[0]), (openclaw, SERIES[1])):
        plot.dot(plot.x(peak), plot.y(values[peak]), colour)
    plot.text(plot.x(peak) + 10, plot.y(openclaw[peak]) - 6, f"{openclaw[peak]:,}")
    plot.text(plot.x(peak) + 10, plot.y(main_cohort[peak]) + 16, f"{main_cohort[peak]:,}")
    last = months[-1]
    ends = sorted(
        [
            (plot.y(main_cohort[last]), "main cohort", main_cohort[last], SERIES[0]),
            (plot.y(openclaw[last]), "openclaw", openclaw[last], SERIES[1]),
        ]
    )
    for (line_y, name, value, colour), label_y in zip(ends, spread([end[0] for end in ends], 16)):
        plot.dot(plot.x(last), line_y, colour)
        plot.text(plot.x(last) + 12, label_y + 4, f"{name}  {value:,}")
    return plot


def breakdown_group(category: str, vendor_owned: bool) -> str:
    """The group a repository belongs to in the stacked chart, as the label the chart shows.

    `category` is `framework`, `coding_agent` or `general_agent`; `vendor_owned` says whether a
    model vendor or cloud vendor maintains the project. The data has five combinations (no
    general agent is vendor owned). The chart can show at most five groups.

    The chart groups by category alone: three bands stay readable in a stack, and the growth
    chart and the access-control example already cover the vendor question.
    """
    labels = {
        "framework": "Frameworks",
        "coding_agent": "Coding agents",
        "general_agent": "General agents",
    }
    if category not in labels:
        raise ValueError(f"unknown category: {category!r}")
    return labels[category]


def breakdown_chart(rows: list[dict]) -> Plot:
    months = sorted({row["month"] for row in rows})
    shares: dict[str, dict[str, float]] = {}
    for row in rows:
        group = breakdown_group(row["category"], row["vendor_owned"] == "true")
        by_month = shares.setdefault(group, {month: 0.0 for month in months})
        by_month[row["month"]] += float(row["star_share"])
    if not 1 <= len(shares) <= len(STACK):
        raise ValueError(f"between 1 and {len(STACK)} groups, not {len(shares)}: {sorted(shares)}")

    # Largest group at the bottom, by its share over the whole window. The order and the colour
    # of a group are the same in every month.
    groups = sorted(shares, key=lambda group: sum(shares[group].values()), reverse=True)
    plot = Plot(
        months,
        1.0,
        "Share of the main cohort's stars by group",
        "GH Archive, November 2025 to October 2026. Each bar is one month and adds up to 100%.",
    )
    bar = 30
    plot.pad = bar / 2 + 18  # room at the right for the labels with one decimal
    plot.axes([0, 0.25, 0.5, 0.75, 1.0])
    label_at: dict[str, float] = {}
    for month in months:
        base = 0.0
        for group, colour in zip(groups, STACK):
            share = shares[group][month]
            top, bottom = plot.y(base + share), plot.y(base)
            # A 2px gap in the surface colour separates neighbouring segments.
            if bottom - top > 2:
                plot.parts.append(
                    f'<rect x="{plot.x(month) - bar / 2:.1f}" y="{top + 1:.1f}" width="{bar}" '
                    f'height="{bottom - top - 2:.1f}" fill="{colour}"/>'
                )
            if month == months[-1]:
                label_at[group] = (top + bottom) / 2
            base += share
    last = months[-1]
    ordered = sorted(groups, key=lambda group: label_at[group])
    for group, label_y in zip(ordered, spread([label_at[group] for group in ordered], 16)):
        plot.text(plot.x(last) + bar / 2 + 10, label_y + 4, f"{group}  {shares[group][last]:.1%}")
    return plot


def repository_coverage_chart(rows: list[dict]) -> str:
    """Ranked horizontal bars: one per repository, the best covered first."""
    rows = sorted(rows, key=lambda row: float(row["coverage"]), reverse=True)
    row_height, top, left, right = 18, 56, 250, 70
    bottom = top + row_height * len(rows)
    height = bottom + 40
    scale = (WIDTH - left - right) / 0.4
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" '
        f'height="{height}" role="img" aria-label="Pull request coverage per repository">',
        f'<rect width="{WIDTH}" height="{height}" fill="{SURFACE}"/>',
        f'<text x="24" y="24" {FONT} font-size="15" font-weight="600" fill="{TEXT}">'
        "Share of opened pull requests that GH Archive holds, per repository</text>",
        f'<text x="24" y="42" {FONT} font-size="12" fill="{TEXT_SECONDARY}">'
        "Whole window, November 2025 to October 2026. No repository is near 100%, and none is near zero.</text>",
    ]
    for tick in (0, 0.1, 0.2, 0.3, 0.4):
        x = left + tick * scale
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top}" y2="{bottom}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(
            f'<text x="{x:.1f}" y="{bottom + 16}" {FONT} font-size="11" text-anchor="middle" '
            f'fill="{TEXT_SECONDARY}">{tick:.0%}</text>'
        )
    for index, row in enumerate(rows):
        y = top + index * row_height
        coverage = float(row["coverage"])
        parts.append(
            f'<text x="{left - 8}" y="{y + 13}" {FONT} font-size="11" text-anchor="end" fill="{TEXT}">{row["full_name"]}</text>'
        )
        parts.append(
            f'<rect x="{left}" y="{y + 3}" width="{coverage * scale:.1f}" height="{row_height - 6}" rx="2" fill="{SERIES[0]}"/>'
        )
        parts.append(
            f'<text x="{left + coverage * scale + 6:.1f}" y="{y + 13}" {FONT} font-size="11" '
            f'fill="{TEXT_SECONDARY}">{coverage:.1%}</text>'
        )
    return "\n".join([*parts, "</svg>"]) + "\n"


def read_csv(name: str) -> list[dict]:
    with (DATA / name).open() as file:
        return list(csv.DictReader(file))


def main() -> None:
    coverage_chart(read_coverage()).save(OUT / "source_coverage.svg")
    growth_chart(read_star_share()).save(OUT / "star_share.svg")
    case_study_chart(read_csv("case_study_openclaw.csv"), read_star_share()).save(OUT / "case_study_openclaw.svg")
    (OUT / "source_coverage_by_repository.svg").write_text(
        repository_coverage_chart(read_csv("source_coverage_by_repository.csv"))
    )
    breakdown_chart(read_csv("star_share_by_category.csv")).save(OUT / "star_share_by_group.svg")


if __name__ == "__main__":
    main()
