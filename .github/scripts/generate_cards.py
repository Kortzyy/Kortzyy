#!/usr/bin/env python3
"""
Draw the GitHub profile cards (overview, languages, streak) as SVG files.

Standard library only: no third-party packages and no external card services.
Data comes from the GitHub GraphQL API (needs GITHUB_TOKEN), or from built-in
sample data when you pass --demo (no network needed, previews only).

The cards show the same numbers and the same words as before; only the look
changed. Text is drawn as outlines of IBM Plex Sans and JetBrains Mono, read
from card_glyphs.json next to this script, so the cards look the same in every
browser. Icons are Lucide icons read from assets/icons/lucide.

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
import math
import os
import random
import re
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
ICON_DIR = Path(__file__).resolve().parents[2] / "assets" / "icons" / "lucide"

# ----------------------------------------------------------------------------
# Design tokens: the same palette as the portfolio (kortzy.vercel.app)
# ----------------------------------------------------------------------------
THEMES = {
    "dark": {
        "bg": "#0C0C0E", "text": "#FAFAFA", "muted": "#A1A1AA", "line": "#27272A",
        "blue": "#2563EB", "blue_text": "#60A5FA", "green": "#4ADE80",
    },
    "light": {
        "bg": "#FAFAF8", "text": "#0C0C0E", "muted": "#52525B", "line": "#E4E4E2",
        "blue": "#2C59D9", "blue_text": "#2C59D9", "green": "#1F7A43",
    },
}

PAD = 24               # inner padding of every card
RADIUS = 6             # corner radius of every card
HEADER_LINE = 60       # y of the thin line under a card's title
LABEL_TRACKING = 0.08  # letter spacing of the small monospace labels, in em
ICON = 16              # every icon is drawn in a 16px box
ICON_STROKE = 1.75     # Lucide line weight, in its 24px grid
TILE = 32              # the thin square an icon sits in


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


def load_faces(path: Path = GLYPH_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return {key: Face(key, value) for key, value in data["fonts"].items()}


FACES: dict = {}


def face(key: str) -> Face:
    if not FACES:
        FACES.update(load_faces())
    return FACES[key]


# ----------------------------------------------------------------------------
# Icons
# ----------------------------------------------------------------------------
ICONS: dict = {}


def lucide(name: str) -> str:
    """The shapes of one Lucide icon (24px grid), read from assets/icons/lucide."""
    if name not in ICONS:
        source = (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8")
        shapes = re.findall(r"<(?:path|circle|rect|line|polyline|polygon|ellipse)\b[^>]*/>", source)
        ICONS[name] = "".join(re.sub(r"\s+", " ", shape) for shape in shapes)
    return ICONS[name]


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


def build_query(years: list[int], now: datetime) -> str:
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
    day_counts: dict[date, int] = {}
    weights: dict[str, float] = defaultdict(float)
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
    """Sample data that only exists to preview the design."""
    rng = random.Random(7)
    start = date(2024, 1, 26)
    days = []
    current = start
    while current <= today:
        in_streak = date(today.year, 11, 23) <= current <= today - timedelta(days=1)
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
                   ("CSS", 3.0), ("JavaScript", 2.0)],
        days=days,
    )


# ----------------------------------------------------------------------------
# Calculations
# ----------------------------------------------------------------------------
def compute_streaks(days: list, today: date):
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
        index -= 1  # today has nothing yet, the streak may still be alive
    current, current_end, current_start = 0, None, None
    while index >= 0 and days[index][1] > 0:
        current += 1
        current_end = current_end or days[index][0]
        current_start = days[index][0]
        index -= 1
    current_range = (current_start, current_end) if current else None
    return current, current_range, longest, longest_range


def weekly_totals(days: list, weeks: int = 52) -> list:
    counts = [count for _, count in days][-weeks * 7:]
    counts = [0] * (weeks * 7 - len(counts)) + counts
    return [sum(counts[i * 7:(i + 1) * 7]) for i in range(weeks)]


def language_shares(weights: list, top: int = 5) -> list:
    """[(name, integer percent)] with the long tail folded into 'Other'. Sums to 100."""
    total = sum(weight for _, weight in weights)
    if total <= 0:
        return []
    main = weights[:top]
    other = sum(weight for _, weight in weights[top:])
    entries = [(name, weight) for name, weight in main]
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
    if not span:
        return "No active streak"
    start, end = span
    if start.year == end.year == today.year:
        return f"{fmt_day(start)} – {fmt_day(end)}"
    return f"{fmt_day(start, True)} – {fmt_day(end, True)}"


def esc(value) -> str:
    return escape(str(value), {'"': "&quot;"})


def smooth_path(points: list, top: float, bottom: float) -> str:
    """Catmull-Rom spline converted to cubic Beziers, clamped so it never leaves the chart."""
    if len(points) < 2:
        return ""

    def clamp(y):
        return max(top, min(bottom, y))

    d = [f"M{points[0][0]:.1f},{points[0][1]:.1f}"]
    for i in range(len(points) - 1):
        p0 = points[i - 1] if i > 0 else points[i]
        p1, p2 = points[i], points[i + 1]
        p3 = points[i + 2] if i + 2 < len(points) else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, clamp(p1[1] + (p2[1] - p0[1]) / 6))
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, clamp(p2[1] - (p3[1] - p1[1]) / 6))
        d.append(f"C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return " ".join(d)




# ----------------------------------------------------------------------------
# Drawing
# ----------------------------------------------------------------------------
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

    def define(self, key: str, markup: str) -> None:
        self.defs[key] = markup

    def _glyph_ref(self, font: Face, ch: str) -> str:
        gid = f"{font.key}-{ord(ch):x}"
        if gid not in self.defs:
            self.defs[gid] = f'<path id="{gid}" d="{font.glyphs[ch][1]}"/>'
        return gid

    def text(self, font: Face, x: float, y: float, content, size: float, fill: str,
             anchor: str = "start", tracking: float = 0.0) -> float:
        """Draw content with its baseline at y, exactly as given (no change of case). Returns the width in px."""
        content = font.known(str(content))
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

    def label(self, x: float, y: float, content, fill: str, size: float = 12.5, anchor: str = "start",
              tracking: float = LABEL_TRACKING) -> float:
        """Small monospace label, the portfolio's signature detail."""
        return self.text(face("mono500"), x, y, content, size, fill, anchor, tracking)

    def line(self, x1: float, y1: float, x2: float, y2: float, color: str) -> None:
        # Offset by half a pixel so a 1px line lands on whole pixels and stays sharp.
        if y1 == y2:
            y1 = y2 = round(y1) + 0.5
        if x1 == x2:
            x1 = x2 = round(x1) + 0.5
        self.add(f'<path d="M{x1:g} {y1:g}L{x2:g} {y2:g}" stroke="{color}" stroke-width="1"/>')

    def icon(self, name: str, x: float, y: float, color: str, size: float = ICON) -> None:
        """A Lucide icon in a size x size box with its top-left corner at (x, y)."""
        scale = size / 24
        self.add(f'<g transform="translate({x:.2f} {y:.2f}) scale({scale:.4f})" fill="none" stroke="{color}" '
                 f'stroke-width="{ICON_STROKE}" stroke-linecap="round" stroke-linejoin="round">{lucide(name)}</g>')

    def render(self) -> str:
        defs = "".join(self.defs[key] for key in sorted(self.defs))
        style = f"<style>{self.style}</style>" if self.style else ""
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{self.width:g}" height="{self.height:g}" viewBox="0 0 {self.width:g} {self.height:g}" '
            f'role="img" aria-labelledby="t d">\n'
            f'<title id="t">{esc(self.title)}</title>\n'
            f'<desc id="d">{esc(self.desc)}</desc>\n'
            f"{style}<defs>{defs}</defs>\n"
            + "\n".join(self.parts)
            + "\n</svg>\n"
        )


def card_frame(svg: Svg, theme: dict) -> None:
    """Background, hairline border and rounded corners shared by every card."""
    svg.add(f'<rect x="0.5" y="0.5" width="{svg.width - 1:g}" height="{svg.height - 1:g}" rx="{RADIUS}" '
            f'fill="{theme["bg"]}" stroke="{theme["line"]}"/>')


def card_header(svg: Svg, theme: dict, title: str, meta: str = "", icon: str = "") -> None:
    """Icon and title on the left, a small monospace note on the right, and a thin line under them."""
    x = PAD
    if icon:
        svg.icon(icon, PAD, 24, theme["blue_text"])
        x += ICON + 10
    svg.text(face("sans600"), x, 38, title, 18, theme["text"], tracking=-0.01)
    if meta:
        svg.label(svg.width - PAD, 37, meta, theme["muted"], anchor="end", tracking=0.02)
    svg.line(PAD, HEADER_LINE, svg.width - PAD, HEADER_LINE, theme["line"])


def tile(svg: Svg, theme: dict, x: float, y: float, icon: str) -> None:
    """A Lucide icon centred in a thin square."""
    svg.add(f'<rect x="{x + 0.5:g}" y="{y + 0.5:g}" width="{TILE - 1}" height="{TILE - 1}" rx="4" '
            f'fill="none" stroke="{theme["line"]}"/>')
    svg.icon(icon, x + (TILE - ICON) / 2, y + (TILE - ICON) / 2, theme["text"])


# ----------------------------------------------------------------------------
# Cards
# ----------------------------------------------------------------------------
CARD_WIDTH = 410     # two of these fit side by side on the desktop README (831px wide)
WIDE_WIDTH = 824     # the width of two cards and the space between them
PHONE_WIDTH = 410    # phone version of the wide card, shown at the same scale as the other cards
PAIR_HEIGHT = 252    # the overview and languages cards sit side by side, so they share one height
LANGUAGE_SHADES = [1.0, 0.75, 0.55, 0.4, 0.3]  # one blue, lighter for each next language


def render_overview(stats: Stats, theme: dict) -> str:
    width, height = CARD_WIDTH, PAIR_HEIGHT
    metrics = [
        ("Total Stars", stats.stars, "star"),
        ("Total Commits", stats.commits, "git-commit-horizontal"),
        ("Pull Requests", stats.prs, "git-pull-request"),
        ("Issues Opened", stats.issues, "circle-dot"),
        ("Public Repos", stats.repos, "book-marked"),
        ("Contributed To", stats.contributed_to, "network"),
    ]
    summary = ", ".join(f"{label}: {fmt_int(value)}" for label, value, _ in metrics)
    svg = Svg(width, height, f"GitHub overview for {stats.login}", summary)
    card_frame(svg, theme)
    card_header(svg, theme, "GitHub Overview", f"@{stats.login}", icon="chart-column")
    for i, (label, value, icon) in enumerate(metrics):
        x = PAD + (i % 2) * 186
        y = HEADER_LINE + 24 + (i // 2) * 54
        tile(svg, theme, x, y, icon)
        svg.text(face("sans600"), x + TILE + 14, y + 14, fmt_int(value), 21, theme["text"], tracking=-0.01)
        svg.text(face("sans400"), x + TILE + 14, y + 33, label, 14, theme["muted"])
    return svg.render()


def shade(theme: dict, index: int, name: str):
    """(colour, opacity) of one language in the bar and the legend."""
    if name == "Other":
        return theme["muted"], 0.45
    return theme["blue"], LANGUAGE_SHADES[min(index, len(LANGUAGE_SHADES) - 1)]


def render_languages(stats: Stats, theme: dict) -> str:
    width, height = CARD_WIDTH, PAIR_HEIGHT
    shares = language_shares(stats.languages)
    desc = ", ".join(f"{name} {percent}%" for name, percent in shares) or "No language data yet"
    svg = Svg(width, height, f"Top languages by commits for {stats.login}", desc)
    card_frame(svg, theme)
    card_header(svg, theme, "Top Languages", "by commits", icon="code")
    sans, mono = face("sans400"), face("mono500")

    if not shares:
        svg.text(sans, width / 2, 150, "No commit data yet", 14, theme["muted"], anchor="middle")
        return svg.render()

    bar_x, bar_y, bar_w, bar_h = PAD, HEADER_LINE + 24, width - 2 * PAD, 8
    svg.define("zz-bar", f'<clipPath id="bar"><rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" '
                         f'rx="{bar_h / 2:g}"/></clipPath>')
    svg.add(f'<rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="{bar_h / 2:g}" fill="{theme["line"]}"/>')
    segments, cursor = [], bar_x
    for i, (name, percent) in enumerate(shares):
        color, opacity = shade(theme, i, name)
        seg = bar_w * percent / 100
        gap = 2 if i < len(shares) - 1 else 0
        segments.append(f'<rect x="{cursor:.1f}" y="{bar_y}" width="{max(seg - gap, 1):.1f}" height="{bar_h}" '
                        f'fill="{color}" fill-opacity="{opacity:g}"/>')
        cursor += seg
    svg.add('<g clip-path="url(#bar)">' + "".join(segments) + "</g>")

    rows = 3
    for i, (name, percent) in enumerate(shares[:rows * 2]):
        col, row = divmod(i, rows)
        x = PAD + col * 186
        y = bar_y + 44 + row * 32
        color, opacity = shade(theme, i, name)
        label = name if len(name) <= 13 else name[:12] + "…"
        svg.add(f'<circle cx="{x + 4}" cy="{y - 5}" r="4" fill="{color}" fill-opacity="{opacity:g}"/>')
        svg.text(sans, x + 16, y, label, 16, theme["text"])
        svg.text(mono, x + 172, y, f"{percent}%", 13.5, theme["muted"], anchor="end")
    svg.line(PAD, height - 46, width - PAD, height - 46, theme["line"])
    svg.text(sans, PAD, height - 20, "Weighted by commits across public repositories", 13, theme["muted"])
    return svg.render()


def streak_numbers(stats: Stats, today: date) -> dict:
    current, current_range, longest, longest_range = compute_streaks(stats.days, today)
    total = sum(count for _, count in stats.days)
    first_day = next((day for day, count in stats.days if count > 0), stats.created)
    weeks = weekly_totals(stats.days)
    return {
        "current": current, "current_range": current_range, "longest": longest, "longest_range": longest_range,
        "total": total, "total_range": f"{fmt_day(first_day, True)} – Present",
        "weeks": weeks, "last_year_total": sum(weeks),
    }


def streak_desc(n: dict) -> str:
    return (f"{fmt_int(n['total'])} total contributions. Current streak {n['current']} days. "
            f"Longest streak {n['longest']} days. {fmt_int(n['last_year_total'])} contributions in the last 12 months.")


def streak_ring(svg: Svg, theme: dict, cx: float, cy: float, radius: float, n: dict, flame: float,
                number_size: float, number_y: float) -> None:
    """Thin ring that fills up as the current streak gets closer to the longest one."""
    circumference = 2 * math.pi * radius
    progress = min(1.0, n["current"] / n["longest"]) if n["longest"] else 0
    svg.add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius}" fill="none" stroke="{theme["line"]}" stroke-width="3"/>')
    if progress > 0:
        svg.add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius}" fill="none" stroke="{theme["blue"]}" '
                f'stroke-width="3" stroke-linecap="round" '
                f'stroke-dasharray="{progress * circumference:.1f} {circumference:.1f}" '
                f'transform="rotate(-90 {cx:.1f} {cy:.1f})"/>')
    svg.icon("flame", cx - flame / 2, cy - radius * 0.62 - flame / 2, theme["blue_text"], size=flame)
    svg.text(face("sans600"), cx, number_y, n["current"], number_size, theme["text"], anchor="middle",
             tracking=-0.02)


def activity_chart(svg: Svg, theme: dict, weeks: list, x0: float, x1: float, top: float, bottom: float) -> None:
    """Weekly contributions over the last 12 months as one thin line."""
    peak = max(max(weeks), 1)
    step = (x1 - x0) / (len(weeks) - 1)
    points = [(x0 + i * step, bottom - (value / peak) * (bottom - top)) for i, value in enumerate(weeks)]
    for gy in (top, (top + bottom) / 2, bottom):
        gy = round(gy) + 0.5
        svg.add(f'<path d="M{x0:g} {gy:g}H{x1:g}" stroke="{theme["line"]}" stroke-dasharray="2 4"/>')
    svg.define("zz-area", f'<linearGradient id="area" x1="0" y1="0" x2="0" y2="1">'
                          f'<stop offset="0" stop-color="{theme["blue"]}" stop-opacity="0.18"/>'
                          f'<stop offset="1" stop-color="{theme["blue"]}" stop-opacity="0"/></linearGradient>')
    line = smooth_path(points, top, bottom)
    svg.add(f'<path d="{line} L{x1:g} {bottom:g} L{x0:g} {bottom:g} Z" fill="url(#area)"/>')
    svg.add(f'<path d="{line}" fill="none" stroke="{theme["blue"]}" stroke-width="1.5" '
            f'stroke-linecap="round" stroke-linejoin="round"/>')
    end_x, end_y = points[-1]
    svg.add(f'<circle cx="{end_x:.1f}" cy="{end_y:.1f}" r="5" fill="{theme["blue"]}" fill-opacity="0.2"/>')
    svg.add(f'<circle cx="{end_x:.1f}" cy="{end_y:.1f}" r="2.5" fill="{theme["blue"]}"/>')


def render_streak(stats: Stats, theme: dict, today: date) -> str:
    width, height = WIDE_WIDTH, 300
    n = streak_numbers(stats, today)
    svg = Svg(width, height, f"Contribution streak for {stats.login}", streak_desc(n))
    card_frame(svg, theme)
    sans600 = face("sans600")

    col = width / 3
    centers = [col / 2, col * 1.5, col * 2.5]
    for x in (col, col * 2):
        svg.line(x, 28, x, 176, theme["line"])

    # Column 1: total contributions
    svg.text(sans600, centers[0], 100, fmt_int(n["total"]), 38, theme["text"], anchor="middle", tracking=-0.02)
    svg.text(sans600, centers[0], 148, "Total Contributions", 15, theme["text"], anchor="middle")
    svg.label(centers[0], 172, n["total_range"], theme["muted"], size=12, anchor="middle", tracking=0.02)

    # Column 2: current streak in a ring
    streak_ring(svg, theme, centers[1], 82, 40, n, 16, 28, 98)
    svg.text(sans600, centers[1], 148, "Current Streak", 15, theme["blue_text"], anchor="middle")
    svg.label(centers[1], 172, fmt_range(n["current_range"], today), theme["muted"], size=12, anchor="middle",
              tracking=0.02)

    # Column 3: longest streak
    svg.text(sans600, centers[2], 100, n["longest"], 38, theme["text"], anchor="middle", tracking=-0.02)
    svg.text(sans600, centers[2], 148, "Longest Streak", 15, theme["text"], anchor="middle")
    svg.label(centers[2], 172, fmt_range(n["longest_range"], today), theme["muted"], size=12, anchor="middle",
              tracking=0.02)

    # Activity over the last 12 months
    svg.line(PAD, 200, width - PAD, 200, theme["line"])
    svg.label(PAD, 228, "ACTIVITY · LAST 12 MONTHS", theme["muted"], size=12)
    svg.text(face("sans400"), width - PAD, 228, f"{fmt_int(n['last_year_total'])} contributions", 13,
             theme["muted"], anchor="end")
    activity_chart(svg, theme, n["weeks"], PAD, width - PAD, 244, 276)
    return svg.render()


def render_streak_mobile(stats: Stats, theme: dict, today: date) -> str:
    """The streak card for phones: the three columns become three rows, in the same order."""
    width, row = PHONE_WIDTH, 88
    n = streak_numbers(stats, today)
    rows = [
        ("Total Contributions", fmt_int(n["total"]), n["total_range"], theme["text"]),
        ("Current Streak", None, fmt_range(n["current_range"], today), theme["blue_text"]),
        ("Longest Streak", n["longest"], fmt_range(n["longest_range"], today), theme["text"]),
    ]
    top = 6
    chart_top = top + 3 * row
    height = chart_top + 124
    svg = Svg(width, height, f"Contribution streak for {stats.login}", streak_desc(n))
    card_frame(svg, theme)
    sans600 = face("sans600")
    number_x = PAD + 44
    text_x = PAD + 106
    for i, (label, value, note, color) in enumerate(rows):
        y0 = top + i * row
        middle = y0 + row / 2
        if i:
            svg.line(PAD, y0, width - PAD, y0, theme["line"])
        if value is None:
            streak_ring(svg, theme, number_x, middle, 30, n, 13, 20, middle + 11)
        else:
            svg.text(sans600, number_x, middle + 10.5, value, 30, theme["text"], anchor="middle", tracking=-0.02)
        svg.text(sans600, text_x, middle - 3, label, 16, color)
        svg.label(text_x, middle + 19, note, theme["muted"], size=12.5, tracking=0.02)

    svg.line(PAD, chart_top, width - PAD, chart_top, theme["line"])
    svg.label(PAD, chart_top + 30, "ACTIVITY · LAST 12 MONTHS", theme["muted"], size=12)
    svg.text(face("sans400"), width - PAD, chart_top + 30, f"{fmt_int(n['last_year_total'])} contributions", 13,
             theme["muted"], anchor="end")
    activity_chart(svg, theme, n["weeks"], PAD, width - PAD, chart_top + 50, chart_top + 98)
    return svg.render()


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------
def write_cards(stats: Stats, out_dir: Path, today: date) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, theme in THEMES.items():
        files = {
            f"overview-{name}.svg": render_overview(stats, theme),
            f"languages-{name}.svg": render_languages(stats, theme),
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
    parser.add_argument("--demo", action="store_true", help="render sample data instead of calling GitHub")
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
