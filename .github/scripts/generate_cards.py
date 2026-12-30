#!/usr/bin/env python3
"""
Generate premium GitHub profile cards (overview, languages, streak) as SVG files.

Standard library only: no third-party packages and no external card services.
Data comes from the GitHub GraphQL API (needs GITHUB_TOKEN), or from built-in
sample data when you pass --demo (no network needed, handy for previews).

    python3 generate_cards.py --login Kortzyy --out assets
    python3 generate_cards.py --demo --out preview
"""
from __future__ import annotations

import argparse
import json
import math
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

# ----------------------------------------------------------------------------
# Design tokens (same palette as banner.svg: slate background, cyan and blue accents)
# ----------------------------------------------------------------------------
CARD_A, CARD_B = "#0F1117", "#1A1D2E"
BORDER = "#283248"
TEXT, TEXT2, MUTED = "#F8FAFC", "#94A3B8", "#7F90AB"
CYAN, CYAN2, CYAN3 = "#06B6D4", "#22D3EE", "#67E8F9"
BLUE, BLUE2, BLUE3 = "#3B82F6", "#60A5FA", "#93C5FD"
OTHER = "#475569"
LANG_COLORS = [CYAN2, BLUE, CYAN3, "#2563EB", BLUE3, "#0E7490"]

FONT_CSS = (
    ".s{font-family:'Inter','SF Pro Display','Segoe UI Variable Display','Segoe UI',"
    "system-ui,-apple-system,'Helvetica Neue',Roboto,Arial,sans-serif}"
    ".n{font-variant-numeric:tabular-nums}"
)

# 24x24 line icons (drawn with stroke, no fill)
ICON_STAR = '<path d="M12 3.4l2.6 5.3 5.8.85-4.2 4.1 1 5.8L12 16.7l-5.2 2.75 1-5.8-4.2-4.1 5.8-.85z"/>'
ICON_COMMIT = '<circle cx="12" cy="12" r="3.4"/><path d="M3 12h5.6M15.4 12H21"/>'
ICON_PR = ('<circle cx="6" cy="5.5" r="2.4"/><circle cx="6" cy="18.5" r="2.4"/>'
           '<circle cx="18" cy="18.5" r="2.4"/><path d="M6 8v8M18 16V11a4 4 0 0 0-4-4h-2.5"/>'
           '<path d="M14 4.5 11.5 7 14 9.5"/>')
ICON_ISSUE = '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5M12 16.4h.01"/>'
ICON_REPO = '<path d="M5 19V5.5A2.5 2.5 0 0 1 7.5 3H19v14H7.5A2.5 2.5 0 0 0 5 19.5 2.5 2.5 0 0 0 7.5 22H19"/>'
ICON_NETWORK = ('<circle cx="12" cy="5.5" r="2.4"/><circle cx="5.5" cy="18" r="2.4"/>'
                '<circle cx="18.5" cy="18" r="2.4"/><path d="M12 8v4m0 0-5.2 4.2M12 12l5.2 4.2"/>')
ICON_CHART = '<path d="M3 3v18h18"/><path d="M18 17V9M13 17V5M8 17v-3"/>'
ICON_FLAME = ('<path d="M12 2.8c.9 3.6 5.4 5.6 5.4 10.4a5.4 5.4 0 0 1-10.8 0c0-2.2 1.1-3.5 2.2-4.6'
              '.3 1.5 1 2.3 2 2.8C10.6 8.6 11.2 5.6 12 2.8z"/>')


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
# SVG building blocks
# ----------------------------------------------------------------------------
def card_open(width: int, height: int, title: str, desc: str, extra_defs: str = "") -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-labelledby="t d">
  <title id="t">{esc(title)}</title>
  <desc id="d">{esc(desc)}</desc>
  <defs>
    <linearGradient id="card" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{CARD_A}"/><stop offset="1" stop-color="{CARD_B}"/>
    </linearGradient>
    <radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0" stop-color="{CYAN}" stop-opacity="0.18"/><stop offset="1" stop-color="{CYAN}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glow2" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0" stop-color="{BLUE}" stop-opacity="0.16"/><stop offset="1" stop-color="{BLUE}" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="edge" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{CYAN}"/><stop offset="1" stop-color="{BLUE}"/>
    </linearGradient>
    <linearGradient id="rim" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{CYAN3}" stop-opacity="0.42"/>
      <stop offset="0.5" stop-color="{CYAN}" stop-opacity="0.16"/>
      <stop offset="1" stop-color="{BLUE}" stop-opacity="0.34"/>
    </linearGradient>
    <clipPath id="clip"><rect width="{width}" height="{height}" rx="20"/></clipPath>
    {extra_defs}
  </defs>
  <style>{FONT_CSS}</style>
  <g clip-path="url(#clip)">
    <rect width="{width}" height="{height}" fill="url(#card)"/>
    <ellipse cx="40" cy="0" rx="220" ry="150" fill="url(#glow)"/>
    <ellipse cx="{width}" cy="{height}" rx="240" ry="160" fill="url(#glow2)"/>
    <rect x="0" y="0" width="{width}" height="3" fill="url(#edge)"/>
  </g>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="19.5" fill="none" stroke="url(#rim)"/>
"""


def icon_tile(x: float, y: float, size: float, color: str, icon: str) -> str:
    scale = (size * 0.53) / 24
    offset = (size - 24 * scale) / 2
    return (
        f'<rect x="{x}" y="{y}" width="{size}" height="{size}" rx="{size * 0.3:.1f}" '
        f'fill="{color}" fill-opacity="0.13" stroke="{color}" stroke-opacity="0.34"/>'
        f'<g transform="translate({x + offset:.1f} {y + offset:.1f}) scale({scale:.3f})" fill="none" '
        f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{icon}</g>'
    )


def text(x, y, content, size, fill, weight=400, anchor="start", extra="", num=False) -> str:
    css_class = "s n" if num else "s"
    return (
        f'<text class="{css_class}" x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
        f'fill="{fill}" text-anchor="{anchor}" {extra}>{esc(content)}</text>'
    )


# ----------------------------------------------------------------------------
# Cards
# ----------------------------------------------------------------------------
def render_overview(stats: Stats) -> str:
    width, height = 410, 224
    metrics = [
        ("Total Stars", stats.stars, CYAN2, ICON_STAR),
        ("Total Commits", stats.commits, BLUE2, ICON_COMMIT),
        ("Pull Requests", stats.prs, CYAN2, ICON_PR),
        ("Issues Opened", stats.issues, BLUE2, ICON_ISSUE),
        ("Public Repos", stats.repos, CYAN2, ICON_REPO),
        ("Contributed To", stats.contributed_to, BLUE2, ICON_NETWORK),
    ]
    summary = ", ".join(f"{label}: {fmt_int(value)}" for label, value, _, _ in metrics)
    out = [card_open(width, height, f"GitHub overview for {stats.login}", summary)]
    out.append(f'<g transform="translate(28 25) scale(0.75)" fill="none" stroke="{CYAN2}" stroke-width="2.2" '
               f'stroke-linecap="round" stroke-linejoin="round">{ICON_CHART}</g>')
    out.append(text(54, 42, "GitHub Overview", 17, TEXT, 700, extra='letter-spacing="-0.2"'))
    out.append(text(width - 28, 42, f"@{stats.login}", 13, MUTED, 500, "end"))
    out.append(f'<path d="M28 58H{width - 28}" stroke="{BORDER}" stroke-opacity="0.9"/>')
    for i, (label, value, color, icon) in enumerate(metrics):
        x = 28 + (i % 2) * 186
        y = 74 + (i // 2) * 48
        out.append(icon_tile(x, y, 34, color, icon))
        out.append(text(x + 46, y + 15, fmt_int(value), 19, TEXT, 800, num=True))
        out.append(text(x + 46, y + 31, label, 12.5, MUTED, 500))
    out.append("</svg>\n")
    return "".join(out)


def render_languages(stats: Stats) -> str:
    width, height = 410, 224
    shares = language_shares(stats.languages)
    desc = ", ".join(f"{name} {percent}%" for name, percent in shares) or "No language data yet"
    out = [card_open(width, height, f"Top languages by commits for {stats.login}", desc)]
    out.append(f'<g transform="translate(28 25) scale(0.75)" fill="none" stroke="{BLUE2}" stroke-width="2.2" '
               f'stroke-linecap="round" stroke-linejoin="round"><path d="M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16"/></g>')
    out.append(text(54, 42, "Top Languages", 17, TEXT, 700, extra='letter-spacing="-0.2"'))
    out.append(text(width - 28, 42, "by commits", 13, MUTED, 500, "end"))
    out.append(f'<path d="M28 58H{width - 28}" stroke="{BORDER}" stroke-opacity="0.9"/>')

    if not shares:
        out.append(text(width / 2, 140, "No commit data yet", 14, MUTED, 500, "middle"))
        out.append("</svg>\n")
        return "".join(out)

    bar_x, bar_y, bar_w, bar_h = 28, 76, width - 56, 12
    out.append(f'<clipPath id="bar"><rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="6"/></clipPath>')
    out.append(f'<rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="6" fill="{BORDER}" fill-opacity="0.6"/>')
    out.append('<g clip-path="url(#bar)">')
    cursor = bar_x
    colors = []
    for i, (name, percent) in enumerate(shares):
        color = OTHER if name == "Other" else LANG_COLORS[i % len(LANG_COLORS)]
        colors.append(color)
        seg = bar_w * percent / 100
        gap = 2 if i < len(shares) - 1 else 0
        out.append(f'<rect x="{cursor:.1f}" y="{bar_y}" width="{max(seg - gap, 1):.1f}" height="{bar_h}" fill="{color}"/>')
        cursor += seg
    out.append("</g>")

    rows = 3
    for i, (name, percent) in enumerate(shares[:rows * 2]):
        col, row = divmod(i, rows)
        x = 28 + col * 186
        y = 120 + row * 29
        label = name if len(name) <= 13 else name[:12] + "…"
        out.append(f'<circle cx="{x + 5}" cy="{y}" r="5" fill="{colors[i]}"/>')
        out.append(text(x + 18, y + 5, label, 14, TEXT, 500))
        out.append(text(x + 166, y + 5, f"{percent}%", 14, TEXT2, 700, "end", num=True))
    out.append(text(28, 208, "Weighted by commits across public repositories", 11.5, MUTED, 500))
    out.append("</svg>\n")
    return "".join(out)


def render_streak(stats: Stats, today: date, phone: bool = False) -> str:
    """Wide card for desktop, or the same content stacked in a narrow card when phone is True."""
    width, height = (410, 324) if phone else (836, 292)
    current, current_range, longest, longest_range = compute_streaks(stats.days, today)
    total = sum(count for _, count in stats.days)
    first_day = next((day for day, count in stats.days if count > 0), stats.created)
    total_range = f"{fmt_day(first_day, True)} – Present"
    weeks = weekly_totals(stats.days)
    last_year_total = sum(weeks)

    desc = (f"{fmt_int(total)} total contributions. Current streak {current} days. "
            f"Longest streak {longest} days. {fmt_int(last_year_total)} contributions in the last 12 months.")
    extra = f"""
    <linearGradient id="ring" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{CYAN}"/><stop offset="1" stop-color="{BLUE}"/>
    </linearGradient>
    <linearGradient id="line" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{CYAN}"/><stop offset="1" stop-color="{BLUE}"/>
    </linearGradient>
    <linearGradient id="area" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{CYAN}" stop-opacity="0.32"/><stop offset="1" stop-color="{CYAN}" stop-opacity="0"/>
    </linearGradient>"""
    out = [card_open(width, height, f"Contribution streak for {stats.login}", desc, extra)]

    # Each block is (center x, number y, label y, date range y); the ring uses its center y instead
    if phone:
        dividers = ["M205 30V198", "M233 119H382"]
        total_at, ring_at, longest_at = (307.5, 62, 84, 103), (108, 88, 169, 189), (307.5, 157, 179, 198)
        radius, ring_size, number_size = 48, 34, 32
        rule_y, caption_spacing, chart_height = 220, 1, 42
    else:
        col = width / 3
        dividers = [f"M{x:.1f} 30V176" for x in (col, col * 2)]
        total_at, ring_at, longest_at = [(x, y, 154, 174) for x, y in ((col / 2, 97), (col * 1.5, 84), (col * 2.5, 97))]
        radius, ring_size, number_size = 42, 30, 38
        rule_y, caption_spacing, chart_height = 198, 2, 34
    for path in dividers:
        out.append(f'<path d="{path}" stroke="{BORDER}" stroke-opacity="0.9"/>')

    # Total contributions
    x, number_y, label_y, range_y = total_at
    out.append(text(x, number_y, fmt_int(total), number_size, TEXT, 800, "middle", 'letter-spacing="-0.8"'))
    out.append(text(x, label_y, "Total Contributions", 14, TEXT2, 600, "middle"))
    out.append(text(x, range_y, total_range, 12.5, MUTED, 500, "middle"))

    # Current streak ring
    cx, cy, label_y, range_y = ring_at
    circumference = 2 * math.pi * radius
    progress = min(1.0, current / longest) if longest else 0
    out.append(f'<circle cx="{cx:.1f}" cy="{cy}" r="{radius}" fill="none" stroke="{BORDER}" stroke-width="7"/>')
    if progress > 0:
        out.append(
            f'<circle cx="{cx:.1f}" cy="{cy}" r="{radius}" fill="none" stroke="url(#ring)" stroke-width="7" '
            f'stroke-linecap="round" stroke-dasharray="{progress * circumference:.1f} {circumference:.1f}" '
            f'transform="rotate(-90 {cx:.1f} {cy})"/>'
        )
    out.append(f'<g transform="translate({cx - 9:.1f} {cy - radius + 13}) scale(0.75)" fill="none" stroke="{CYAN2}" stroke-width="2.2" '
               f'stroke-linecap="round" stroke-linejoin="round">{ICON_FLAME}</g>')
    out.append(text(cx, cy + 20, current, ring_size, TEXT, 800, "middle", 'letter-spacing="-0.5"'))
    out.append(text(cx, label_y, "Current Streak", 14, CYAN2, 700, "middle"))
    out.append(text(cx, range_y, fmt_range(current_range, today), 12.5, MUTED, 500, "middle"))

    # Longest streak
    x, number_y, label_y, range_y = longest_at
    out.append(text(x, number_y, longest, number_size, TEXT, 800, "middle", 'letter-spacing="-0.8"'))
    out.append(text(x, label_y, "Longest Streak", 14, TEXT2, 600, "middle"))
    out.append(text(x, range_y, fmt_range(longest_range, today), 12.5, MUTED, 500, "middle"))

    # Activity sparkline
    out.append(f'<path d="M28 {rule_y}H{width - 28}" stroke="{BORDER}" stroke-opacity="0.9"/>')
    out.append(text(28, rule_y + 23, "ACTIVITY · LAST 12 MONTHS", 11.5, MUTED, 700,
                    extra=f'letter-spacing="{caption_spacing}"'))
    out.append(text(width - 28, rule_y + 23, f"{fmt_int(last_year_total)} contributions", 12.5, TEXT2, 600, "end"))
    chart_x0, chart_x1, top, bottom = 28, width - 28, rule_y + 36, rule_y + 36 + chart_height
    peak = max(max(weeks), 1)
    step = (chart_x1 - chart_x0) / (len(weeks) - 1)
    points = [(chart_x0 + i * step, bottom - (value / peak) * (bottom - top)) for i, value in enumerate(weeks)]
    for gy in (top, (top + bottom) / 2, bottom):
        out.append(f'<path d="M{chart_x0} {gy}H{chart_x1}" stroke="{BORDER}" stroke-opacity="0.55" stroke-dasharray="2 5"/>')
    line = smooth_path(points, top, bottom)
    out.append(f'<path d="{line} L{chart_x1} {bottom} L{chart_x0} {bottom} Z" fill="url(#area)"/>')
    out.append(f'<path d="{line}" fill="none" stroke="url(#line)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>')
    end_x, end_y = points[-1]
    out.append(f'<circle cx="{end_x:.1f}" cy="{end_y:.1f}" r="6" fill="{BLUE2}" fill-opacity="0.25"/>')
    out.append(f'<circle cx="{end_x:.1f}" cy="{end_y:.1f}" r="3.2" fill="{TEXT}" stroke="{BLUE2}" stroke-width="1.5"/>')
    out.append("</svg>\n")
    return "".join(out)


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------
def write_cards(stats: Stats, out_dir: Path, today: date) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "overview.svg": render_overview(stats),
        "languages.svg": render_languages(stats),
        "streak.svg": render_streak(stats, today),
        "streak-mobile.svg": render_streak(stats, today, phone=True),
    }
    for name, content in files.items():
        (out_dir / name).write_text(content, encoding="utf-8")
        print(f"wrote {out_dir / name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--login", default=os.environ.get("GH_LOGIN", ""), help="GitHub username")
    parser.add_argument("--out", default="assets", help="output folder for the SVG files")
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
