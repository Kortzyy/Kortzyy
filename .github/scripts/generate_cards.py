#!/usr/bin/env python3
"""
Draw the GitHub activity cards for the profile README as SVG files.

Standard library only: no third-party packages and no external card services.
Data comes from the GitHub GraphQL API (needs GH_TOKEN or GITHUB_TOKEN), or from
built-in sample numbers when you pass --demo (no network needed, previews only).

Text is drawn as outlines of IBM Plex Sans and JetBrains Mono, read from
card_glyphs.json next to this script, so the cards look the same in every
browser and never wait for a web font.

Every card comes in a dark and a light version, and the wide streak card also
in a phone version. Files written to --out:

    overview-dark.svg        overview-light.svg
    languages-dark.svg       languages-light.svg
    streak-dark.svg          streak-light.svg
    streak-mobile-dark.svg   streak-mobile-light.svg

    python3 generate_cards.py --login Kortzyy --out assets/cards
    python3 generate_cards.py --demo --out /tmp/card-preview
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

API_URL = "https://api.github.com/graphql"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
GLYPH_FILE = Path(__file__).with_name("card_glyphs.json")

# Exported reports make these look like the main languages, so the language card leaves them out.
EXCLUDED_LANGUAGES = ("HTML", "CSS")

# ----------------------------------------------------------------------------
# Design tokens: the same palette as the portfolio (kortzy.vercel.app)
# ----------------------------------------------------------------------------
THEMES = {
    "dark": {
        "bg": "#0C0C0E", "text": "#FAFAFA", "muted": "#A1A1AA", "line": "#27272A",
        "blue": "#2563EB", "blue_text": "#60A5FA", "green": "#4ADE80", "on_blue": "#FAFAFA",
    },
    "light": {
        "bg": "#FAFAF8", "text": "#0C0C0E", "muted": "#52525B", "line": "#E4E4E2",
        "blue": "#2C59D9", "blue_text": "#2C59D9", "green": "#1F7A43", "on_blue": "#FFFFFF",
    },
}

PAD = 24            # inner padding of every card
RADIUS = 6          # corner radius of every card
HEADER_LINE = 60    # y of the thin line under a card's title
LABEL_TRACKING = 0.08  # letter spacing of the small monospace labels, in em


# ----------------------------------------------------------------------------
# Text as outlines
# ----------------------------------------------------------------------------
class Face:
    """One font weight: advance widths, kerning pairs and SVG outlines (font units, y up)."""

    def __init__(self, key: str, data: dict):
        self.key = key
        self.upm = data["upm"]
        self.glyphs = data["glyphs"]
        self.kern = data["kern"]

    def known(self, content: str) -> str:
        """Content with any character this font subset lacks replaced by '?'."""
        return "".join(ch if ch in self.glyphs else "?" for ch in content)

    def width(self, content: str, size: float, tracking: float = 0.0) -> float:
        content = self.known(content)
        units = 0
        for i, ch in enumerate(content):
            units += self.glyphs[ch][0]
            if i + 1 < len(content):
                units += self.kern.get(ch + content[i + 1], 0)
        return units * size / self.upm + tracking * size * max(len(content) - 1, 0)

    def fit(self, content: str, size: float, max_width: float, tracking: float = 0.0) -> str:
        """Shorten content with an ellipsis until it fits max_width."""
        if self.width(content, size, tracking) <= max_width:
            return content
        while content and self.width(content + "…", size, tracking) > max_width:
            content = content[:-1].rstrip()
        return content + "…"


def load_faces(path: Path = GLYPH_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return {key: Face(key, value) for key, value in data["fonts"].items()}


FACES: dict = {}


def face(key: str) -> Face:
    if not FACES:
        FACES.update(load_faces())
    return FACES[key]


def esc(value) -> str:
    return escape(str(value), {'"': "&quot;"})


class Svg:
    """Collects the drawing and the glyph outlines it uses, then writes one SVG document."""

    def __init__(self, width: float, height: float, title: str, desc: str):
        self.width, self.height = width, height
        self.title, self.desc = title, desc
        self.parts: list = []
        self.defs: dict = {}
        self.style = ""

    def add(self, markup: str) -> None:
        self.parts.append(markup)

    def _glyph_ref(self, font: Face, ch: str) -> str:
        gid = f"{font.key}-{ord(ch):x}"
        if gid not in self.defs:
            self.defs[gid] = f'<path id="{gid}" d="{font.glyphs[ch][1]}"/>'
        return gid

    def text(self, font: Face, x: float, y: float, content: str, size: float, fill: str,
             anchor: str = "start", tracking: float = 0.0, upper: bool = False) -> float:
        """Draw content with its baseline at y. Returns the width in px."""
        content = font.known(content.upper() if upper else content)
        width = font.width(content, size, tracking)
        if anchor == "middle":
            x -= width / 2
        elif anchor == "end":
            x -= width
        scale = size / font.upm
        uses, pen = [], 0
        for i, ch in enumerate(content):
            advance, outline = font.glyphs[ch]
            if outline:
                uses.append(f'<use xlink:href="#{self._glyph_ref(font, ch)}" x="{pen:.0f}"/>')
            pen += advance
            if i + 1 < len(content):
                pen += font.kern.get(ch + content[i + 1], 0) + tracking * font.upm
        self.add(f'<g transform="translate({x:.2f} {y:.2f}) scale({scale:.5f} {-scale:.5f})" '
                 f'fill="{fill}">{"".join(uses)}</g>')
        return width

    def label(self, x: float, y: float, content: str, fill: str, size: float = 12.5, anchor: str = "start") -> float:
        """Small uppercase monospace label, the portfolio's signature detail."""
        return self.text(face("mono500"), x, y, content, size, fill, anchor, LABEL_TRACKING, upper=True)

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str) -> None:
        # Offset by half a pixel so a 1px line lands on whole pixels and stays sharp.
        if y1 == y2:
            y1 = y2 = round(y1) + 0.5
        if x1 == x2:
            x1 = x2 = round(x1) + 0.5
        self.add(f'<path d="M{x1:g} {y1:g}L{x2:g} {y2:g}" stroke="{color}" stroke-width="1"/>')

    def render(self) -> str:
        defs = "".join(self.defs[key] for key in sorted(self.defs))
        style = f"<style>{self.style}</style>" if self.style else ""
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{self.width:g}" height="{self.height:g}" viewBox="0 0 {self.width:g} {self.height:g}" '
            f'role="img" aria-labelledby="title desc">\n'
            f'<title id="title">{esc(self.title)}</title>\n'
            f'<desc id="desc">{esc(self.desc)}</desc>\n'
            f"{style}<defs>{defs}</defs>\n"
            + "\n".join(self.parts)
            + "\n</svg>\n"
        )


def card_frame(svg: Svg, theme: dict) -> None:
    """Background, hairline border and rounded corners shared by every card."""
    svg.add(f'<rect x="0.5" y="0.5" width="{svg.width - 1:g}" height="{svg.height - 1:g}" rx="{RADIUS}" '
            f'fill="{theme["bg"]}" stroke="{theme["line"]}"/>')


def card_header(svg: Svg, theme: dict, title: str, meta: str = "") -> None:
    """Card title on the left, a small monospace note on the right, and a thin line under both."""
    svg.text(face("sans600"), PAD, 38, title, 18, theme["text"], tracking=-0.01)
    if meta:
        svg.label(svg.width - PAD, 37, meta, theme["muted"], anchor="end")
    svg.line(PAD, HEADER_LINE, svg.width - PAD, HEADER_LINE, theme["line"])


# ----------------------------------------------------------------------------
# Data model
# ----------------------------------------------------------------------------
@dataclass
class Stats:
    login: str
    name: str
    created: date
    stars: int
    commits: int
    prs: int
    issues: int
    repos: int
    contributed_to: int
    languages: list = field(default_factory=list)  # [(name, weight)]
    days: list = field(default_factory=list)       # [(date, count)] ascending


# ----------------------------------------------------------------------------
# GitHub API
# ----------------------------------------------------------------------------
def graphql(query: str, variables: dict, token: str, retries: int = 3) -> dict:
    body = json.dumps({"query": query, "variables": variables}).encode()
    request = urllib.request.Request(
        API_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-cards-generator",
        },
    )
    last_error = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                payload = json.load(response)
            if payload.get("errors"):
                message = json.dumps(payload["errors"])[:600]
                if not payload.get("data"):
                    raise RuntimeError(message)
                print(f"warning: GraphQL returned partial errors: {message}", file=sys.stderr)
            return payload["data"]
        except (urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            last_error = exc
            print(f"attempt {attempt + 1}/{retries} failed: {exc}", file=sys.stderr)
            time.sleep(2 ** attempt)
    raise SystemExit(f"GitHub API request failed after {retries} attempts: {last_error}")


def build_query(years: list, now: datetime) -> str:
    blocks = []
    for year in years:
        start = f"{year}-01-01T00:00:00Z"
        end = now.strftime("%Y-%m-%dT%H:%M:%SZ") if year == now.year else f"{year}-12-31T23:59:59Z"
        blocks.append(
            f"""
        y{year}: contributionsCollection(from: "{start}", to: "{end}") {{
          totalCommitContributions
          contributionCalendar {{
            weeks {{ contributionDays {{ date contributionCount }} }}
          }}
          commitContributionsByRepository(maxRepositories: 100) {{
            contributions {{ totalCount }}
            repository {{
              nameWithOwner
              languages(first: 8, orderBy: {{field: SIZE, direction: DESC}}) {{
                edges {{ size node {{ name }} }}
              }}
            }}
          }}
        }}"""
        )
    return f"""
    query($login: String!) {{
      user(login: $login) {{
        login
        name
        createdAt
        repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100,
                     orderBy: {{field: STARGAZERS, direction: DESC}}) {{
          totalCount
          nodes {{ stargazerCount }}
        }}
        pullRequests {{ totalCount }}
        issues {{ totalCount }}
        repositoriesContributedTo(first: 1,
            contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) {{ totalCount }}
        {''.join(blocks)}
      }}
    }}"""


def fetch_stats(login: str, token: str) -> Stats:
    now = datetime.now(timezone.utc)
    head = graphql("query($login:String!){ user(login:$login){ createdAt } }", {"login": login}, token)
    if not head.get("user"):
        raise SystemExit(f"GitHub user '{login}' was not found.")
    created = datetime.strptime(head["user"]["createdAt"][:10], "%Y-%m-%d").date()
    years = list(range(created.year, now.year + 1))

    user = graphql(build_query(years, now), {"login": login}, token)["user"]

    commits = 0
    day_counts: dict = {}
    weights: dict = defaultdict(float)
    for year in years:
        block = user.get(f"y{year}")
        if not block:
            continue
        commits += block["totalCommitContributions"]
        for week in block["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                day_counts[date.fromisoformat(day["date"])] = day["contributionCount"]
        for item in block["commitContributionsByRepository"]:
            edges = item["repository"]["languages"]["edges"]
            total_size = sum(edge["size"] for edge in edges)
            if not total_size:
                continue
            repo_commits = item["contributions"]["totalCount"]
            for edge in edges:
                weights[edge["node"]["name"]] += repo_commits * edge["size"] / total_size

    return Stats(
        login=user["login"],
        name=user.get("name") or user["login"],
        created=created,
        stars=sum(node["stargazerCount"] for node in user["repositories"]["nodes"]),
        commits=commits,
        prs=user["pullRequests"]["totalCount"],
        issues=user["issues"]["totalCount"],
        repos=user["repositories"]["totalCount"],
        contributed_to=user["repositoriesContributedTo"]["totalCount"],
        languages=sorted(weights.items(), key=lambda kv: kv[1], reverse=True),
        days=sorted(day_counts.items()),
    )


def demo_stats(today: date) -> Stats:
    """Made-up numbers that only exist to preview the design. Never commit cards drawn from them."""
    rng = random.Random(7)
    start = date(2024, 1, 26)
    days = []
    current = start
    while current <= today:
        in_streak = today - timedelta(days=25) <= current <= today - timedelta(days=1)
        if in_streak:
            count = rng.randint(1, 5)
        elif current == today:
            count = 0
        else:
            count = rng.choice([0, 0, 0, 0, 1, 2, 3, 0, 0, 5, 0, 0, 0, 1])
        days.append((current, count))
        current += timedelta(days=1)
    return Stats(
        login="Kortzyy", name="Kurt Russel Zarate", created=start, stars=16, commits=204,
        prs=5, issues=0, repos=14, contributed_to=21,
        languages=[("Dart", 34.0), ("HTML", 28.0), ("C#", 14.0), ("Python", 11.0), ("PHP", 8.0),
                   ("R", 4.0), ("CSS", 3.0), ("JavaScript", 2.0)],
        days=days,
    )


# ----------------------------------------------------------------------------
# Calculations
# ----------------------------------------------------------------------------
def compute_streaks(days: list):
    """Return (current, current_range, longest, longest_range). Ranges are (start, end) or None."""
    longest, longest_range = 0, None
    run, run_start = 0, None
    for day, count in days:
        if count > 0:
            if run == 0:
                run_start = day
            run += 1
            if run > longest:
                longest, longest_range = run, (run_start, day)
        else:
            run = 0

    index = len(days) - 1
    if index >= 0 and days[index][1] == 0:
        index -= 1  # nothing yet today: the streak is still alive until tomorrow
    current, current_end, current_start = 0, None, None
    while index >= 0 and days[index][1] > 0:
        current += 1
        current_end = current_end or days[index][0]
        current_start = days[index][0]
        index -= 1
    current_range = (current_start, current_end) if current else None
    return current, current_range, longest, longest_range


def weekly_totals(days: list, today: date, weeks: int = 52) -> list:
    """[(first day of the week, contributions)] for the last `weeks` weeks, oldest first."""
    counts = dict(days)
    first = today - timedelta(days=weeks * 7 - 1)
    result = []
    for i in range(weeks):
        week_start = first + timedelta(days=i * 7)
        total = sum(counts.get(week_start + timedelta(days=d), 0) for d in range(7))
        result.append((week_start, total))
    return result


def language_shares(weights: list, top: int = 5) -> list:
    """[(name, integer percent)] without the excluded languages, the rest folded into 'Other'. Sums to 100."""
    excluded = {name.lower() for name in EXCLUDED_LANGUAGES}
    weights = [(name, weight) for name, weight in weights if name.lower() not in excluded and weight > 0]
    total = sum(weight for _, weight in weights)
    if total <= 0:
        return []
    entries = list(weights[:top])
    other = sum(weight for _, weight in weights[top:])
    if other / total * 100 >= 0.5:
        entries.append(("Other", other))
    raw = [weight / total * 100 for _, weight in entries]
    floors = [int(value) for value in raw]
    remainder = 100 - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
    for i in order[:remainder]:
        floors[i] += 1
    return [(entries[i][0], floors[i]) for i in range(len(entries)) if floors[i] > 0]


def fmt_int(value: int) -> str:
    return f"{int(value):,}"


def fmt_day(day: date, with_year: bool = False) -> str:
    text = f"{MONTHS[day.month - 1]} {day.day}"
    return f"{text}, {day.year}" if with_year else text


def fmt_range(span, today: date) -> str:
    start, end = span
    if start == end:
        return fmt_day(start, start.year != today.year)
    if start.year == end.year == today.year:
        return f"{fmt_day(start)} – {fmt_day(end)}"
    if start.year == end.year:
        return f"{fmt_day(start)} – {fmt_day(end, True)}"
    return f"{fmt_day(start, True)} – {fmt_day(end, True)}"


def plural(value: int, word: str) -> str:
    return f"{fmt_int(value)} {word}{'' if value == 1 else 's'}"


# ----------------------------------------------------------------------------
# Cards
# ----------------------------------------------------------------------------
CARD_WIDTH = 410        # two of these fit side by side on the desktop README (831px wide)
WIDE_WIDTH = 824        # the width of two cards and the space between them
PHONE_WIDTH = 410       # phone version of the wide card: shown at the same scale as the other cards
CELL_HEIGHT = 88
LANGUAGE_ROW = 38


def overview_metrics(stats: Stats) -> list:
    metrics = [
        ("Total stars", stats.stars),
        ("Commits", stats.commits),
        ("Pull requests", stats.prs),
        ("Issues opened", stats.issues),
        ("Public repos", stats.repos),
        ("Contributed to", stats.contributed_to),
    ]
    return [(label, value) for label, value in metrics if value]  # a stat of 0 is left out


def overview_height(stats: Stats) -> int:
    rows = max(1, (len(overview_metrics(stats)) + 1) // 2)
    return HEADER_LINE + rows * CELL_HEIGHT + 8


def languages_height(stats: Stats) -> int:
    rows = max(1, len(language_shares(stats.languages)))
    return HEADER_LINE + 12 + rows * LANGUAGE_ROW + 54


def render_overview(stats: Stats, theme: dict, height: int) -> str:
    metrics = overview_metrics(stats)
    summary = ", ".join(f"{label}: {fmt_int(value)}" for label, value in metrics) or "No public activity yet"
    svg = Svg(CARD_WIDTH, height, f"GitHub overview for {stats.login}", summary)
    card_frame(svg, theme)
    card_header(svg, theme, "GitHub overview", f"@{stats.login}")
    if not metrics:
        svg.text(face("sans400"), PAD, HEADER_LINE + 44, "No public activity yet", 15, theme["muted"])
        return svg.render()

    column = (CARD_WIDTH - 2 * PAD) / 2
    rows = (len(metrics) + 1) // 2
    cell = (height - HEADER_LINE - 8) / rows  # rows share the card's height evenly
    for i, (label, value) in enumerate(metrics):
        col, row = i % 2, i // 2
        x = PAD + col * column + (20 if col else 0)
        top = HEADER_LINE + row * cell + (cell - CELL_HEIGHT) / 2
        svg.label(x, top + 31, label, theme["muted"])
        svg.text(face("sans600"), x, top + 69, fmt_int(value), 32, theme["text"], tracking=-0.02)
    middle = PAD + column
    svg.line(middle, HEADER_LINE, middle, HEADER_LINE + rows * cell - 12, theme["line"])
    for row in range(1, rows):
        y = HEADER_LINE + row * cell
        svg.line(PAD, y, CARD_WIDTH - PAD, y, theme["line"])
    return svg.render()


def render_languages(stats: Stats, theme: dict, height: int) -> str:
    shares = language_shares(stats.languages)
    excluded = " and ".join(EXCLUDED_LANGUAGES)
    desc = (", ".join(f"{name} {percent}%" for name, percent in shares) or "No language data yet")
    desc += f". Weighted by commits. {excluded} are left out."
    svg = Svg(CARD_WIDTH, height, f"Top languages by commits for {stats.login}", desc)
    card_frame(svg, theme)
    card_header(svg, theme, "Top languages", "by commits")

    sans, mono = face("sans400"), face("mono500")
    if not shares:
        svg.text(sans, PAD, HEADER_LINE + 44, "No language data yet", 15, theme["muted"])
    track = CARD_WIDTH - 2 * PAD
    peak = max((percent for _, percent in shares), default=1)
    for i, (name, percent) in enumerate(shares):
        top = HEADER_LINE + 12 + i * LANGUAGE_ROW
        label = sans.fit(name, 16, track - 60)
        svg.text(sans, PAD, top + 21, label, 16, theme["text"] if name != "Other" else theme["muted"])
        svg.text(mono, CARD_WIDTH - PAD, top + 21, f"{percent}%", 14, theme["muted"], anchor="end")
        bar_y = top + 29
        svg.add(f'<rect x="{PAD}" y="{bar_y}" width="{track}" height="2" rx="1" fill="{theme["line"]}"/>')
        filled = max(2.0, track * percent / peak)
        color = theme["blue"] if name != "Other" else theme["muted"]
        svg.add(f'<rect x="{PAD}" y="{bar_y}" width="{filled:.1f}" height="2" rx="1" fill="{color}"/>')
    svg.line(PAD, height - 46, CARD_WIDTH - PAD, height - 46, theme["line"])
    svg.label(PAD, height - 20, f"Leaves out {excluded}", theme["muted"])
    return svg.render()


def streak_columns(stats: Stats, today: date) -> list:
    """[(label, value, note)] for the streak card. A value of 0 is left out."""
    current, current_range, longest, longest_range = compute_streaks(stats.days)
    total = sum(count for _, count in stats.days)
    first_day = next((day for day, count in stats.days if count > 0), stats.created)
    columns = [
        ("Total contributions", total, f"Since {fmt_day(first_day, True)}"),
        ("Current streak", current, fmt_range(current_range, today) if current_range else ""),
        ("Longest streak", longest, fmt_range(longest_range, today) if longest_range else ""),
    ]
    return [column for column in columns if column[1]]


def streak_desc(stats: Stats, today: date, columns: list, weeks: list) -> str:
    parts = []
    for label, value, note in columns:
        unit = "" if label == "Total contributions" else (" day" if value == 1 else " days")
        parts.append(f"{label}: {fmt_int(value)}{unit} ({note})")
    year_total = sum(count for _, count in weeks)
    if year_total:
        parts.append(f"{plural(year_total, 'contribution')} in the last 12 months")
    return ". ".join(parts) + "." if parts else "No contributions yet."


def week_bars(svg: Svg, theme: dict, weeks: list, x0: float, x1: float, top: float, bottom: float,
              bar: float, label_every: int, label_size: float) -> None:
    """Weekly contribution columns with month names underneath."""
    peak = max((count for _, count in weeks), default=0) or 1
    step = (x1 - x0 - bar) / (len(weeks) - 1)
    svg.line(x0, bottom + 0.5, x1, bottom + 0.5, theme["line"])
    month_seen = 0
    previous_month = None
    for i, (week_start, count) in enumerate(weeks):
        x = x0 + i * step
        if count:
            h = max(2.0, (bottom - top) * count / peak)
            svg.add(f'<rect x="{x:.1f}" y="{bottom - h:.1f}" width="{bar:g}" height="{h:.1f}" rx="1" '
                    f'fill="{theme["blue"]}"/>')
        week_end = week_start + timedelta(days=6)
        month = week_end.month if week_end.day <= 7 else None
        if month and month != previous_month and i > 0:
            if month_seen % label_every == 0 and x < x1 - 24:
                svg.label(x, bottom + 23, MONTHS[month - 1], theme["muted"], size=label_size)
            month_seen += 1
            previous_month = month


def render_streak(stats: Stats, theme: dict, today: date) -> str:
    columns = streak_columns(stats, today)
    weeks = weekly_totals(stats.days, today)
    year_total = sum(count for _, count in weeks)
    stats_bottom = HEADER_LINE + 116
    height = stats_bottom + (150 if year_total else 8)
    svg = Svg(WIDE_WIDTH, height, f"Contribution streak for {stats.login}", streak_desc(stats, today, columns, weeks))
    card_frame(svg, theme)
    card_header(svg, theme, "Contributions", f"@{stats.login}")

    if columns:
        width = (WIDE_WIDTH - 2 * PAD) / len(columns)
        for i, (label, value, note) in enumerate(columns):
            x = PAD + i * width + (24 if i else 0)
            svg.label(x, HEADER_LINE + 32, label, theme["muted"])
            number_width = svg.text(face("sans600"), x, HEADER_LINE + 77, fmt_int(value), 38, theme["text"],
                                    tracking=-0.02)
            if label != "Total contributions":
                svg.text(face("sans400"), x + number_width + 8, HEADER_LINE + 77,
                         "day" if value == 1 else "days", 16, theme["muted"])
            if note:
                svg.label(x, HEADER_LINE + 101, note, theme["muted"], size=12)
            if i:
                svg.line(PAD + i * width, HEADER_LINE, PAD + i * width, stats_bottom, theme["line"])
    else:
        svg.text(face("sans400"), PAD, HEADER_LINE + 60, "No contributions yet", 15, theme["muted"])

    if year_total:
        svg.line(PAD, stats_bottom, WIDE_WIDTH - PAD, stats_bottom, theme["line"])
        svg.label(PAD, stats_bottom + 32, "Last 12 months", theme["muted"])
        svg.label(WIDE_WIDTH - PAD, stats_bottom + 32, plural(year_total, "contribution"), theme["muted"],
                  anchor="end")
        week_bars(svg, theme, weeks, PAD, WIDE_WIDTH - PAD, stats_bottom + 48, height - 46, 7, 1, 12)
    return svg.render()


def render_streak_mobile(stats: Stats, theme: dict, today: date) -> str:
    columns = streak_columns(stats, today)
    weeks = weekly_totals(stats.days, today)
    year_total = sum(count for _, count in weeks)
    row = 80
    stats_bottom = HEADER_LINE + max(1, len(columns)) * row
    height = stats_bottom + (150 if year_total else 8)
    svg = Svg(PHONE_WIDTH, height, f"Contribution streak for {stats.login}", streak_desc(stats, today, columns, weeks))
    card_frame(svg, theme)
    card_header(svg, theme, "Contributions", f"@{stats.login}")

    if not columns:
        svg.text(face("sans400"), PAD, HEADER_LINE + 44, "No contributions yet", 15, theme["muted"])
    for i, (label, value, note) in enumerate(columns):
        top = HEADER_LINE + i * row
        svg.label(PAD, top + 34, label, theme["muted"])
        if note:
            svg.label(PAD, top + 57, note, theme["muted"], size=12)
        unit = "" if label == "Total contributions" else (" day" if value == 1 else " days")
        if unit:
            unit_width = svg.text(face("sans400"), PHONE_WIDTH - PAD, top + 52, unit.strip(), 16,
                                  theme["muted"], anchor="end")
            svg.text(face("sans600"), PHONE_WIDTH - PAD - unit_width - 6, top + 52, fmt_int(value), 34,
                     theme["text"], anchor="end", tracking=-0.02)
        else:
            svg.text(face("sans600"), PHONE_WIDTH - PAD, top + 52, fmt_int(value), 34, theme["text"],
                     anchor="end", tracking=-0.02)
        if i:
            svg.line(PAD, top, PHONE_WIDTH - PAD, top, theme["line"])

    if year_total:
        svg.line(PAD, stats_bottom, PHONE_WIDTH - PAD, stats_bottom, theme["line"])
        svg.label(PAD, stats_bottom + 32, "Last 12 months", theme["muted"])
        svg.label(PHONE_WIDTH - PAD, stats_bottom + 32, plural(year_total, "contribution"), theme["muted"],
                  anchor="end")
        week_bars(svg, theme, weeks, PAD, PHONE_WIDTH - PAD, stats_bottom + 48, height - 48, 4, 3, 13)
    return svg.render()


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------
def write_cards(stats: Stats, out_dir: Path, today: date) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    pair_height = max(overview_height(stats), languages_height(stats))  # side by side, so the same height
    for name, theme in THEMES.items():
        files = {
            f"overview-{name}.svg": render_overview(stats, theme, pair_height),
            f"languages-{name}.svg": render_languages(stats, theme, pair_height),
            f"streak-{name}.svg": render_streak(stats, theme, today),
            f"streak-mobile-{name}.svg": render_streak_mobile(stats, theme, today),
        }
        for filename, content in files.items():
            (out_dir / filename).write_text(content, encoding="utf-8")
            print(f"wrote {out_dir / filename}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--login", default=os.environ.get("GH_LOGIN", ""), help="GitHub username")
    parser.add_argument("--out", default="assets/cards", help="output folder for the SVG files")
    parser.add_argument("--demo", action="store_true", help="draw made-up sample numbers instead of calling GitHub")
    args = parser.parse_args()

    today = datetime.now(timezone.utc).date()
    if args.demo:
        stats = demo_stats(today)
    else:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise SystemExit("Missing GITHUB_TOKEN (or GH_TOKEN). Use --demo to preview with sample data.")
        if not args.login:
            raise SystemExit("Missing --login (or GH_LOGIN).")
        stats = fetch_stats(args.login, token)
    write_cards(stats, Path(args.out), today)


if __name__ == "__main__":
    main()
