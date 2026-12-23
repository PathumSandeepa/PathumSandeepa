"""
Dynamic Monochrome GitHub Profile Statistics SVG Generator
==========================================================
Fetches live GitHub profile telemetry via the official GitHub GraphQL API
(using PROFILE_PAT or GITHUB_TOKEN in GitHub Actions, with a public REST +
contributions fallback for local runs) and renders three crisp pure-monochrome
SVGs matching the black-and-white black hole README banner:
  - assets/stats/github-stats.svg       (495x195)
  - assets/stats/github-streak.svg      (495x195)
  - assets/stats/contribution-graph.svg (1000x320)

Zero external dependencies (Python 3 standard library only).
"""

import datetime as dt
import html
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME") or os.environ.get("GITHUB_REPOSITORY_OWNER") or "PathumSandeepa"
DISPLAY_NAME = os.environ.get("STATS_DISPLAY_NAME") or "Pathum"
OUT_DIR = Path(__file__).resolve().parent.parent / "assets" / "stats"

# Sri Lanka Standard Time (UTC+05:30) for accurate local day boundary in streaks & graph
LOCAL_TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))


def _http_json(url: str, headers: dict, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _graphql(query: str, variables: dict, token: str) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "pathum-profile-stats",
    }
    res = _http_json("https://api.github.com/graphql", headers, {"query": query, "variables": variables})
    if "errors" in res and not res.get("data"):
        raise RuntimeError(f"GraphQL error: {res['errors']}")
    return res["data"]


def _fetch_via_graphql(username: str, token: str) -> dict:
    """Fetch complete live GitHub stats & all-time contribution calendar via GraphQL."""
    now_utc = dt.datetime.now(dt.timezone.utc)
    one_year_ago = (now_utc - dt.timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    summary_query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        createdAt
        pullRequests(first: 1) { totalCount }
        issues(first: 1) { totalCount }
        followers { totalCount }
        repositoriesContributedTo(first: 1, contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) {
          totalCount
        }
        contributionsCollection(from: $from, to: $to) {
          totalCommitContributions
          restrictedContributionsCount
          contributionYears
        }
      }
    }
    """
    data = _graphql(summary_query, {"login": username, "from": one_year_ago, "to": now_iso}, token)
    user = data["user"]

    # Paginate owned repositories for exact total stars
    stars = 0
    cursor = None
    stars_query = """
    query($login: String!, $after: String) {
      user(login: $login) {
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false, after: $after) {
          nodes { stargazerCount }
          pageInfo { hasNextPage endCursor }
        }
      }
    }
    """
    while True:
        sdata = _graphql(stars_query, {"login": username, "after": cursor}, token)
        repos_conn = sdata["user"]["repositories"]
        stars += sum(n.get("stargazerCount", 0) for n in repos_conn.get("nodes", []))
        page = repos_conn.get("pageInfo", {})
        if not page.get("hasNextPage"):
            break
        cursor = page.get("endCursor")

    cc = user["contributionsCollection"]
    commits_last_year = int(cc.get("totalCommitContributions", 0)) + int(cc.get("restrictedContributionsCount", 0))
    years = sorted(set(cc.get("contributionYears") or [now_utc.year]))

    # Fetch daily contribution calendar across every active year
    day_counts: dict[str, int] = {}
    cal_query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    for yr in years:
        y_from = f"{yr}-01-01T00:00:00Z"
        y_to = f"{yr}-12-31T23:59:59Z"
        cdata = _graphql(cal_query, {"login": username, "from": y_from, "to": y_to}, token)
        weeks = cdata["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        for w in weeks:
            for d in w["contributionDays"]:
                day_counts[d["date"]] = int(d["contributionCount"])

    return {
        "stars": stars,
        "commits_last_year": commits_last_year,
        "prs": int(user["pullRequests"]["totalCount"]),
        "issues": int(user["issues"]["totalCount"]),
        "contributed_to": int(user["repositoriesContributedTo"]["totalCount"]),
        "followers": int(user["followers"]["totalCount"]),
        "day_counts": day_counts,
        "source": "graphql",
    }


def _fetch_via_public_fallback(username: str) -> dict:
    """Public fallback when running locally without PROFILE_PAT/GITHUB_TOKEN."""
    headers = {"User-Agent": "pathum-profile-stats", "Accept": "application/vnd.github+json"}
    user_info = _http_json(f"https://api.github.com/users/{urllib.parse.quote(username)}", headers)
    repos = _http_json(
        f"https://api.github.com/users/{urllib.parse.quote(username)}/repos?per_page=100&type=owner",
        headers,
    )
    stars = sum(int(r.get("stargazers_count", 0)) for r in repos if not r.get("fork"))

    prs_res = _http_json(f"https://api.github.com/search/issues?q=author:{urllib.parse.quote(username)}+type:pr", headers)
    issues_res = _http_json(f"https://api.github.com/search/issues?q=author:{urllib.parse.quote(username)}+type:issue", headers)

    contrib_res = _http_json(
        f"https://github-contributions-api.jogruber.de/v4/{urllib.parse.quote(username)}",
        {"User-Agent": "pathum-profile-stats"},
    )
    day_counts: dict[str, int] = {}
    for entry in contrib_res.get("contributions", []):
        day_counts[entry["date"]] = int(entry.get("count", 0))

    today = dt.datetime.now(LOCAL_TZ).date()
    cutoff = today - dt.timedelta(days=365)
    # Approximate rolling-year contributions when GraphQL token isn't available
    last_year_contribs = sum(
        cnt for d_str, cnt in day_counts.items() if cutoff <= dt.date.fromisoformat(d_str) <= today
    )
    # Count non-owned repos contributed to from recent public events (best-effort without GraphQL)
    contributed_to = 2
    try:
        events = _http_json(f"https://api.github.com/users/{urllib.parse.quote(username)}/events/public?per_page=100", headers)
        ext_repos = {
            e.get("repo", {}).get("name")
            for e in events
            if e.get("repo", {}).get("name") and not e["repo"]["name"].lower().startswith(f"{username.lower()}/")
        }
        if ext_repos:
            contributed_to = len(ext_repos)
    except Exception:
        pass

    return {
        "stars": stars,
        "commits_last_year": last_year_contribs,
        "prs": int(prs_res.get("total_count", 0)),
        "issues": int(issues_res.get("total_count", 0)),
        "contributed_to": contributed_to,
        "followers": int(user_info.get("followers", 0)),
        "day_counts": day_counts,
        "source": "public-fallback",
    }


def _compute_rank(commits: int, prs: int, issues: int, stars: int, followers: int) -> tuple[str, float]:
    """
    Replicate github-readme-stats exponential/log-normal CDF rank model.
    Returns (grade_label, progress_fraction in [0, 1] for the circular ring).
    """
    def exp_cdf(x: float) -> float:
        return 1.0 - (2.0 ** (-x))

    def log_normal_cdf(x: float) -> float:
        return x / (1.0 + x)

    # Weights & medians matching github-readme-stats standard formula
    rank_score = (
        2.0 * exp_cdf(commits / 250.0)
        + 3.0 * exp_cdf(prs / 50.0)
        + 1.0 * exp_cdf(issues / 25.0)
        + 4.0 * log_normal_cdf(stars / 50.0)
        + 1.0 * log_normal_cdf(followers / 10.0)
    ) / 11.0

    percentile = (1.0 - rank_score) * 100.0
    thresholds = [
        (1.0, "S"),
        (12.5, "A+"),
        (25.0, "A"),
        (37.5, "A-"),
        (50.0, "B+"),
        (62.5, "B"),
        (75.0, "B-"),
        (87.5, "C+"),
        (100.0, "C"),
    ]
    grade = "C"
    for thresh, label in thresholds:
        if percentile <= thresh:
            grade = label
            break

    progress = max(0.08, min(0.96, 1.0 - percentile / 100.0))
    return grade, progress


def _fmt_date(d: dt.date, include_year: bool = False) -> str:
    mon = d.strftime("%b")
    return f"{mon} {d.day}, {d.year}" if include_year else f"{mon} {d.day}"


def _compute_streaks(day_counts: dict[str, int]) -> dict:
    """Compute all-time contributions, current streak, longest streak, and last-31-days series."""
    today = dt.datetime.now(LOCAL_TZ).date()

    # Filter out future dates beyond today
    valid_days = sorted(
        (dt.date.fromisoformat(k), v)
        for k, v in day_counts.items()
        if dt.date.fromisoformat(k) <= today
    )
    day_map = dict(valid_days)

    total_contribs = sum(v for _, v in valid_days)
    non_zero = [d for d, v in valid_days if v > 0]
    first_date = non_zero[0] if non_zero else today

    # Build contiguous daily range from first_date -> today
    n_span = (today - first_date).days + 1
    longest_len = 0
    longest_start = first_date
    longest_end = first_date

    cur_len = 0
    cur_start = first_date
    for i in range(n_span):
        d = first_date + dt.timedelta(days=i)
        if day_map.get(d, 0) > 0:
            if cur_len == 0:
                cur_start = d
            cur_len += 1
            if cur_len >= longest_len:
                longest_len = cur_len
                longest_start = cur_start
                longest_end = d
        else:
            cur_len = 0

    # Current streak: if today has contributions, count back from today;
    # otherwise if yesterday had contributions (streak still alive today), count back from yesterday!
    anchor = today if day_map.get(today, 0) > 0 else (today - dt.timedelta(days=1))
    current_len = 0
    current_start = anchor
    current_end = anchor
    if day_map.get(anchor, 0) > 0:
        d = anchor
        while day_map.get(d, 0) > 0:
            current_len += 1
            current_start = d
            d -= dt.timedelta(days=1)

    # Last 31 days (inclusive of today) for Contribution Graph
    last_31 = []
    for offset in range(30, -1, -1):
        d = today - dt.timedelta(days=offset)
        last_31.append((d, day_map.get(d, 0)))

    def _range_label(s: dt.date, e: dt.date, length: int) -> str:
        if length == 0:
            return "No active streak"
        if s == e:
            return _fmt_date(s, include_year=(s.year != today.year))
        same_yr = s.year == e.year == today.year
        return f"{_fmt_date(s, include_year=not same_yr)} - {_fmt_date(e, include_year=not same_yr)}"

    # Current calendar year contributions (e.g. "2026: 879")
    cur_year_contribs = sum(v for d, v in valid_days if d.year == today.year)

    return {
        "total_contributions": total_contribs,
        "total_range": f"{_fmt_date(first_date, include_year=True)} - Present",
        "current_year": today.year,
        "current_year_contributions": cur_year_contribs,
        "current_streak": current_len,
        "current_range": _range_label(current_start, current_end, current_len),
        "longest_streak": longest_len,
        "longest_range": _range_label(longest_start, longest_end, longest_len),
        "last_31": last_31,
    }


def _render_github_stats_svg(stats: dict, streaks: dict) -> str:
    """Render 495x195 pure monochrome GitHub Stats card matching the blackhole README theme."""
    grade, progress = _compute_rank(
        stats["commits_last_year"],
        stats["prs"],
        stats["issues"],
        stats["stars"],
        stats["followers"],
    )
    r = 38.0
    circumference = 2.0 * math.pi * r
    dash_offset = circumference * (1.0 - progress)

    rows = [
        ("Total Stars Earned:", f"{stats['stars']:,}",
         "M8 .25a.75.75 0 01.673.418l1.882 3.815 4.21.612a.75.75 0 01.416 1.279l-3.046 2.97.719 4.192a.75.75 0 01-1.088.791L8 12.347l-3.766 1.98a.75.75 0 01-1.088-.79l.72-4.194L.818 6.374a.75.75 0 01.416-1.28l4.21-.611L7.327.668A.75.75 0 018 .25zm0 2.445L6.615 5.5a.75.75 0 01-.564.41l-3.097.45 2.24 2.184a.75.75 0 01.216.664l-.528 3.084 2.769-1.456a.75.75 0 01.698 0l2.77 1.456-.53-3.084a.75.75 0 01.216-.664l2.24-2.183-3.096-.45a.75.75 0 01-.564-.41L8 2.694v.001z"),
        ("Total Contributions:", f"{streaks['total_contributions']:,}",
         "M1.643 3.143L.427 1.927A.25.25 0 000 2.104V5.75c0 .138.112.25.25.25h3.646a.25.25 0 00.177-.427L2.715 4.215a6.5 6.5 0 11-1.18 4.458.75.75 0 10-1.493.154 8.001 8.001 0 101.6-5.684zM7.75 4a.75.75 0 01.75.75v2.992l2.028.812a.75.75 0 01-.557 1.392l-2.5-1A.75.75 0 017 8.25v-3.5A.75.75 0 017.75 4z"),
        ("Total PRs:", f"{stats['prs']:,}",
         "M7.177 3.073L9.573.677A.25.25 0 0110 .854v4.792a.25.25 0 01-.427.177L7.177 3.427a.25.25 0 010-.354zM3.75 2.5a.75.75 0 100 1.5.75.75 0 000-1.5zm-2.25.75a2.25 2.25 0 113 2.122v5.256a2.251 2.251 0 11-1.5 0V5.372A2.25 2.25 0 011.5 3.25zM11 2.5h-1V4h1a1 1 0 011 1v5.628a2.251 2.251 0 101.5 0V5A2.5 2.5 0 0011 2.5zm1 10.25a.75.75 0 111.5 0 .75.75 0 01-1.5 0zM3.75 12a.75.75 0 100 1.5.75.75 0 000-1.5z"),
        ("Total Issues:", f"{stats['issues']:,}",
         "M8 9.5a1.5 1.5 0 100-3 1.5 1.5 0 000 3z M8 0a8 8 0 100 16A8 8 0 008 0zM1.5 8a6.5 6.5 0 1113 0 6.5 6.5 0 01-13 0z"),
        ("Contributed to (last year):", f"{stats['contributed_to']:,}",
         "M2 2.5A2.5 2.5 0 014.5 0h8.75a.75.75 0 01.75.75v12.5a.75.75 0 01-.75.75h-2.5a.75.75 0 110-1.5h1.75v-2h-8a1 1 0 00-.714 1.7.75.75 0 01-1.072 1.05A2.495 2.495 0 012 11.5v-9zm10.5-1V9h-8c-.356 0-.694.074-1 .208V2.5a1 1 0 011-1h8z"),
    ]

    row_svg = []
    for idx, (label, val, icon_path) in enumerate(rows):
        y = 66 + idx * 25
        row_svg.append(
            f'  <g transform="translate(26, {y})">\n'
            f'    <svg x="0" y="-12" width="15" height="15" viewBox="0 0 16 16" fill="#ffffff">'
            f'<path fill-rule="evenodd" d="{icon_path}"/></svg>\n'
            f'    <text x="24" y="0" class="label">{html.escape(label)}</text>\n'
            f'    <text x="234" y="0" class="value">{html.escape(val)}</text>\n'
            f'  </g>'
        )

    title = html.escape(f"{DISPLAY_NAME}'s GitHub Stats")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="495" height="195" viewBox="0 0 495 195" fill="none" role="img" aria-label="{title}">
  <style>
    .title {{ font: 600 17px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
    .label {{ font: 600 13px 'Segoe UI', Ubuntu, Sans-Serif; fill: #d4d4d4; }}
    .value {{ font: 700 13px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
    .grade {{ font: 800 24px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
  </style>
  <rect x="0.5" y="0.5" width="494" height="194" rx="6" fill="#000000" stroke="#30363d" />
  <text x="26" y="36" class="title">{title}</text>
{chr(10).join(row_svg)}
  <g transform="translate(405, 108)">
    <circle cx="0" cy="0" r="{r:.1f}" stroke="#262626" stroke-width="6" fill="none" />
    <circle cx="0" cy="0" r="{r:.1f}" stroke="#ffffff" stroke-width="6" fill="none"
            stroke-linecap="round" stroke-dasharray="{circumference:.2f}"
            stroke-dashoffset="{dash_offset:.2f}" transform="rotate(-90)" />
    <text x="0" y="8" text-anchor="middle" class="grade">{html.escape(grade)}</text>
  </g>
</svg>
"""


def _render_streak_svg(streaks: dict) -> str:
    """Render 495x195 pure monochrome GitHub Streak Stats card (identical size to Stats card)."""
    total_str = f"{streaks['total_contributions']:,}"
    cur_str = f"{streaks['current_streak']:,}"
    long_str = f"{streaks['longest_streak']:,}"
    year_sub = f"{streaks['current_year']}: {streaks['current_year_contributions']:,}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="495" height="195" viewBox="0 0 495 195" fill="none" role="img" aria-label="{html.escape(DISPLAY_NAME)}'s GitHub Streak">
  <style>
    .big-num {{ font: 700 28px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
    .ring-num {{ font: 700 28px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
    .sub-label {{ font: 600 13px 'Segoe UI', Ubuntu, Sans-Serif; fill: #d4d4d4; }}
    .cur-label {{ font: 700 13px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
    .date-text {{ font: 400 11.5px 'Segoe UI', Ubuntu, Sans-Serif; fill: #8b949e; }}
    .year-text {{ font: 600 11px 'Segoe UI', Ubuntu, Sans-Serif; fill: #b0b0b0; }}
  </style>
  <rect x="0.5" y="0.5" width="494" height="194" rx="6" fill="#000000" stroke="#30363d" />
  <line x1="165" y1="28" x2="165" y2="168" stroke="#30363d" stroke-width="1" />
  <line x1="330" y1="28" x2="330" y2="168" stroke="#30363d" stroke-width="1" />

  <!-- Total Contributions (All-Time + Current Year sub-label) -->
  <g transform="translate(82.5, 0)">
    <text x="0" y="78" text-anchor="middle" class="big-num">{html.escape(total_str)}</text>
    <text x="0" y="106" text-anchor="middle" class="sub-label">Total Contributions</text>
    <text x="0" y="129" text-anchor="middle" class="date-text">{html.escape(streaks['total_range'])}</text>
    <text x="0" y="150" text-anchor="middle" class="year-text">{html.escape(year_sub)}</text>
  </g>

  <!-- Current Streak -->
  <g transform="translate(247.5, 0)">
    <circle cx="0" cy="76" r="40" stroke="#ffffff" stroke-width="5" fill="none" />
    <!-- Subtle mask behind top flame icon -->
    <circle cx="0" cy="36" r="12" fill="#000000" />
    <path d="M0 24.5c-.5 2.4-2.4 4.1-4.1 6.1-1.9 2.2-2.9 4.2-2.9 6.7a7 7 0 0014 0c0-3.2-1.8-5.9-3.9-8.1-.4 1.6-1.3 2.7-2.4 3.3.5-2.6.5-5.3-.7-8z" fill="#ffffff" />
    <path d="M0 33.8c-.9 1.2-2.2 2.4-2.2 4.1a2.3 2.3 0 004.6 0c0-1.5-.8-2.8-2.4-4.1z" fill="#000000" />
    <text x="0" y="86" text-anchor="middle" class="ring-num">{html.escape(cur_str)}</text>
    <text x="0" y="142" text-anchor="middle" class="cur-label">Current Streak</text>
    <text x="0" y="164" text-anchor="middle" class="date-text">{html.escape(streaks['current_range'])}</text>
  </g>

  <!-- Longest Streak -->
  <g transform="translate(412.5, 0)">
    <text x="0" y="86" text-anchor="middle" class="big-num">{html.escape(long_str)}</text>
    <text x="0" y="114" text-anchor="middle" class="sub-label">Longest Streak</text>
    <text x="0" y="138" text-anchor="middle" class="date-text">{html.escape(streaks['longest_range'])}</text>
  </g>
</svg>
"""


def _catmull_rom_path(points: list[tuple[float, float]], y_floor: float) -> str:
    """Build a smooth monotone-clamped cubic Bezier SVG path through (x, y) points."""
    if not points:
        return ""
    if len(points) == 1:
        return f"M {points[0][0]:.1f} {points[0][1]:.1f}"
    parts = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    n = len(points)
    for i in range(n - 1):
        p0 = points[max(0, i - 1)]
        p1 = points[i]
        p2 = points[i + 1]
        p3 = points[min(n - 1, i + 2)]
        c1x = p1[0] + (p2[0] - p0[0]) / 6.0
        c1y = p1[1] + (p2[1] - p0[1]) / 6.0
        c2x = p2[0] - (p3[0] - p1[0]) / 6.0
        c2y = p2[1] - (p3[1] - p1[1]) / 6.0
        # Clamp control points so the smooth spline never dips below the 0 baseline!
        c1y = min(y_floor, c1y)
        c2y = min(y_floor, c2y)
        parts.append(f"C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {p2[0]:.1f} {p2[1]:.1f}")
    return " ".join(parts)


def _render_contribution_graph_svg(last_31: list[tuple[dt.date, int]]) -> str:
    """Render 1000x320 pure monochrome Contribution Graph matching the blackhole banner."""
    w, h = 1000, 320
    pad_l, pad_r, pad_t, pad_b = 74, 34, 58, 56
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    counts = [c for _, c in last_31]
    raw_max = max(counts) if counts else 5
    # Choose clean rounded Y-axis step & ceiling
    if raw_max <= 5:
        step = 1
    elif raw_max <= 10:
        step = 2
    elif raw_max <= 25:
        step = 5
    elif raw_max <= 60:
        step = 5 if raw_max <= 50 else 10
    else:
        step = int(math.ceil(raw_max / 6.0 / 10.0) * 10)
    y_max = max(step * 4, int(math.ceil(raw_max / step) * step))

    # Grid & Y ticks
    grid_lines = []
    y_labels = []
    for yv in range(0, y_max + 1, step):
        y_pos = pad_t + plot_h * (1.0 - yv / y_max)
        grid_lines.append(
            f'  <line x1="{pad_l}" y1="{y_pos:.1f}" x2="{w - pad_r}" y2="{y_pos:.1f}" '
            f'stroke="#242424" stroke-width="1" stroke-dasharray="3 3" />'
        )
        y_labels.append(
            f'  <text x="{pad_l - 12}" y="{y_pos + 4:.1f}" text-anchor="end" class="tick">{yv}</text>'
        )

    # Data points & vertical grid
    n = len(last_31)
    pts: list[tuple[float, float]] = []
    x_labels = []
    v_lines = []
    for i, (d, c) in enumerate(last_31):
        x_pos = pad_l + (plot_w * i / max(1, n - 1))
        y_pos = pad_t + plot_h * (1.0 - c / y_max)
        pts.append((x_pos, y_pos))
        v_lines.append(
            f'  <line x1="{x_pos:.1f}" y1="{pad_t}" x2="{x_pos:.1f}" y2="{pad_t + plot_h}" '
            f'stroke="#1c1c1c" stroke-width="1" stroke-dasharray="2 3" />'
        )
        x_labels.append(
            f'  <text x="{x_pos:.1f}" y="{pad_t + plot_h + 20}" text-anchor="middle" class="tick">{d.day}</text>'
        )

    y_base = pad_t + plot_h
    line_path = _catmull_rom_path(pts, y_floor=y_base)
    area_path = f"{line_path} L {pts[-1][0]:.1f} {y_base:.1f} L {pts[0][0]:.1f} {y_base:.1f} Z" if pts else ""
    dots = [
        f'  <circle cx="{px:.1f}" cy="{py:.1f}" r="3.4" fill="#ffffff" stroke="#000000" stroke-width="1" />'
        for px, py in pts
    ]

    title = html.escape(f"{DISPLAY_NAME}'s Contribution Graph")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none" role="img" aria-label="{title}">
  <defs>
    <linearGradient id="areaFill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0.22" />
      <stop offset="100%" stop-color="#ffffff" stop-opacity="0.01" />
    </linearGradient>
  </defs>
  <style>
    .title {{ font: 600 17px 'Segoe UI', Ubuntu, Sans-Serif; fill: #ffffff; }}
    .axis-label {{ font: 600 12px 'Segoe UI', Ubuntu, Sans-Serif; fill: #d4d4d4; }}
    .tick {{ font: 500 11px 'Segoe UI', Ubuntu, Sans-Serif; fill: #c2c2c2; }}
  </style>
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="6" fill="#000000" stroke="#30363d" />
  <text x="{w / 2:.1f}" y="34" text-anchor="middle" class="title">{title}</text>
  <text x="22" y="{pad_t + plot_h / 2:.1f}" text-anchor="middle" class="axis-label" transform="rotate(-90 22 {pad_t + plot_h / 2:.1f})">Contributions</text>
  <text x="{pad_l + plot_w / 2:.1f}" y="{h - 14}" text-anchor="middle" class="axis-label">Days</text>
{chr(10).join(v_lines)}
{chr(10).join(grid_lines)}
{chr(10).join(y_labels)}
{chr(10).join(x_labels)}
  <path d="{area_path}" fill="url(#areaFill)" />
  <path d="{line_path}" fill="none" stroke="#ffffff" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" />
{chr(10).join(dots)}
</svg>
"""


def main():
    token = os.environ.get("PROFILE_PAT") or os.environ.get("GITHUB_TOKEN") or ""
    if token:
        try:
            stats = _fetch_via_graphql(USERNAME, token)
        except Exception as exc:
            print(f"[Stats] GraphQL failed ({exc}); falling back to public endpoints...")
            stats = _fetch_via_public_fallback(USERNAME)
    else:
        stats = _fetch_via_public_fallback(USERNAME)

    streaks = _compute_streaks(stats["day_counts"])

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "github-stats.svg").write_text(_render_github_stats_svg(stats, streaks), encoding="utf-8")
    (OUT_DIR / "github-streak.svg").write_text(_render_streak_svg(streaks), encoding="utf-8")
    (OUT_DIR / "contribution-graph.svg").write_text(_render_contribution_graph_svg(streaks["last_31"]), encoding="utf-8")

    print(
        f"[Stats] Generated monochrome SVGs for {USERNAME} via {stats['source']}: "
        f"stars={stats['stars']}, commits_yr={stats['commits_last_year']}, prs={stats['prs']}, "
        f"issues={stats['issues']}, total_contribs={streaks['total_contributions']}, "
        f"current_streak={streaks['current_streak']}, longest_streak={streaks['longest_streak']}"
    )


if __name__ == "__main__":
    main()
