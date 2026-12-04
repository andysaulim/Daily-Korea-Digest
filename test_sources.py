"""Checks that the prompt's claims about sources match the collector.

Two failures reached readers before this file existed, and both had the same
shape: the prompt told the model something about the feed that was not true.

The mandatory-inclusion rule named MSNBC for months after the feed was pruned
for publishing no Korea coverage, and named The Economist, which never had a
feed. The tiers paragraph listed seven think tanks the collector does not
carry. Naming a source the model never receives is the worst kind of prompt
error: it invites the model to satisfy the instruction from memory, which is
the exact failure SOURCE-OR-SKIP exists to prevent.

The other check guards the relevance filter. `KOREA_KEYWORDS` exists to strip
world news out of general wires. Applied to a ROK ministry feed it deleted
most of it, because a real headline such as "2027년도 예산안 국무회의 의결"
contains none of its Korean tokens. Nine of twelve representative ministry
headlines were being discarded while the prompt asserted the ministries were
in the feed.

Run: python test_sources.py
"""
from __future__ import annotations

import json
import re
import sys

import collect
import digest


def _all_feed_names() -> set[str]:
    names: set[str] = set()
    for attr in dir(collect):
        if attr.endswith("_FEEDS") and isinstance(getattr(collect, attr), dict):
            names |= set(getattr(collect, attr))
    return names


def check_prestige_rule_is_enforceable() -> list[str]:
    """Every outlet the prompt calls mandatory must have a feed behind it."""
    m = re.search(r"PRESTIGE OUTLET RULE.*?from ([^.]+?), it MUST", digest.SYSTEM_PROMPT, re.S)
    if not m:
        return ["PRESTIGE OUTLET RULE not found in the system prompt"]
    named = [o.strip() for o in re.split(r",| or ", m.group(1)) if o.strip()]
    feeds = " ".join(_all_feed_names()).lower()
    aliases = {"washington post": "wapo", "financial times": "ft",
               "the economist": "economist", "ap": "ap "}
    problems = []
    for outlet in named:
        key = aliases.get(outlet.lower(), outlet.lower())
        if key.strip() not in feeds:
            problems.append(f"prestige rule names {outlet!r} but no feed collects it")
    return problems


def check_primary_sources_reach_the_model() -> list[str]:
    """A ROK government feed must be exempt from the relevance filter."""
    problems = []
    for name in _all_feed_names():
        is_primary = name.startswith("ROK ") or name in collect.ROK_GOVERNMENT_FEEDS
        if is_primary and name not in collect.KOREA_NATIVE_FEEDS:
            problems.append(f"{name!r} is a primary ROK source but is filtered "
                            f"by KOREA_KEYWORDS; most of its items will be dropped")
    return problems


def check_korean_headlines_survive() -> list[str]:
    """Representative ministry headlines, none of which carry a filter token."""
    samples = [
        ("ROK MOEF", "2027년도 예산안 국무회의 의결…총지출 820조9천억원"),
        ("ROK MOTIE", "산업부, 반도체 특별법 후속 조치 발표"),
        ("ROK Presidential Office", "대통령실, 한미 정상 통화 결과 브리핑"),
        ("ROK Joint Chiefs", "합참, 북한 단거리 탄도미사일 발사 포착"),
        ("ROK Courts", "대법원, 선거법 위반 상고심 선고기일 지정"),
    ]

    class _Entry(dict):
        def get(self, key, default=None):
            return dict.get(self, key, default)

    problems = []
    for source, title in samples:
        entry = _Entry(title=title, summary="", link="https://example.invalid")
        reaches = (source in collect.KOREA_NATIVE_FEEDS
                   or collect._is_korea_related(entry))
        if not reaches:
            problems.append(f"{source}: {title!r} would be dropped before the model")
    return problems


def check_filter_still_rejects_world_news() -> list[str]:
    """The exemption must not turn the general wires into an open pipe."""
    class _Entry(dict):
        def get(self, key, default=None):
            return dict.get(self, key, default)

    entry = _Entry(title="Brazil central bank holds rate steady",
                   summary="", link="https://example.invalid")
    if "Reuters Korea" in collect.KOREA_NATIVE_FEEDS:
        return ["Reuters is a general wire and must stay behind the filter"]
    if collect._is_korea_related(entry):
        return ["KOREA_KEYWORDS now admits unrelated world news"]
    return []


def check_named_institutions_exist() -> list[str]:
    """Institutions the tiers paragraph claims must be collected."""
    m = re.search(r"SOURCE TIERS:(.*?)\n", digest.SYSTEM_PROMPT, re.S)
    if not m:
        return ["SOURCE TIERS paragraph not found"]
    claimed = re.findall(r"\(([^)]+)\)", m.group(1))
    feeds = " ".join(_all_feed_names()).lower()
    problems = []
    for group in claimed:
        # Parentheticals that are asides rather than source lists.
        if " " in group and not any(c in group for c in ",") and len(group.split()) > 3:
            continue
        for inst in (x.strip() for x in group.split(",")):
            if len(inst.split()) > 3:      # a phrase, not an institution name
                continue
            token = inst.split()[0].lower()
            if len(token) > 2 and token not in feeds and inst.lower() not in feeds:
                problems.append(f"tiers paragraph claims {inst!r} but no feed collects it")
    return problems


def check_mandatory_outlets_reach_the_prompt() -> list[str]:
    """A rule cannot bind on an article the model never receives.

    Tier 1 used to be truncated to the first 60 articles of a list ordered by
    network latency, so on a busy day the WSJ, FT and Joint Chiefs items the
    prompt's mandatory rules depend on simply were not in the prompt.
    """
    import random
    volumes = [("Yonhap English", 34), ("Korea Herald", 22), ("연합뉴스", 28),
               ("조선일보", 19), ("Reuters Korea", 4), ("WSJ Korea", 2),
               ("FT Korea", 1), ("NYT Korea", 2), ("38 North", 1),
               ("ROK Presidential Office", 3), ("ROK MOFA", 4),
               ("ROK Policy Briefing", 9), ("ROK Joint Chiefs", 2),
               ("USTR", 1), ("JTBC", 11), ("KBS", 14), ("매일경제", 17)]
    articles = [{"source": src, "title": f"{src} {i}", "url": f"https://x/{src}/{i}",
                 "summary": "", "lang": "EN"}
                for src, n in volumes for i in range(n)]
    random.Random(11).shuffle(articles)

    ranked = digest.rank_for_prompt(articles)[:140]
    present = {a["source"] for a in ranked}
    must = ["WSJ Korea", "FT Korea", "NYT Korea", "Reuters Korea", "38 North",
            "ROK Presidential Office", "ROK MOFA", "ROK Policy Briefing",
            "ROK Joint Chiefs", "USTR"]
    problems = [f"{m} would not reach the prompt" for m in must if m not in present]

    # The first slots must go to primary documents, not to whichever wire
    # happened to answer first.
    head = [a["source"] for a in ranked[:10]]
    if not any(h.startswith("ROK ") or h == "USTR" for h in head):
        problems.append("no primary source in the first ten articles of the prompt")
    return problems


# Tier-1 feeds carrying a publisher feed of their own, not just a Google News
# search. Raise this number as feeds are converted; never lower it. The point
# is a ratchet: the brief got into trouble by depending on one service for
# almost every source, and that share should only ever improve.
#
# Lowered once, 39 -> 37, on 21 Oct 2026, for two deliberate reasons: native
# URLs that 404 every run were removed (Reuters, Stars and Stripes, Hankook,
# KCNA via Yonhap), and general world feeds (WSJ world, NYT Asia, Bloomberg
# politics, CNN Asia...) stay search-first, because one Korea item in a world
# feed wins the chain and stops the Korea search behind it from running.
MIN_FEEDS_WITH_NATIVE_PATH = 37


def check_google_news_dependence_not_regressing() -> list[str]:
    """Guard the migration away from a single upstream.

    Nearly the whole feed list was Google News `site:` searches, so one change
    or rate-limit upstream took almost every source at once, with no partial
    degradation — the brief simply arrived thin. Feeds are ordered candidate
    lists now, native first and the search last, so a native path that is
    wrong or has moved costs nothing.

    This does not demand a native feed for every source, which would be a
    fiction: many of these outlets publish no usable RSS. It demands that the
    number already converted does not go backwards.
    """
    have_native = [n for n, v in collect.TIER1_FEEDS.items()
                   if not isinstance(v, str) and any("news.google.com" not in u for u in v)]
    if len(have_native) < MIN_FEEDS_WITH_NATIVE_PATH:
        return [f"only {len(have_native)} tier-1 feeds have a native path, "
                f"down from {MIN_FEEDS_WITH_NATIVE_PATH} — a conversion was reverted"]
    return []


def check_native_feeds_come_first() -> list[str]:
    """A candidate list must not put Google News ahead of a native feed."""
    problems = []
    for name, value in {**collect.TIER1_FEEDS, **collect.CAPITOL_HILL_FEEDS,
                        **collect.KOREA_WORLD_FEEDS}.items():
        if isinstance(value, str):
            continue
        seen_google = False
        for url in value:
            is_google = "news.google.com" in url
            if seen_google and not is_google:
                problems.append(f"{name!r} tries Google News before a native feed")
                break
            seen_google = seen_google or is_google
    return problems


def check_major_feeds_have_native_paths() -> list[str]:
    """The feeds the brief leans on hardest should not rest on one service."""
    problems = []
    for name in collect.MAJOR_FEEDS:
        value = collect.TIER1_FEEDS.get(name)
        if value is None:
            problems.append(f"MAJOR_FEEDS names {name!r} but no such feed exists")
            continue
        urls = [value] if isinstance(value, str) else value
        if name in collect.NO_PUBLIC_RSS:
            continue
        if not any("news.google.com" not in u for u in urls):
            problems.append(f"major feed {name!r} has no native candidate")
    # The exemption is for publishers with no RSS at all, never a way out.
    if len(collect.NO_PUBLIC_RSS - collect.MAJOR_FEEDS) or len(collect.NO_PUBLIC_RSS) > 1:
        problems.append(f"NO_PUBLIC_RSS grew to {sorted(collect.NO_PUBLIC_RSS)}; "
                        f"find the outlet a native feed instead")
    return problems


# Native paths the 21 October 2026 run proved dead (404, 500, timeout, or a
# service the publisher ended). None may come back as a candidate: each cost
# a request and a log line every run and never answered.
_DEAD_NATIVE_URLS = (
    "wilsoncenter.org/rss.xml", "kyivindependent.com/rss/", "armedservices.house.gov/rss.xml",
    "foreignaffairs.house.gov/feed/", "en.yna.co.kr/RSS/northkorea.xml", "yna.co.kr/RSS/news.xml",
    "online.ucpress.edu/as/rss/current", "cfr.org/rss.xml", "cnas.org/feed",
    "hankookilbo.com/rss/total", "armed-services.senate.gov/rss/feeds/", "foreign.senate.gov/rss/feeds/",
    "reutersagency.com/feed/", "stripes.com/rss/pacific.rss", "korea.kr/rss/", "tnsr.org/feed/",
    "accessdprk.com/feed/", "feeds.washingtonpost.com", "bis.doc.gov/index.php",
)


def check_dead_native_urls_stay_gone() -> list[str]:
    """No feed or schedule tries a native URL the runner has proved dead."""
    import links
    problems = []
    groups = [collect.TIER1_FEEDS, collect.TIER4_FEEDS, collect.CAPITOL_HILL_FEEDS,
              collect.KOREA_WORLD_FEEDS, collect.KIM_TRACKER_FEEDS, collect.SATELLITE_IMAGERY_FEEDS,
              {k: v[0] for k, v in collect.TIER2_FEEDS.items()},
              {k: v[0] for k, v in collect.TIER3_FEEDS.items()},
              {k: [v] for k, v in collect.HILL_CALENDAR_FEEDS.items()}]
    for group in groups:
        for name, value in group.items():
            for u in ([value] if isinstance(value, str) else value):
                if "news.google.com" in u:
                    continue
                hit = next((d for d in _DEAD_NATIVE_URLS if d in u), None)
                if hit:
                    problems.append(f"{name!r} still tries the dead native URL {u}")
    # Retired outright: silent 3+ runs, and duplicated by another feed.
    for name in ("KCNA (Korea Risk)", "HFAC schedule", "HASC schedule", "SFRC schedule",
                 "SASC schedule"):
        if name in collect.TIER4_FEEDS or name in collect.HILL_CALENDAR_FEEDS:
            problems.append(f"{name!r} was retired but is back")
    # A Korean-language outlet searched for the English word "Korea" finds
    # nothing: MBN and Channel A were silent three runs that way.
    for name in ("MBN", "Channel A"):
        for u in collect.TIER1_FEEDS[name]:
            if "Korea" in links.build_gnews_query(_query_of(u)) or "hl=ko" not in u:
                problems.append(f"{name!r} searches the English edition or for the word Korea: {u}")
    if not any("ichannela.com" in u for u in collect.TIER1_FEEDS["Channel A"]):
        problems.append("Channel A does not search its news domain, ichannela.com")
    return problems


def _query_of(url: str) -> str:
    from urllib.parse import parse_qs, urlparse
    return parse_qs(urlparse(url).query).get("q", [""])[0]


def check_length_has_a_ceiling() -> list[str]:
    """The section maximums must not permit far more than the target.

    An issue shipped at 3,518 words against a 2,000 target. The pipeline had a
    floor and no ceiling, and the section maximums permitted about 3,680 words
    between them, so nothing stopped the brief filling them.
    """
    import run
    import length_budget
    from digest import _count_digest_words

    problems = []
    # Roughly how long an item in each section runs, measured from real issues.
    per_item = {"top_stories": 55, "overnight_items": 24, "business_economy": 40,
                "northeast_asia": 40, "also_today": 24, "rok_government": 36,
                "rok_assembly": 30, "rok_personnel": 28, "opeds_today": 44,
                "academic_today": 44, "social_statements": 40, "morning_memo": 26,
                "capitol_hill": 40, "korea_world": 40}
    permitted = sum(hi * per_item.get(name, 25)
                    for name, (_lo, hi) in run.SECTION_CAPS.items())
    permitted += 400          # kcna, trade, key stat, on this day
    if permitted > run.WORD_CEILING + 300:
        problems.append(f"section caps permit about {permitted} words against a "
                        f"{run.WORD_CEILING} ceiling — the caps, not the prompt, "
                        f"are what decides length")

    # And the trim must actually bring an over-long day under, without ever
    # touching the sections that are the brief.
    def _mk(n, words):
        return [{"body_text": " ".join(["w"] * words)} for _ in range(n)]
    over = {"top_stories": _mk(4, 90), "overnight_items": _mk(12, 40),
            "business_economy": _mk(6, 60), "northeast_asia": _mk(6, 60),
            "also_today": _mk(6, 40), "rok_government": _mk(6, 55),
            "rok_assembly": _mk(6, 45), "rok_personnel": _mk(6, 42),
            "opeds_today": _mk(6, 60), "academic_today": _mk(6, 70),
            "social_statements": _mk(6, 55), "capitol_hill": _mk(4, 50),
            "korea_world": _mk(3, 50)}
    length_budget.apply(over, _count_digest_words, run.WORD_CEILING)
    if _count_digest_words(over) > run.WORD_CEILING:
        problems.append("length_budget did not bring an over-long digest under the ceiling")
    if len(over["top_stories"]) != 4:
        problems.append("length_budget trimmed top_stories, which is the brief itself")
    return problems


def check_nav_links_land_where_they_say() -> list[str]:
    """Every jump link points at the section it names.

    "Top Stories" pointed at `#overnight`: the label and the anchor were two
    separate columns of a literal, so a mismatch between them was invisible.
    A menu that lands a section past where it says it will is worse than no
    menu, because a reader who tries it once stops trying.
    """
    import re as _re
    problems = []
    from pathlib import Path
    src = Path("render.py").read_text(encoding="utf-8")
    block = _re.search(r"_NAV = \[(.*?)\]", src, _re.S)
    if not block:
        return ["render._NAV not found; the navigation row has moved"]
    pairs = _re.findall(r'\("([^"]+)",\s*"([^"]+)"\)', block.group(1))
    if not pairs:
        return ["render._NAV parsed to nothing"]
    anchors = set(_re.findall(r'a name="([a-z0-9-]+)"', src))
    for label, anchor in pairs:
        if anchor not in anchors:
            problems.append(f"nav {label!r} points at #{anchor}, which no section emits")
    # Several labels are deliberate synonyms for their section — Seoul for the
    # government round-up, Pyongyang for the KCNA read. So the pairing is
    # stated here rather than inferred, and a label that changes destination
    # has to be changed in both places.
    expected = {
        "Top Stories": "top-stories", "Overnight": "overnight",
        "Pyongyang": "kcna", "Seoul": "rok-gov", "Trade": "trade",
        "Markets": "business", "Polling": "sentiment",
        "Upcoming": "upcoming", "Analysis": "analysis",
        "Satellite": "satellite",
    }
    for label, anchor in pairs:
        want = expected.get(label)
        if want is None:
            problems.append(f"nav {label!r} is new; add its destination to "
                            f"test_sources.check_nav_links_land_where_they_say")
        elif want != anchor:
            problems.append(f"nav {label!r} points at #{anchor}, not #{want}")
    return problems


def check_colours_are_colours() -> list[str]:
    """No malformed hex in the stylesheet.

    `#4A526073D` sat in five dark-mode rules. Nine hex digits is not a colour,
    so every browser dropped the whole declaration and the card borders were
    simply missing in dark mode — silently, because an invalid value in CSS is
    ignored rather than reported.
    """
    import re as _re
    from pathlib import Path
    src = Path("render.py").read_text(encoding="utf-8")
    bad = {m for m in _re.findall(r"#[0-9A-Fa-f]{2,12}\b", src)
           if len(m) - 1 not in (3, 4, 6, 8)}
    return [f"{h} is not a valid hex colour" for h in sorted(bad)]


def check_emphasis_cannot_inject() -> list[str]:
    """The **bold** convention must not become an HTML hole.

    The model cannot emit markup: every field is escaped first, and only then
    are the two exact asterisk shapes converted. This proves both halves —
    that a tag in the model's output stays inert text, and that a malformed
    mark is printed literally rather than opening something.
    """
    import render
    problems = []
    out = render._emphasis(render._esc('<script>x</script> **a** *b* a*b*c **un closed'))
    if "<script" in out:
        problems.append("a tag in model output survived into the page")
    if "<strong" not in out or "<em>" not in out:
        problems.append("the emphasis convention stopped working")
    if "a*b*c" not in out:
        problems.append("asterisks inside a word are being converted")
    if "**un closed" not in out:
        problems.append("an unclosed mark is not left literal")
    # The prompt has to ask for it, or the renderer converts a mark nothing writes.
    from pathlib import Path
    src = Path("digest.py").read_text(encoding="utf-8")
    if "EMPHASIS —" not in src:
        problems.append("digest.py no longer states the emphasis convention")
    return problems


def check_masthead_is_mobile_safe() -> list[str]:
    """The nameplate must shrink on a phone, and the meta line must stack.

    All four briefs drifted apart here without anyone noticing, because a
    masthead only looks wrong on a device none of the checks used: one never
    shrank at all, one had no mobile rule and kept its desktop columns side by
    side on a 390px screen, and one dropped its nameplate to 16px. The sizes
    are asserted rather than compared so a change has to be deliberate.
    """
    import re, render
    problems = []
    html = render.render({"re_line": "x", "morning_memo": ["a", "b", "c"]})
    desktop = re.search(r"<h1[^>]*font-size:(\d+)px", html)
    if not desktop:
        return ["no <h1> in the masthead"]
    if desktop.group(1) != "26":
        problems.append(f"desktop nameplate is {desktop.group(1)}px, the house size is 26px")
    phone = re.findall(r"max-width:\s*6[0-9]0px[^@]*?h1 \{ font-size:(\d+)px", html, re.S)
    if not phone:
        problems.append("no phone rule shrinks the nameplate")
    elif phone[0] != "22":
        problems.append(f"phone nameplate is {phone[0]}px, the house size is 22px")
    if not re.search(r"max-width:\s*6[0-9]0px[^@]*?mast-meta[^@]*?display:block", html, re.S):
        problems.append("the meta cell does not stack under the nameplate on a phone")
    return problems



def check_subject_is_the_house_format():
    """"<Edition> Daily Brief | <Weekday>, <Month> <D>, <Year>", the same in all
    four editions. A DIGEST_SUBJECT_STYLE variable used to append the day's lead
    story, so the subject differed from its siblings depending on a repo setting
    nobody would think to look at. Returns a list of problems, empty if none."""
    import os
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from send_email import build_subject
    problems = []
    now = datetime.now(ZoneInfo("America/New_York"))
    want = "Korea Daily Brief | " + now.strftime("%A, %B %-d, %Y")
    subj = build_subject(re_line="A | B | C", lead="A lead story")
    if subj != want:
        problems.append(f"subject is {subj!r}, expected {want!r}")
    if not re.fullmatch(r"Korea Daily Brief \| \w+, \w+ \d{1,2}, \d{4}", subj):
        problems.append(f"subject does not match the house pattern: {subj!r}")
    os.environ["DIGEST_SUBJECT_STYLE"] = "lead"
    try:
        if build_subject(lead="A lead story") != want:
            problems.append("DIGEST_SUBJECT_STYLE still changes the subject at runtime")
    finally:
        os.environ.pop("DIGEST_SUBJECT_STYLE", None)
    return problems


def check_no_raw_markdown_reaches_the_reader():
    """Every prose field must have its **bold** converted, not printed.

    The prompt asks for a name in double asterisks and a figure in single ones,
    and the renderer converts them. A field that skips the conversion ships the
    asterisks: the 10 September China brief carried eighteen, among them
    **Ford** and a half-open **Cynthia "Xanthi". Walking every field means a
    newly added one cannot leak quietly.
    """
    import copy
    import preview
    import render as render_mod
    prose = ("body", "body_text", "summary", "detail", "context", "text",
             "note", "analyst_note", "so_what", "headline", "central_argument")
    d = copy.deepcopy(preview.DIGEST)
    marks = {}

    def mark(o):
        if isinstance(o, dict):
            for k, v in list(o.items()):
                if k in prose and isinstance(v, str) and v.strip():
                    tok = f"MARK{len(marks)}"
                    marks[tok] = k
                    o[k] = f"**{tok}** tail."
                else:
                    mark(v)
        elif isinstance(o, list):
            for x in o:
                mark(x)

    mark(d)
    html = render_mod.render(d)
    problems = [f"{f}: ships literal ** to the reader"
                for f in sorted({f for t, f in marks.items() if f"**{t}**" in html})]

    d2 = copy.deepcopy(preview.DIGEST)
    d2["top_stories"][0]["body"] = "**<script>alert(1)</script>** and **A Name**"
    h2 = render_mod.render(d2)
    if "<script>" in h2:
        problems.append("emphasis smuggled markup past the escaper")
    if 'font-weight:700;">A Name</strong>' not in h2:
        problems.append("a genuine name no longer bolds")

    # The fixture does not populate every section, so walking it alone can pass
    # while an unexercised section still leaks. Two backstops: the walk must
    # have marked a meaningful number of fields, and the renderer's source must
    # carry no unwrapped prose site at all.
    if len(marks) < 8:
        problems.append(f"the walk only marked {len(marks)} fields; too few to mean anything")
    import re as _re
    from pathlib import Path as _P
    unwrapped = _re.findall(
        r'(?<!_emphasis\()\b_esc\(\w+\.get\("(detail|context|headline|note|body_text|body|summary)", ""\)\)',
        _P("render.py").read_text(encoding="utf-8"))
    for f in sorted(set(unwrapped)):
        problems.append(f"{f}: rendered without the emphasis conversion")
    return problems


def check_api_cost_is_recorded():
    """Recording spend has three parts, and any one can lapse without a symptom.

    A per-call ledger, a write of it into metrics.jsonl, and a workflow step
    that commits the file. The Japan edition had none of the three for months.
    This edition had the first two while its file lived only in an Actions
    cache that GitHub evicts after seven days, and .gitignore silently defeated
    the commit step that named it. Neither showed up as a failure, because a
    missing cost record looks exactly like a cheap week.
    """
    import inspect
    from pathlib import Path as _P
    import digest as _d
    problems = []
    src = inspect.getsource(_d)
    if "TOKEN_LEDGER" not in src and "_RUN_USAGE" not in src:
        problems.append("digest keeps no per-call token ledger")
    if "def get_run_usage" not in src and "def run_cost" not in src:
        problems.append("digest exposes no per-run usage total")

    run_src = _P("run.py").read_text(encoding="utf-8")
    if "metrics.jsonl" not in run_src:
        problems.append("run.py writes no metrics line")

    wf = _P(".github/workflows/daily-digest.yml")
    if wf.exists() and "metrics.jsonl" not in wf.read_text(encoding="utf-8"):
        problems.append("the workflow never commits metrics.jsonl, so it lives only in a cache")

    gi = _P(".gitignore")
    if gi.exists() and any(l.strip() == "metrics.jsonl" for l in gi.read_text().splitlines()):
        problems.append("metrics.jsonl is gitignored, which silently defeats the commit step")
    return problems


def check_coverage_audit():
    """A story three outlets ran must be flagged when the brief lacks it, and not otherwise.

    The words of a story have to appear together in one item: on 18 October
    "Samsung", "union" and "strike" each appeared in unrelated items, and a
    whole-brief match would have called a missed Samsung strike covered.
    """
    import coverage_audit as ca
    digest = {"top_stories": [{"headline": "North Korea tests AI-guided torpedo",
                               "body": "KCNA said the torpedo test succeeded."}],
              "business_economy": [{"headline": "Samsung shares rise", "body_text": "Chip demand."}],
              "calendar_watch": [{"event": "HD Hyundai union strike widens"}]}
    arts = [{"title": t, "source": s} for t, s in (
        ("North Korea tests AI-guided torpedo - Reuters", "Reuters"),
        ("N. Korea tests new AI torpedo - Yonhap", "Yonhap"),
        ("North Korea claims AI torpedo test - AP", "AP"),
        ("Samsung union launches general strike over bonuses - Reuters", "Reuters"),
        ("Samsung union begins general strike - Bloomberg", "Bloomberg"),
        ("Samsung workers stage general strike over bonus - Korea Herald", "Korea Herald"))]
    found = [m["headline"] for m in ca.missed({"tier1": arts}, digest)]
    problems = []
    if not any("Samsung" in h for h in found):
        problems.append("missed Samsung strike not flagged")
    if any("torpedo" in h.lower() for h in found):
        problems.append("covered torpedo story wrongly flagged")
    return problems


def check_audio_script_is_the_brief():
    """The narration may only say what the brief printed, in a form a voice can read.

    The audio edition is built from the digest rather than rewritten by a model
    precisely so it stays inside SOURCE-OR-SKIP. This guards that: every top
    story is narrated, every narrated story names its source, and nothing that
    a speech engine would mispronounce or read literally survives.
    """
    import re
    import podcast
    digest = {
        "digest_date": "2026-10-07",
        "re_line": "DPRK warns Seoul · ROK $747B plan",
        "morning_memo": ["**DPRK** warned the ROK over DMZ demining (더불어민주당)."],
        "top_stories": [
            {"headline": "DPRK rejects ROK mine investigation", "source": "NK News",
             "body": "ROK soldiers were injured near DPRK territory. https://x.y/z"},
            {"headline": "US-ROK talks resume on $22.3B plan", "source": "Yonhap",
             "body": "FM Cho Hyun met PM Han on Oct 3–5."},
        ],
        "market_indicators": {"usd_krw": {"value": "1,338.38", "change_pct": -0.4}},
        "kcna_delta": {"top_articles": [
            {"headline": "DPRK rejects ROK mine investigation", "summary": "Repeat of a top story."},
            {"headline": "Kim letter to Putin calls war sacred", "summary": "Sent ahead of Oct 10."},
            {"headline": "DPRK backs One China position", "summary": "Statement via KCNA."}],
            "bottom_line": "Alignment with Moscow."},
        "social_statements": [{"who": "Foreign Minister Cho Hyun", "handle_context": "@FMChoHyun",
                               "quote_text": "We will cooperate.", "analyst_note": "Corroborated (AEN20261007005700315)."}],
        "us_korea_deals": {"investment_package": {"known_deals": [
            {"company": "Encinal gas-fired power plant", "value": "$22.3B"}]}},
    }
    s = podcast.build_script(digest)
    problems = []
    for item in digest["top_stories"]:
        told = podcast._story(item)
        if told.split(".")[0] not in s:
            problems.append(f"top story not narrated: {item['headline']!r}")
    if "That's from" in s:
        problems.append("per-story attribution is back (removed at the editor's request)")
    for label, pattern in (("Hangul", r"[\uac00-\ud7a3]"), ("a URL", r"https?://"),
                           ("markdown asterisks", r"\*"), ('a bare "US"', r"\bUS\b"),
                           ("an unexpanded DPRK/ROK", r"\b(DPRK|ROK)\b"),
                           ('"the North Korea"', r"\bthe (North|South) Korea\b(?!n)"),
                           ('"North Korean" used as a noun', r"North Korean rejects")):
        if re.search(pattern, s):
            problems.append(f"narration still contains {label}")
    # The won: USD/KRW falling means the won strengthened. Saying "the won ...
    # down" reverses it, so the figure must be spoken as the dollar in won.
    if "The dollar is at 1,338 won, down about 0.4 percent" not in s:
        problems.append("USD/KRW not spoken as the dollar in won")
    if "Issue " in s:
        problems.append("issue number spoken on air")
    # The editor asked for the top KCNA articles every day, including one a
    # top story already told; the repeat filter used to drop all three.
    for a in digest["kcna_delta"]["top_articles"]:
        if podcast.speakable(a["headline"]).rstrip(".") not in s:
            problems.append(f"top KCNA article not narrated: {a['headline']!r}")
    if re.search(r"@\w|AEN\d|Corroborated", s):
        problems.append("social handle, wire ID or analyst footnote read aloud")
    # Segment breaks become silence: they must never be voiced or transcribed.
    if podcast.SEGMENT not in s:
        problems.append("no segment breaks, so no pauses between sections")
    if any(podcast.SEGMENT in c for c, _ in podcast._chunks(s)) or podcast.SEGMENT in podcast.spoken_text(s):
        problems.append("a segment marker would be read aloud or shown in the transcript")
    return problems


# ── Capitol Hill and Korea and the World ─────────────────────────────────────

def _hill_world_sample() -> dict:
    """A digest with both new sections and a collected hearing schedule."""
    return {
        "digest_date": "2026-10-19",
        "re_line": "Hill keeps USFK floor · Poland K2 deal",
        "morning_memo": ["a", "b", "c"],
        "top_stories": [{"headline": "DPRK fires ballistic missile", "source": "Yonhap",
                         "body": "The Joint Chiefs said the missile flew 300 km.", "url": "https://x/1"}],
        "capitol_hill": [
            {"url": "https://thehill.com/x", "source": "The Hill", "chamber": "Both",
             "category": "Legislation", "bill": "S. 2296",
             "headline": "NDAA keeps 28,500-troop floor for US forces in South Korea",
             "body_text": "The compromise bill bars funds to cut the force below 28,500."},
            {"url": "https://rollcall.com/x", "source": "Roll Call", "chamber": "Senate",
             "category": "Letter", "bill": None,
             "headline": "Senators urge visa fix for Korean workers at Georgia plant",
             "body_text": "Twelve senators asked the State Department to create a visa category."}],
        "korea_world": [
            {"url": "https://notesfrompoland.com/x", "source": "Notes from Poland", "region": "Europe",
             "category": "Defense exports", "headline": "Poland signs second K2 tank contract",
             "body_text": "Warsaw said the contract covers 180 tanks."}],
        "hill_calendar": [
            {"date": "2026-10-19", "time": "10:00 AM", "chamber": "Senate",
             "committee": "Foreign Relations", "title": "Hearings to examine the U.S.-ROK alliance.",
             "url": "https://www.senate.gov/committees/hearings_meetings.htm", "source": "Senate committee schedule"},
            {"date": "2026-10-22", "time": "", "chamber": "House", "committee": "House Foreign Affairs",
             "title": "Hearing: North Korea's Sanctions Evasion - October 22, 2026",
             "url": "https://foreignaffairs.house.gov/x", "source": "HFAC schedule"}],
    }


def check_new_sections_are_wired() -> list[str]:
    """Both sections reach every stage: caps, trim, validation, prompt, count, corpus.

    A section added to the prompt but not to the validator's list is never
    checked against the input feed, which is how an invented item ships.
    """
    import run
    import length_budget
    import corpus
    import podcast
    import weekly
    from digest import _count_digest_words
    problems = []
    text = _prompt_text()
    if run.SECTION_CAPS.get("capitol_hill") != (0, 4):
        problems.append(f"capitol_hill cap is {run.SECTION_CAPS.get('capitol_hill')}, expected (0, 4)")
    if run.SECTION_CAPS.get("korea_world") != (0, 3):
        problems.append(f"korea_world cap is {run.SECTION_CAPS.get('korea_world')}, expected (0, 3)")
    trimmed = {name for name, _floor in length_budget.TRIM_ORDER}
    for sec in ("capitol_hill", "korea_world"):
        if sec not in trimmed:
            problems.append(f"{sec} is not in length_budget.TRIM_ORDER")
        if sec not in run._ALL_ITEM_SECTIONS:
            problems.append(f"{sec} is not validated against the input feed (run._ALL_ITEM_SECTIONS)")
        if sec not in run._DEDUP_SECTIONS:
            problems.append(f"{sec} is not deduplicated (run._DEDUP_SECTIONS)")
        if sec not in corpus._DIGEST_ITEM_SECTIONS:
            problems.append(f"{sec} is not recorded in the corpus")
        if sec not in podcast._SCRIPT_KEYS:
            problems.append(f"{sec} is not given to the written audio script or its check")
        if f"- {sec}: array of 0-" not in text:
            problems.append(f"the prompt has no {sec} schema entry")
        if not weekly._summarize_digest({sec: [{"headline": "h"}]}).get(sec):
            problems.append(f"the weekly review does not read {sec}")
    if "hill_calendar" not in podcast._SCRIPT_KEYS:
        problems.append("hill_calendar is not visible to the audio script check")
    floor = dict(length_budget.TRIM_ORDER).get("rok_government")
    if floor != 5:
        problems.append(f"rok_government trim floor is {floor}, expected 5")
    d = _hill_world_sample()
    if _count_digest_words(d) <= _count_digest_words({k: v for k, v in d.items()
                                                     if k not in ("capitol_hill", "korea_world")}):
        problems.append("the word count does not see the new sections")
    for sec in ("capitol_hill", "korea_world"):
        block = text.split(f"- {sec}:", 1)[-1][:2500]
        if "empty" not in block.lower() or "memory" not in block.lower():
            problems.append(f"{sec}'s instructions do not say empty is fine and never to fill from memory")
    if "FM Cho Tae-yul" in text:
        problems.append("the rok_government example still names the previous foreign minister")
    return problems


def _prompt_text() -> str:
    """The user prompt with a small payload, built without any network call."""
    from digest import build_user_prompt
    payload = {"tier1": [], "tier2": [], "tier3": [], "tier4": []}
    return build_user_prompt(payload, "Monday, October 19, 2026")


def check_new_streams_reach_the_model() -> list[str]:
    """A Hill or world article must be in the prompt even on a 300-article day.

    The tier-1 block is cut at 140 by rank; an item from a feed that is mostly
    about something else would lose that cut every time. The streams have
    their own blocks, and the tier-1 block leaves them out so nothing is
    shown twice.
    """
    from digest import build_user_prompt
    problems = []
    filler = [{"source": "Yonhap English", "title": f"Seoul item {i}", "url": f"https://y/{i}",
               "summary": "", "lang": "EN"} for i in range(300)]
    hill = {"source": "Roll Call", "title": "House passes Korea visa bill", "lang": "EN",
            "url": "https://rollcall.com/hill-korea-visa", "summary": "", "stream": "capitol_hill"}
    world = {"source": "Korea-Poland", "title": "Poland signs K2 deal with Hyundai Rotem", "lang": "EN",
             "url": "https://example.org/poland-k2", "summary": "", "stream": "korea_world"}
    payload = {"tier1": filler + [hill, world], "tier2": [], "tier3": [], "tier4": [],
               "capitol_hill_articles": [hill], "korea_world_articles": [world]}
    text = build_user_prompt(payload, "Monday, October 19, 2026")
    for a in (hill, world):
        n = text.count(a["url"])
        if n == 0:
            problems.append(f"{a['source']} article never reaches the prompt")
        elif n > 1:
            problems.append(f"{a['source']} article is shown to the model {n} times")
    if digest._prompt_band({"source": "CRS Reports"}) != 0 or \
            digest._prompt_band({"source": "Congress.gov Bills"}) != 0:
        problems.append("Congress's own documents are not ranked as primary sources")
    return problems


def check_new_streams_sourcing() -> list[str]:
    """The Hill and world feeds follow the sourcing rules in CLAUDE.md.

    Not exempt from the relevance filter (none is Korea-relevant by
    construction), filtered so a National Assembly story or a Japan story does
    not leak in, and every outlet the prompt names for them is collected.
    """
    class _E(dict):
        def get(self, key, default=None):
            return dict.get(self, key, default)

    problems = []
    for name in list(collect.CAPITOL_HILL_FEEDS) + list(collect.KOREA_WORLD_FEEDS):
        if name in collect.KOREA_NATIVE_FEEDS:
            problems.append(f"{name!r} is exempt from the Korea filter but is not Korea-only")
    cases = [
        (collect._is_hill_relevant(_E(title="NDAA keeps troop floor in South Korea", summary=""),
                                   "The Hill Defense"), True, "an NDAA Korea item"),
        (collect._is_hill_relevant(_E(title="Pentagon budget fight continues", summary=""),
                                   "The Hill Defense"), False, "a non-Korea defense item"),
        (collect._is_hill_relevant(_E(title="Korean lawmakers clash at National Assembly audit",
                                      summary="lawmakers"), "US Congress Korea"), False,
         "a National Assembly item from a search feed"),
        (collect._is_hill_relevant(_E(title="Senators introduce bill on South Korea deterrence",
                                      summary=""), "US Congress Korea"), True, "a Senate bill on Korea"),
        (collect._is_world_relevant(_E(title="Poland signs K2 tank deal with South Korea", summary="")),
         True, "a Poland arms deal"),
        (collect._is_world_relevant(_E(title="South Korea and Japan extend currency swap", summary="")),
         False, "a Japan-Korea item (northeast_asia's)"),
    ]
    for got, want, label in cases:
        if got != want:
            problems.append(f"filter {'drops' if want else 'admits'} {label}")
    # Every outlet the Hill block names must be collected.
    import inspect
    src = inspect.getsource(digest.build_user_prompt)
    m = re.search(r"Collected from ([^)]+)\)", src)
    if not m:
        problems.append("the CAPITOL HILL block no longer says what it is collected from")
    else:
        feeds = " ".join(_all_feed_names()).lower()
        for outlet in (o.strip() for o in m.group(1).split(",")):
            token = outlet.lower().replace("committee sites", "hfac")
            if token not in feeds:
                problems.append(f"the Hill block names {outlet!r} but no feed collects it")
    # The calendar: dated by the schedule, filtered by title, empty on failure.
    from datetime import date
    xml = (b'<?xml version="1.0"?><css_meetings_scheduled><meetings>'
           b'<meeting><committee>Foreign Relations</committee><date>21-OCT-2026 10:00 AM</date>'
           b'<matter>Hearings to examine the U.S.-Republic of Korea alliance.</matter></meeting>'
           b'<meeting><committee>Agriculture</committee><date>21-OCT-2026 10:00 AM</date>'
           b'<matter>Hearings to examine the farm bill.</matter></meeting>'
           b'<meeting><committee>Armed Services</committee><date>02-DEC-2026 09:30 AM</date>'
           b'<matter>Hearings to examine USFK posture.</matter></meeting></meetings></css_meetings_scheduled>')
    ev = collect.filter_hill_events(collect._parse_hill_schedule(xml, "Senate committee schedule"),
                                    date(2026, 10, 19), date(2026, 10, 26))
    if [e["date"] for e in ev] != ["2026-10-21"]:
        problems.append(f"calendar filter kept {[e['title'] for e in ev]}, expected only the Korea hearing")
    if collect._parse_hill_schedule(b"<html>not a schedule", "Senate committee schedule"):
        problems.append("an unreadable schedule produced events")
    return problems


def check_new_sections_render() -> list[str]:
    """Placed after US-Korea and Northeast Asia, hidden when empty, dark-mode safe."""
    import copy
    import preview
    import render as r
    problems = []
    d = copy.deepcopy(preview.DIGEST)
    d.update(copy.deepcopy(_hill_world_sample()))
    html = r.render(copy.deepcopy(d))
    pos = {a: html.find(f'name="{a}"') for a in ("trade", "hill", "business", "nea", "world")}
    if pos["hill"] < 0 or pos["world"] < 0:
        problems.append("a new section did not render with items present")
    else:
        if pos["trade"] >= 0 and not pos["trade"] < pos["hill"]:
            problems.append("Capitol Hill renders before the US-Korea material")
        if pos["business"] >= 0 and not pos["hill"] < pos["business"]:
            problems.append("Capitol Hill is not directly after the US-Korea material")
        if pos["nea"] >= 0 and not pos["nea"] < pos["world"]:
            problems.append("Korea and the World renders before Northeast Asia")
    if "Coming up on the Hill" not in html:
        problems.append("no Coming up on the Hill line with a hearing in the week")
    head = html[:html.find('name="top-stories"')]
    if "Senate Foreign Relations hearing" not in head:
        problems.append("today's hearing is missing from the Happening today strip")
    missing = r._check_dark_coverage(html)
    if missing:
        problems.append("dark mode: " + "; ".join(missing))
    # Empty: no bar, no anchor.
    e = copy.deepcopy(d)
    e["capitol_hill"], e["korea_world"], e["hill_calendar"] = [], [], []
    h2 = r.render(e)
    for a in ("hill", "world"):
        if f'name="{a}"' in h2:
            problems.append(f"#{a} renders with nothing in it")
    # Calendar feeds failed: the items still render, with no calendar line.
    f = copy.deepcopy(d)
    f.pop("hill_calendar")
    h3 = r.render(f)
    if 'name="hill"' not in h3 or "Coming up on the Hill" in h3:
        problems.append("Capitol Hill does not render cleanly without the calendar")
    return problems


def check_new_sections_audio() -> list[str]:
    """Narrated when present, silent when empty, and no false alarms from the check."""
    import copy
    import podcast
    problems = []
    d = _hill_world_sample()
    s = podcast.build_script(d)
    for lead in ("On Capitol Hill.", "Beyond the region.", "Coming up on the Hill"):
        if lead not in s:
            problems.append(f"audio script has no {lead!r} segment")
    if "Senate Foreign Relations hearing" not in s.split("\nFirst, ")[0]:
        problems.append("today's hearing is not in the audio's Happening today line")
    e = copy.deepcopy(d)
    e["capitol_hill"], e["korea_world"], e["hill_calendar"] = [], [], []
    s2 = podcast.build_script(e)
    if "Capitol Hill" in s2 or "Beyond the region" in s2:
        problems.append("audio reads an empty new section")
    # A written script that says only what the brief says must pass the check.
    when = podcast._spoken_date(d)
    written = (f"This is the Korea Daily Brief from the CSIS Korea Chair. It's {when}.\n\n"
               "On Capitol Hill, the NDAA keeps a 28,500-troop floor for U.S. forces in South Korea. "
               "Senate Foreign Relations holds a hearing today on the alliance. On Thursday, House "
               "Foreign Affairs looks at North Korea's sanctions evasion.\n\n"
               "Beyond the region, Poland signed a second K2 tank contract, covering 180 tanks.\n\n"
               f"That's the Korea Daily Brief for {when}. The full text, with a link to every "
               "source, is in today's email.")
    alarms = podcast.check_script(written, d, when)
    if alarms:
        problems.append("check_script flags facts the brief carries: " + "; ".join(alarms[:4]))
    return problems


def check_audio_extras():
    """Chapters, transcript, feed tags, player page and AI disclosure, offline.

    Built from a made-up timeline, no voice or network needed. Also proves the
    rule that matters most: when every new step fails, the episode is still
    produced exactly as before.
    """
    import os
    import tempfile
    import xml.etree.ElementTree as ET
    from pathlib import Path
    import listen
    import podcast
    problems = []
    when = "Sunday, October 18"
    digest = {"digest_date": "Sunday, October 18, 2026", "re_line": "DPRK torpedo · ROK surplus",
              "top_stories": [
                  {"headline": "North Korea tests AI torpedo — sixth event", "source": "Reuters",
                   "url": "https://example.com/a", "body": "KCNA reported a torpedo test."},
                  {"headline": "ROK trade surplus nears record", "source": "Yonhap",
                   "url": "https://example.com/b", "body": "The surplus grew."}]}
    script = (f"{podcast.opening_line(when)}\n\nThree things today: a torpedo and trade.\n\n---\n\n"
              "First, North Korea tests an AI torpedo. KCNA reported a torpedo test.\n\n---\n\n"
              "Second, South Korea's trade surplus nears a record. The surplus grew.\n\n---\n\n"
              "Finally, the markets. That's the Korea Daily Brief for Sunday, October 18.")
    # Disclosure: spoken in the opening, printed in feed and page, never flagged.
    if podcast.SPOKEN_DISCLOSURE not in podcast.opening_line(when):
        problems.append("the opening line no longer carries the AI disclosure")
    if podcast.SPOKEN_DISCLOSURE not in podcast.build_script(digest).split("\n")[0]:
        problems.append("the assembled script does not open with the disclosure")
    flagged = podcast.check_script(podcast.opening_line(when) + " The surplus grew.", digest, when)
    if flagged:
        problems.append(f"check_script flags the disclosure line: {flagged}")
    for needle in ("{opening}", '"First, ..."', "ten minutes", "email for the sources"):
        if needle not in podcast._SCRIPT_SYSTEM:
            problems.append(f"script prompt lost its signposting: {needle!r}")
    # A timeline as _master reports it: 4 segments, one split over two requests.
    chunks = [{"start": 2.4, "end": 9.0, "segment": 0, "text": podcast.segments(script)[0]},
              {"start": 10.5, "end": 14.0, "segment": 1, "text": "First, North Korea tests an AI torpedo."},
              {"start": 14.7, "end": 18.0, "segment": 1, "text": "KCNA reported a torpedo test."},
              {"start": 19.5, "end": 25.0, "segment": 2, "text": podcast.segments(script)[2]},
              {"start": 26.5, "end": 30.0, "segment": 3, "text": podcast.segments(script)[3]}]
    if [n for _, _, n in podcast._chunks_indexed(script)] != [0, 1, 2, 3]:
        problems.append("requests are not tagged with their segment")
    ch = listen.build_chapters(chunks, script, digest, "written", 33.0)
    if [c["startTime"] for c in ch] != [0.0, 10.5, 19.5, 26.5] or ch[-1]["endTime"] != 33.0:
        problems.append(f"chapter times wrong: {[c['startTime'] for c in ch]}")
    if not ch[1]["title"].startswith("North Korea tests AI torpedo") or ch[1].get("url") != "https://example.com/a":
        problems.append(f"a lead story chapter is not titled and linked from its story: {ch[1]}")
    v = listen.vtt(chunks)
    if not v.startswith("WEBVTT\n") or "00:00:10.500 --> " not in v or "\n\n\n" in v:
        problems.append("VTT is malformed or mistimed")
    # The feed: well-formed, namespaced, still blocked, OP3 switchable.
    ep = {"date": "2026-10-18", "title": "Korea Daily Brief | Sunday, October 18", "summary": "S",
          "file": "digest_2026-10-18.mp3", "bytes": 1, "seconds": 600,
          "chapters": "digest_2026-10-18.chapters.json", "transcript": "digest_2026-10-18.vtt",
          "transcript_text": "digest_2026-10-18.txt", "page": "listen/2026-10-18.html",
          "notes": listen.show_notes(digest)}
    old = os.environ.pop("PODCAST_OP3", None)
    try:
        root = ET.fromstring(podcast._feed_xml([ep], "https://h.example/x"))
        ns = "{https://podcastindex.org/namespace/1.0}"
        item = root.find("channel/item")
        if item.find(f"{ns}chapters") is None or len(item.findall(f"{ns}transcript")) != 2:
            problems.append("podcast:chapters / podcast:transcript missing or not namespaced")
        if root.find("channel/{http://www.itunes.com/dtds/podcast-1.0.dtd}block") is None:
            problems.append("itunes:block was dropped from the feed")
        if not item.find("enclosure").get("url").startswith("https://op3.dev/e/h.example/"):
            problems.append("OP3 prefix not on by default")
        desc = item.find("description").text
        from html import escape
        if "https://example.com/a" not in desc or escape(podcast.DISCLOSURE) not in desc or "digest_2026-10-18.html" not in desc:
            problems.append("show notes lack source links, the brief link, or the disclosure")
        os.environ["PODCAST_OP3"] = "0"
        if podcast.measured("https://h.example/x.mp3") != "https://h.example/x.mp3":
            problems.append("PODCAST_OP3=0 does not turn the prefix off")
    except ET.ParseError as e:
        problems.append(f"podcast.xml is not well-formed: {e}")
    finally:
        os.environ.pop("PODCAST_OP3", None)
        if old is not None:
            os.environ["PODCAST_OP3"] = old
    page = listen.render_page(date_slug="2026-10-18", digest=digest, web_base="https://h.example/x",
                              minutes=10, chapters=ch, chunks=chunks, script=script,
                              notes=listen.show_notes(digest), episodes=None)
    for needle, what in (("<audio", "an audio player"), ('data-t="10.5"', "seekable chapters"),
                         ("Transcript", "the transcript"), ("../digest_2026-10-18.html", "a link to the brief"),
                         ("podcast://h.example/x/podcast.xml", "Apple Podcasts"), ("overcast://", "Overcast"),
                         ("pktc://subscribe/", "Pocket Casts"), ("Copy feed URL", "copy feed"),
                         (podcast.DISCLOSURE.replace("'", "&#x27;"), "the AI disclosure"),
                         ("prefers-color-scheme:dark", "dark mode")):
        if needle not in page:
            problems.append(f"player page lacks {what}")
    if "spotify" in page.lower():
        problems.append("player page offers Spotify, which cannot take a private feed")
    # Failure never blocks: every new step raising still yields the episode.
    saved = (podcast.synthesize, podcast._previous_issue, listen.build_chapters,
             listen.write_pages, listen.show_notes, listen.vtt)

    def boom(*a, **k):
        raise RuntimeError("injected")

    def fake_synth(s, path):
        path.write_bytes(b"\x00" * 100)
        return {"tts_model": "m", "tts_voice": "v", "audio_bytes": 100, "audio_seconds": 600,
                "_chunks": chunks}
    import contextlib
    import io
    # produce() reports these injected failures as GitHub annotations, which is
    # right in a real run and wrong here: printed straight through, every daily
    # run showed "Player page skipped: injected" beside the real warnings.
    # Captured instead, and checked, so the warning path is still proven.
    captured = io.StringIO()
    try:
        podcast.synthesize, podcast._previous_issue = fake_synth, (lambda s: None)
        listen.build_chapters = listen.write_pages = listen.show_notes = listen.vtt = boom
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(captured):
            rec = podcast.produce(digest, Path(tmp), "", "2026-10-18")
            if not rec or "listen_page" in rec or "_chunks" in rec:
                problems.append("a failing chapter/page step changed or blocked the episode")
            if not (Path(tmp) / "latest.mp3").exists():
                problems.append("a failing chapter/page step stopped latest.mp3")
        if "::warning title=Player page skipped::injected" not in captured.getvalue():
            problems.append("a failing player page no longer raises an annotation for the operator")
    except Exception as e:                                      # noqa: BLE001
        problems.append(f"a failing new audio step raised out of produce(): {e}")
    finally:
        (podcast.synthesize, podcast._previous_issue, listen.build_chapters,
         listen.write_pages, listen.show_notes, listen.vtt) = saved
    return problems


def check_korean_units_are_scaled() -> list[str]:
    """847억 달러 is $84.7B. Printed as $847B, and as "$1 trillion" in the memo.

    The prompt states the rule; magnitude_warnings must catch a figure ten
    times its cited Korean source even when it is not a trade balance, and
    must not flag the correct figure or the $350B pledge.
    """
    import run
    problems = []
    if "847억 달러 is $84.7 billion" not in digest.SYSTEM_PROMPT:
        problems.append("the prompt has no 억/조 conversion rule")
    src = "뉴시스 — 대미 무역흑자 847억 달러…美 1000억弗 돌파 목전"
    bad = {"key_stat": {"number": "$847B", "label": "Exports to the US, Jan-Sep",
                        "context": "Shipments reached $847B.", "source": src},
           "morning_memo": ["Exports to the US hit $847B through September."]}
    found = " ".join(run.magnitude_warnings(bad))
    if "$847B" not in found:
        problems.append("a $847B figure from an 847억 달러 source is not flagged")
    if "morning memo" not in found:
        problems.append("the same wrong figure in the morning memo is not flagged")
    good = {"key_stat": {"number": "$84.7B", "label": "Exports to the US",
                         "context": "Shipments reached $84.7B; the $350B pledge is unchanged.",
                         "source": src}}
    if run.magnitude_warnings(good):
        problems.append(f"a correct $84.7B is flagged: {run.magnitude_warnings(good)}")
    return problems


def check_process_notes_never_reach_readers() -> list[str]:
    """'See source article for name', '(implied)', 'per scope rules' all shipped."""
    import run
    problems = []
    if "Never describe your own process" not in digest.SYSTEM_PROMPT.splitlines()[-1]:
        problems.append("the process-note rule is not the last line of the system prompt")
    d = {
        "rok_personnel": [{"name": "See source article for name", "position": "Vice minister",
                           "action": "appointed"},
                          {"name": "Kim Ji-yong", "position": "SCIA director", "action": "nominated"}],
        "rok_assembly": [{"committee": "National Assembly (unspecified committee)",
                          "action": "Audit of KEPCO breach", "detail": "Members pressed KEPCO."},
                         {"committee": "Intelligence Committee (implied)", "action": "NIS briefing",
                          "detail": "The NIS briefed members on the DPRK."}],
        "us_korea_deals": {"deals": [{"headline": "Hyundai $15.5B India investment",
                                      "parties": "Hyundai Motor Group — India",
                                      "detail": "A Korea-India deal; excluded per scope rules."}]},
        "top_stories": [{"headline": "Seoul demands apology", "url": "https://x/1",
                         "body": "Seoul recalled its envoy. It continues to demand an apology as of today's reporting."}],
    }
    run._strip_process_notes(d)
    run._drop_nameless_personnel(d)
    text = json.dumps(d, ensure_ascii=False)
    for phrase in ("See source", "(implied)", "unspecified", "scope rules", "today's reporting"):
        if phrase.lower() in text.lower():
            problems.append(f"{phrase!r} survived the validators")
    if [p["name"] for p in d["rok_personnel"]] != ["Kim Ji-yong"]:
        problems.append("the nameless personnel entry was not dropped, or a real one was")
    if d["us_korea_deals"]["deals"]:
        problems.append("a deal whose detail was only a process note was kept")
    if d["top_stories"][0]["body"] != "Seoul recalled its envoy.":
        problems.append(f"the note sentence was not cut cleanly: {d['top_stories'][0]['body']!r}")
    if not run._PLACEHOLDER_NAME_RE.search("See source article for name"):
        problems.append("_PLACEHOLDER_NAME_RE does not catch 'see source'")
    return problems


def check_non_us_deals_are_filtered() -> list[str]:
    """Match the US on the headline and parties, never on the detail or note."""
    import run
    problems = []
    deals = [
        {"headline": "Hyundai Motor Group announces $15.5B investment in India",
         "parties": "Hyundai Motor Group — India operations",
         "detail": "Not a us-korea deal.", "note": "us-korea scope", "sector": "Business"},
        {"headline": "Samsung Heavy wins Oceania LNG carrier order", "parties": ["Samsung Heavy"],
         "detail": "Industry analysts expect more business."},
        {"headline": "LS Electric wins transformer order in US", "parties": ["LS Electric"]},
        {"headline": "Hanwha Ocean expands Philly Shipyard",
         "parties": ["Hanwha Ocean", "Philly Shipyard"], "detail": ""},
        {"headline": "Trump touts Hyundai's Georgia plant", "parties": "Hyundai Motor Group"},
    ]
    d = {"us_korea_deals": {"deals": deals}}
    run._filter_non_us_deals(d)
    kept = [x["headline"] for x in d["us_korea_deals"]["deals"]]
    if any("India" in h or "Oceania" in h for h in kept):
        problems.append(f"a non-US deal passed: {kept}")
    if len(kept) != 3:
        problems.append(f"a US deal was dropped: {kept}")
    return problems


def check_calendar_items_render() -> list[str]:
    """26 model items over ten days rendered as 0: the shapes did not match.

    The model returned {date, event}; merge and render read {month, day,
    headline}. Both must now render, in Upcoming and in Happening today, and
    in the audio edition; past, undated and off-topic items must not.
    """
    import korea_calendar
    import podcast
    import render
    import run
    from datetime import date
    problems = []
    text = _prompt_text()
    block = text.split("- calendar_watch:", 1)[-1][:1200]
    for field in ('month ("Oct")', "day (integer", "headline (under 12 words)", "detail", "source"):
        if field not in block:
            problems.append(f"the calendar_watch schema does not name {field!r}")
    today = date(2026, 10, 18)
    items = [
        {"date": "Oct 19-23, 2026", "event": "HD Hyundai Heavy union widens partial strike",
         "detail": "Shipbuilding output at risk.", "source": "경향신문"},
        {"month": "Oct", "day": 20, "headline": "Hoguk field exercise begins",
         "detail": "Annual ROK exercise.", "source": "Yonhap"},
        {"date": "Oct 18, 2026", "event": "Telemedicine rules published", "source": "동아일보"},
        {"date": "Oct 20, 2026", "event": "KBO semi-playoff Game 3 — KIA vs LG", "source": "동아일보"},
        {"date": "November 2026 (no fixed date)", "event": "SCM after the midterms", "source": "Yonhap"},
        {"date": "Oct 12, 2026", "event": "Audit hearing", "source": "Newsis"},
    ]
    merged = korea_calendar.merge(items, today)
    heads = [m["headline"] for m in merged]
    for want in ("HD Hyundai Heavy union widens partial strike", "Hoguk field exercise begins"):
        if want not in heads:
            problems.append(f"{want!r} did not survive merge")
    for unwanted in ("KBO", "SCM", "Audit hearing"):
        if any(unwanted in h for h in heads):
            problems.append(f"{unwanted!r} should have been dropped from the calendar")
    d = {"digest_date": "Sunday, October 18, 2026", "calendar_watch": items}
    if "Telemedicine rules published" not in render._happening_today(d):
        problems.append("Happening today does not read a {date, event} item")
    if "Telemedicine rules published" not in podcast.happening_today(d):
        problems.append("the audio's happening_today does not read a {date, event} item")
    norm = {"calendar_watch": [dict(i) for i in items]}
    run._normalize_calendar(norm, today=today)
    if not all({"month", "day", "headline"} <= set(i) for i in norm["calendar_watch"]):
        problems.append("postprocessing leaves calendar items without month/day/headline")
    html = render.render({"digest_date": "Sunday, October 18, 2026", "calendar_watch": items,
                          "top_stories": [], "morning_memo": []})
    if "Hoguk field exercise begins" not in html or 'id="upcoming"' not in html:
        problems.append("Upcoming does not render the model's items")
    return problems


def check_email_fits_gmail() -> list[str]:
    """Gmail clips past 102,400 bytes. The byte guard must trim until it fits.

    Trims only from length_budget's TRIM_ORDER, so top stories survive, and
    stops at the floors rather than looping.
    """
    import run
    problems = []
    if run.EMAIL_BYTE_BUDGET >= run.GMAIL_CLIP_BYTES:
        problems.append("the byte budget is not under Gmail's clip")

    def fake_render(d):
        n = sum(len(d.get(k) or []) for k in ("also_today", "overnight_items", "business_economy",
                                              "top_stories", "social_statements"))
        return "<html><body>" + ("x" * 5_000 + "\n") * n + "</body></html>"
    d = {"top_stories": [{}] * 4, "overnight_items": [{}] * 8, "business_economy": [{}] * 6,
         "also_today": [{"headline": f"wire {i}"} for i in range(6)],
         "social_statements": [{}] * 3}
    html, log = run.fit_email_bytes(d, fake_render, budget=100_000)
    if len(html.encode()) > 100_000:
        problems.append(f"fit_email_bytes left {len(html.encode()):,} bytes over a 100,000 budget")
    if len(d["top_stories"]) != 4:
        problems.append("fit_email_bytes trimmed top_stories")
    if len(d["also_today"]) >= 6 or not log:
        problems.append("fit_email_bytes did not trim from the TRIM_ORDER tail first")
    # A brief that cannot fit stops at the floors instead of looping.
    huge = {"top_stories": [{}] * 40}
    html, log = run.fit_email_bytes(huge, fake_render, budget=1_000)
    if not log or "floor" not in log[-1]:
        problems.append("fit_email_bytes does not report when nothing more may be trimmed")
    if "1,700-2,000 WORDS" not in _prompt_text():
        problems.append("the prompt's length band is not the one the ceiling enforces")
    return problems


def check_english_only():
    """No Korean script on the page except a translated quote."""
    import english
    problems = []
    d = {"top_stories": [{"headline": "x", "source": "뉴시스 / 경향신문",
                          "src_line": "뉴시스 — '대중·대미 무역수지 4년만에' ", "body": "A 경향신문 editorial said so."}],
         "rok_government": [{"ministry": "MND", "ministry_korean": "국방부", "source_label": "뉴시스"}],
         "public_sentiment": {"party_ruling": {"party": "Democratic Party", "party_kr": "더불어민주당"}},
         "social_statements": [{"quote_text": 'Lee said "국민이 주인" ("the people are the owners").'}],
         "official_x_posts": [{"who": "MSIT Minister", "quote_text": "보스턴컨설팅그룹이 우리나라를 선도국으로 평가했습니다."}],
         "overnight_items": [{"headline": "y", "body": "Officials said 비상 without explanation."}]}
    warns = english.apply(d)
    if d["top_stories"][0]["source"] != "Newsis / Kyunghyang Shinmun":
        problems.append(f"outlet names not mapped: {d['top_stories'][0]['source']!r}")
    if english.HANGUL.search(d["top_stories"][0]["src_line"]):
        problems.append("Korean headline left in a source line")
    if "ministry_korean" in d["rok_government"][0] or "party_kr" in d["public_sentiment"]["party_ruling"]:
        problems.append("Korean-only label fields kept")
    if "Kyunghyang Shinmun editorial" not in d["top_stories"][0]["body"]:
        problems.append("outlet name in prose not mapped")
    if any("social_statements" in w for w in warns):
        problems.append("a translated quote was flagged")
    if d.get("official_x_posts"):
        problems.append("an untranslated Korean X post was kept")
    if not any("overnight_items" in w for w in warns):
        problems.append("untranslated Korean in prose was not reported")
    return problems


def check_audio_formatting() -> list[str]:
    """The house rules for what the voice is sent, and the shape of the episode.

    Numbers, money, dates and acronyms are written for the ear; no character
    a voice reads literally or skips reaches it; the cues that open each
    segment are the same in the prompt, the assembled script and the chapter
    titles; the assembled script holds to about ten minutes; and the fact
    check still catches an invented figure, name or quotation after the
    brief is compared in its spoken form.
    """
    import re
    from array import array
    import listen
    import podcast
    problems = []
    sp = podcast.speakable
    for raw, want in (
            ("Exports hit $84.7B", "84.7 billion dollars"),
            ("a first-ever annual $1 trillion surplus", "1 trillion dollar surplus"),
            ("totaling $49.9B announced in Oct 2025", "49.9 billion dollars announced in October 2025"),
            ("KOSPI -7.6%; won +0.4%", "KOSPI down 7.6 percent; won up 0.4 percent"),
            ("polled Oct 13-15", "polled October 13 to 15"),
            ("Q3 revenue; in Q3 2026", "third-quarter revenue; in the third quarter of 2026"),
            ("₩1.2 trillion", "1.2 trillion won"),
            ("~28,500 USFK troops", "about 28,500 U.S. Forces Korea troops"),
            ("UNC clarified; the armistice grants UNC authority", "The U.N. Command clarified; the armistice grants U.N. Command authority"),
            ("from UNC's perspective", "from the U.N. Command's perspective"),
            ("IAEA said", "The International Atomic Energy Agency said"),
            ("the NDAA keeps the floor", "the National Defense Authorization Act keeps"),
            ("a CRS report", "a Congressional Research Service report"),
            ("the BOK held", "the Bank of Korea held"),
            ("wartime operational control (OPCON) transfer", "wartime operational control transfer"),
            ("an SLBM and a ICBM", "a submarine-launched ballistic missile and an intercontinental"),
            ("DPRK rejects ROK sovereignty claim", "North Korea rejects South Korean sovereignty claim"),
            ("NK-Russia ties; Daily NK", "North Korea-Russia ties; Daily N.K."),
            ("Gen. Xavier Brunson at 6:14 pm", "General Xavier Brunson at 6:14 p.m."),
            ("US and UN officials", "U.S. and U.N. officials"),
            ("Agency (중대범죄수사청 / SCIA) said", "Agency said"),
            ("Lee said \"고인의 희생을 잊지 않겠습니다. ['I will not forget.']\"", "I will not forget."),
            ("North Korea SLCM test (5th in month)", "test, 5th in month."),
            ("Bank of Korea · rate → 2.50% ▲", "Bank of Korea, rate to 2.50 percent up.")):
        got = sp(raw)
        if want.lower() not in got.lower():
            problems.append(f"speakable({raw!r}) gave {got!r}, wanted {want!r}")
    bad_chars = re.compile(r"[\u2014\u2015\u2013·→←↑↓▲▼•()\[\]{}/*%$&#@~\uac00-\ud7a3]|https?://")
    bad_abbr = re.compile(r"\b(?:DPRK|ROK|USFK|UNC|BOK|NDAA|CRS|IAEA|OPCON|SLCMs?|ICBMs?|MOFA|NK|US|UN|Q[1-4])\b")
    long = ("The ministry said the measure, first floated in the spring, would be reviewed again "
            "by the end of the year after consultations with lawmakers and industry. ") * 4
    d = {"digest_date": "2026-10-19", "re_line": "DPRK SLCM test · USFK sovereignty row · KOSPI -7.6%",
         "top_stories": [{"headline": f"Lead {n} headline", "source": "Yonhap",
                          "body": f"Story {n}: DPRK fired an SLCM (5th in month) — per KCNA — and "
                                  f"USFK said ~28,500 troops stay; IAEA cited Q3 data. " + long}
                         for n in range(4)],
         "kcna_delta": {"top_articles": [
             {"headline": "North Korea tests AI torpedo — KCNA", "source": "KCNA", "summary": "A test."},
             {"headline": "North Korea tests AI torpedo, KCNA says — Reuters", "source": "Reuters",
              "summary": "Reuters on the same test."}],
             "bottom_line": "The surge goes on.", "days_since_last_appearance": 1},
         "overnight_items": [{"headline": f"Wire item {n} on topic {chr(65 + n)}{n}x",
                              "body_text": f"Item {n} about subject{n} and matter{n}: " + long} for n in range(8)],
         "also_today": [{"headline": f"Also {n} zeta{n}", "body_text": f"Extra{n} detail{n}. " + long} for n in range(5)],
         "social_statements": [{"who": "FM Cho Hyun", "quote_text": "고인의 희생을 잊지 않겠습니다. ['US ties are firm.']"}],
         "public_sentiment": {"presidential_approval": {"value": "39%", "source": "Gallup Korea (Oct 13-15)",
                                                        "last_updated": "October 13-15, 2026", "trend": "up"}},
         "calendar_watch": [{"date": "Oct 20", "event": "ROK Hoguk exercise begins"},
                            {"date": "Nov", "event": "NDAA conference (CRS brief)"}],
         "market_indicators": {"kospi": {"value": "5,668.12", "change_pct": 2.03},
                               "bok_rate": {"value": "2.50%"}}}
    s = podcast.build_script(d)
    spoken = podcast.spoken_text(s)
    if bad_chars.search(spoken):
        problems.append(f"a character the voice would read reaches it: {bad_chars.search(spoken).group(0)!r}")
    if bad_abbr.search(spoken):
        problems.append(f"an acronym a listener can't decode reaches the voice: {bad_abbr.search(spoken).group(0)!r}")
    words = len(spoken.split())
    if words > podcast.AUDIO_WORDS + 60:
        problems.append(f"assembled script runs {words} words, over the ten-minute budget")
    for cue in (*podcast.LEAD_CUES[:4], podcast.CUE_PYONGYANG, podcast.CUE_MARKETS):
        if f"\n{cue} " not in "\n" + s:
            problems.append(f"assembled script lost a segment it must keep: {cue!r}")
    if "last seen in public yesterday" not in s or s.count("tests AI torpedo") > 1:
        problems.append("Pyongyang segment repeats an article or misstates Kim's absence")
    if "The Bank of Korea's base rate is 2.5 percent" not in s or "October 13 to 15" not in s:
        problems.append("markets or poll date not spoken as a presenter says them")
    # Cues: the same words in the prompt, the assembled script and the chapters.
    for cue in (*podcast.LEAD_CUES[:3], podcast.CUE_PYONGYANG, podcast.CUE_ROUNDUP,
                podcast.CUE_HILL, podcast.CUE_WORLD, podcast.CUE_MARKETS):
        if cue not in podcast._SCRIPT_SYSTEM:
            problems.append(f"the script prompt does not use the cue {cue!r}")
    titled = [lead for lead, _ in listen._LEAD_TITLES]
    for cue in podcast._SECTION_LEADS:
        if cue in podcast.LEAD_CUES:
            if not listen._ORDINAL_CUE.match(cue + " "):
                problems.append(f"a lead cue gets no lead-story chapter: {cue!r}")
        elif not any(cue.startswith(t) for t in titled):
            problems.append(f"a segment cue has no chapter title: {cue!r}")
    # The check compares against the brief in spoken form, and still catches inventions.
    when = podcast._spoken_date(d)
    if podcast.check_script(s, d, when):
        problems.append(f"check_script flags the assembled script: {podcast.check_script(s, d, when)[:3]}")
    for invented in ("U.S. Forces Korea said 29,500 troops stay.", "Senator Wexley said so.",
                     'The minister said: "We will never accept the new conditions at all."'):
        if not podcast.check_script(f"{podcast.opening_line(when)}\n\n{invented}", d, when):
            problems.append(f"check_script no longer catches an invention: {invented!r}")
    # Respellings reach the voice only.
    if podcast.for_voice("KOSPI and Choe Son Hui") != "Kospi and Chweh Son-hee" or "Kospi" in spoken:
        problems.append("pronunciation respellings leak into the script or do not reach the voice")
    # Pauses are exact: a request's padding is trimmed before they are added.
    pad = array("h", [0] * 2400 + [8000, -8000] * 1200 + [0] * 2400).tobytes()
    trimmed = len(podcast._trim_silence(pad)) // 2
    if not 2400 <= trimmed <= 2400 + 2 * int(podcast.EDGE_SILENCE * podcast.PCM_RATE) + 2:
        problems.append(f"silence trim left {trimmed} samples of a 2,400-sample sound")
    return problems


def check_design_preview_goes_only_to_preview_list():
    """The candidate design reaches DESIGN_PREVIEW_TO alone, with the same issue."""
    import json, os, run, render
    problems, sent = [], []
    d = {"digest_date": "2026-10-19", "re_line": "Test line for the subject",
         "top_stories": [{"headline": "Lead story", "body": "Body text.", "category_tag": "DPRK"}],
         "morning_memo": ["One.", "Two.", "Three."]}
    before = json.dumps(d, sort_keys=True)
    saved_env, saved_design = os.environ.get("DESIGN_PREVIEW_TO"), render.DESIGN
    try:
        os.environ.pop("DESIGN_PREVIEW_TO", None)
        if run.send_design_preview(d, lambda *a, **k: sent.append(k)):
            problems.append("a preview went out with DESIGN_PREVIEW_TO unset")
        os.environ["DESIGN_PREVIEW_TO"] = "preview@example.org"
        to = run.send_design_preview(d, lambda html, **k: sent.append((html, k)), "Lead story")
        if to != ["preview@example.org"] or len(sent) != 1:
            problems.append(f"preview recipients wrong: {to}")
        else:
            html, k = sent[0]
            if k.get("recipients") != ["preview@example.org"]:
                problems.append("preview not limited to the preview list")
            if not str(k.get("subject", "")).startswith("[Design preview]"):
                problems.append("preview subject not marked")
            if "%%V2N" in html or "Lead story" not in html:
                problems.append("preview did not render the candidate design")
        if render.DESIGN != saved_design:
            problems.append("preview left render.DESIGN changed for the live send")
        if json.dumps(d, sort_keys=True) != before:
            problems.append("preview mutated the digest")
        render.DESIGN = run.PREVIEW_DESIGN
        if run.send_design_preview(d, lambda *a, **k: sent.append(k)):
            problems.append("preview sent although the candidate is already live")
    finally:
        render.DESIGN = saved_design
        if saved_env is None:
            os.environ.pop("DESIGN_PREVIEW_TO", None)
        else:
            os.environ["DESIGN_PREVIEW_TO"] = saved_env
    return problems

def check_v2_status_line():
    """The Peninsula status line states only what the trackers hold; a missing fact drops out."""
    import render
    problems = []
    full = {"kcna_delta": {"kim_appearance_today": False, "days_since_last_appearance": 2,
                           "watch_flag": True, "silence_today": False},
            "bp_locations": [{"name": "A", "status": "alert"}, {"name": "B", "status": "elevated"},
                             {"name": "C", "status": "normal"}],
            "_bp_changes": ["A", "C"]}
    want = ["Kim last seen 2 days ago.", "KCNA watch flag up.",
            "New reporting at 2 of 3 monitored sites.", "Elevated or alert at 2 sites."]
    if render._v2_status_facts(full) != want:
        problems.append(f"full data gave {render._v2_status_facts(full)}")
    cases = [
        ("no kcna_delta", {k: v for k, v in full.items() if k != "kcna_delta"},
         lambda f: not any("Kim" in x or "KCNA" in x for x in f)),
        ("Kim days unknown", {**full, "kcna_delta": {"days_since_last_appearance": None, "watch_flag": False}},
         lambda f: not any("Kim" in x for x in f) and "No KCNA watch flag." in f),
        ("KCNA data unavailable", {**full, "kcna_delta": {"data_unavailable": True, "watch_flag": False}},
         lambda f: not any("KCNA" in x for x in f)),
        ("previous issue unread", {**full, "_bp_changes": None},
         lambda f: not any("reporting" in x for x in f)),
        ("a site without status", {**full, "bp_locations": full["bp_locations"] + [{"name": "D"}]},
         lambda f: not any("alert" in x for x in f)),
        ("seen today", {**full, "kcna_delta": {"kim_appearance_today": True, "days_since_last_appearance": 0}},
         lambda f: f[0] == "Kim seen in public today."),
    ]
    for label, d, ok in cases:
        if not ok(render._v2_status_facts(d)):
            problems.append(f"{label}: {render._v2_status_facts(d)}")
    if render._v2_status({}) != "":
        problems.append("an empty digest still drew a status line")
    line = render._v2_status(full)
    if any(x in line for x in ("·", "&middot;", "→", "&rarr;", "—", "&mdash;")):
        problems.append("status line uses a dot, arrow or em dash as a separator")
    # The Peninsula status line is gone from the top card; the KCNA flag line
    # sits in Pyongyang Watch, and the site names are the location watch's.
    if "KCNA watch flag up." not in line or "monitored sites" in line or "Kim last seen" in line:
        problems.append(f"the Pyongyang tracker line repeats facts shown elsewhere: {line!r}")
    html = _v2_render({**full, "digest_date": "Wednesday, October 21, 2026",
                       "web_url": "https://example.org/b/latest.html",
                       "top_stories": [{"headline": "Lead", "body": "Body."}],
                       "overnight_items": [{"headline": f"Item {i}", "source": "Yonhap"} for i in range(4)],
                       "bp_locations": [{"name": "THAAD Site, Seongju County", "status": "activity",
                                         "note": "Drawdown.", "last_source_date": "2026-10-20"},
                                        {"name": "Yongbyon", "status": "elevated", "note": "Up."}],
                       "_bp_changes": ["THAAD Site — Seongju County"]})
    if "Peninsula status" in html:
        problems.append("the Peninsula status line is still drawn")
    kc = html[html.find('name="kcna"'):]
    if "KCNA watch flag up" not in kc[:3000]:
        problems.append("the KCNA flag line is not in Pyongyang Watch")
    sat = html[html.find('name="satellite"'):]
    if "THAAD Site, Seongju County" not in sat or "Elevated or alert, 1 of 2 sites: Yongbyon" not in sat:
        problems.append("the location watch lost a site with new reporting (dash vs comma) or the elevated names")
    import run
    if run.bp_changes({"bp_locations": [{"name": "THAAD Site — Seongju County", "status": "a", "last_source_date": "x"}]},
                      {"bp_locations": [{"name": "THAAD Site, Seongju County", "status": "a", "last_source_date": "x"}]}):
        problems.append("run.bp_changes reports a site as changed when only its dash became a comma")
    return problems


def check_v2_stat_bar():
    """Stat of the day: the navy section bar (number, divider, capitals) over the blue body, a card like the rest."""
    import re as _r, render
    problems = []
    html = _v2_render({"digest_date": "Wednesday, October 21, 2026", "top_stories": [{"headline": "L", "body": "B."}],
                       "key_stat": {"number": "105%", "label": "Export growth", "context": "Chips.", "source": "Reuters"}})
    i = html.find('name="key-stat"')
    card = html[i:html.find("</table></div>", i)]
    bar = _r.search(r'class="sec-bar" style="background:#001F59;"><tr><td[^>]*>(.*?)</td>', card, _r.S)
    if not bar or "Stat of the day" not in bar.group(1) or not _r.search(r">\d\d</span>", bar.group(1)):
        problems.append("the stat has no numbered navy bar")
    if f'class="v2-in v2-stat" style="padding:14px 20px 16px;background:{render.TAEGUK_BLUE};' not in card:
        problems.append("the stat's body is not the blue card under the bar")
    if bar and card.find("105%") < card.find("sec-bar"):
        problems.append("the figure sits above the bar")
    import web_page
    page = web_page.build({"digest_date": "Wednesday, October 21, 2026", "date_slug": "2026-10-21",
                           "top_stories": [{"headline": "L", "body": "B."}],
                           "key_stat": {"number": "105%", "label": "Export growth"}}, "", "2026-10-21",
                          archive_entries=[])
    if 'data-sec="key-stat"' not in page:
        problems.append("the web page does not fold the stat like the other sections")
    return problems


def check_v2_upcoming_merge():
    """Upcoming holds the model's dated events, the fixed observances and the week's hearings, each once, in date order."""
    import render
    problems = []
    d = {"digest_date": "Wednesday, October 21, 2026", "top_stories": [{"headline": "L", "body": "B."}],
         "calendar_watch": [
             {"month": "Oct", "day": 23, "headline": "BOK rate decision", "detail": "Board meets.", "source": "Yonhap"},
             {"month": "Oct", "day": 22, "headline": "Senate Foreign Relations hearing on the alliance",
              "source": "Yonhap"},
             {"month": "Oct", "day": 24, "headline": "KBO playoff Game 3", "source": "Yonhap"},
             {"month": "Oct", "day": 12, "headline": "Past audit", "source": "Yonhap"}],
         "hill_calendar": [
             {"date": "2026-10-22", "chamber": "Senate", "committee": "Foreign Relations",
              "title": "Hearings to examine the alliance", "url": "https://www.senate.gov/x"},
             {"date": "2026-10-27", "chamber": "House", "committee": "House Foreign Affairs",
              "title": "Hearing: North Korea's Sanctions Evasion", "url": "https://foreignaffairs.house.gov/x"}],
         "capitol_hill": []}
    html = _v2_render(d)
    up = html[html.find('name="upcoming"'):]
    up = up[:up.find('class="v2-gap"', 50)]
    for t in ("BOK rate decision", "Senate Foreign Relations hearing on the alliance", "Sanctions Evasion"):
        if t not in up:
            problems.append(f"Upcoming lacks {t!r}")
    if "Hearings to examine the alliance" in up or up.count("the alliance") != 1:
        problems.append("a hearing the model also listed appears twice")
    for t in ("KBO", "Past audit"):
        if t in up:
            problems.append(f"Upcoming shows {t!r}")
    if not (up.find("hearing on the alliance") < up.find("BOK rate decision") < up.find("Sanctions Evasion")):
        problems.append("Upcoming is not in date order")
    if 'name="hill"' in html:
        problems.append("v2 drew a Capitol Hill section for hearings alone; they belong in Upcoming")
    hill_only = _v2_render({**d, "calendar_watch": []})
    if 'name="upcoming"' not in hill_only:
        problems.append("Upcoming is absent when only hearings are scheduled")
    import korea_calendar, run
    from datetime import date
    obs = korea_calendar.merge([], date(2026, 9, 28))
    if not any("Armed Forces Day" in o["headline"] for o in obs):
        problems.append("fixed observances do not reach the calendar")
    if run.SECTION_CAPS["calendar_watch"][1] < 6 or len(korea_calendar.merge(
            [{"month": "Oct", "day": 22 + i, "headline": f"Event {i}"} for i in range(7)], date(2026, 10, 21))) != 6:
        problems.append("the calendar does not keep six dated events")
    text = _prompt_text().split("- calendar_watch:", 1)[-1][:2500]
    if "AIM FOR 4-6 ITEMS in the next 14 days" not in text or "BOK rate decision" not in text:
        problems.append("the calendar prompt does not aim for 4-6 dated events")
    return problems


def check_preview_pdf_running_header():
    """The preview PDF has a running header from page 2 and a footer with "Page N of M"."""
    import make_pdf
    problems = []
    h = make_pdf.header_template("Korea Daily Brief", "CSIS Korea Chair Wednesday, October 21, 2026", "13mm")
    f = make_pdf.footer_template("For internal use only", "13mm")
    if "Korea Daily Brief" not in h or "border-bottom" not in h:
        problems.append("header lacks its title or hairline")
    if 'Page <span class="pageNumber"></span> of <span class="totalPages"></span>' not in f or "internal use" not in f:
        problems.append("footer lacks Page N of M or the internal-use line")
    import render
    if "margin: 15mm" not in render._V2_PRINT_HEAD:
        problems.append("the paper stylesheet does not set the margins the header needs")
    return problems


def check_v2_first_sentence():
    """Shortening cuts at a real sentence end only: not after U.S. or Gen., never inside a quotation."""
    import render
    f = render._v2_first_sentence
    problems = []
    tail = " The second sentence carries on for long enough to be worth a link."
    cases = [
        ("U.S. officials met Gen. Kim Myung-soo in Seoul on Monday." + tail,
         "U.S. officials met Gen. Kim Myung-soo in Seoul on Monday."),
        ("The ministry said it was 'gravely concerned.' Officials added nothing on the record today." + tail,
         "The ministry said it was 'gravely concerned.'"),
        ('He said "We will respond. Firmly and soon." before the meeting ended in Seoul.' + tail,
         'He said "We will respond. Firmly and soon." before the meeting ended in Seoul.'),
        ("Talks resumed at 9 a.m. Seoul time with both delegations present in full." + tail,
         "Talks resumed at 9 a.m. Seoul time with both delegations present in full."),
        ("KOSPI fell 3.7% on Monday as chip stocks slid across the board." + tail,
         "KOSPI fell 3.7% on Monday as chip stocks slid across the board."),
        ("One sentence only, with nothing after it to cut.", "One sentence only, with nothing after it to cut."),
        ("A first sentence that is long enough. Short tail here.", "A first sentence that is long enough. Short tail here."),
    ]
    for text, want in cases:
        got = f(text)
        if got != want:
            problems.append(f"{text[:40]!r} -> {got!r}")
        if not text.startswith(got):
            problems.append(f"shortening reworded {text[:40]!r}")
    return problems


def check_v2_lead():
    """The email keeps two sentences or about fifty words, whichever comes first, cut at a real sentence end."""
    import render
    f = render._v2_lead
    problems = []
    s1 = "U.S. officials met Gen. Kim Myung-soo in Seoul on Monday to discuss the alliance."   # 15 words
    s2 = " The ministry said it was 'gravely concerned. Very much so.' and asked for calm."       # 14
    s3 = " A third sentence carries on for long enough to be worth a link to the page."          # 16
    long2 = (" The second sentence is very long indeed, running on and on with clause after clause"
             " about the budget, the Assembly, the ministry, the markets and the alliance, so that"
             " with the first it passes fifty words by some way.")
    cases = [
        (s1 + s2 + s3, s1 + s2, "two sentences, the quote kept whole"),
        (s1 + long2 + s3, s1, "the second sentence would pass fifty words"),
        (s1 + s2, s1 + s2, "two sentences and nothing more: whole"),
        ("Talks resumed at 9 a.m. Seoul time with both sides present. Officials said very little. "
         "Nothing more was said on the record by either delegation at the talks today.",
         "Talks resumed at 9 a.m. Seoul time with both sides present. Officials said very little.",
         "no cut after a.m."),
        (s1 + s2 + " Short tail.", s1 + s2 + " Short tail.", "a tail under eight words stays"),
    ]
    for text, want, why in cases:
        got = f(text)
        if got != want.strip():
            problems.append(f"{why}: {text[:40]!r} -> {got!r}")
        if not text.startswith(got):
            problems.append(f"shortening reworded {text[:40]!r}")
    return problems


def check_v2_contents_and_sentiment():
    """The contents line has no numbers and one face; Public Sentiment is approval beside three party boxes and the trend."""
    import re as _r
    problems = []
    d = {"digest_date": "Wednesday, October 21, 2026", "date_slug": "2026-10-21",
         "web_url": "https://example.org/brief/latest.html",
         "top_stories": [{"headline": "Lead", "body": "Body."}],
         "overnight_items": [{"headline": "O", "body_text": "B."}],
         "business_economy": [{"headline": "Chips", "body_text": "Exports rose sharply in October. "
                               "The rise was the largest in two years. A third sentence the email cuts off here."}],
         "northeast_asia": [{"headline": "N", "body_text": "B."}],
         "calendar_watch": [{"month": "Oct", "day": 22, "headline": "Audit continues"}],
         "public_sentiment": {"presidential_approval": {"value": "39%", "source": "Gallup Korea",
                                                        "last_updated": "October 13-15, 2026"},
                              "party_ruling": {"value": "36%", "party": "Democratic Party"},
                              "party_opposition": {"value": "27%", "party": "People Power Party"},
                              "party_independent": {"value": "29%"}}}
    html = _v2_render(d)
    toc = html[html.find('class="v2-toc'):]
    toc = toc[:toc.find("</div>")]
    if not toc:
        problems.append("no contents line")
    if _r.search(r">\s*0\d\s*<", toc) or "Georgia" in toc:
        problems.append("the contents line still carries numbers or a second face")
    card = html[html.find('name="sentiment"'):]
    card = card[:card.find('class="v2-gap"', 50)]
    for t in ("Lee approval", "39%", "Gallup Korea<br>October 13-15, 2026", "Democratic", "People Power",
              "36%", "27%", "29%"):
        if t not in card:
            problems.append(f"Public Sentiment lacks {t!r}")
    if card.count('class="v2-psb"') != 3:
        problems.append("the party figures are not three boxes")
    return problems


def check_wire_labels():
    """The Wire's group headings keep their acronyms: DPRK, ROK Economy, US-Korea, not Dprk or Us-Korea."""
    import copy, render
    problems = []
    for key, want in (("DPRK", "DPRK"), ("dprk", "DPRK"), ("ROK Economy", "ROK Economy"), ("rok politics", "ROK Politics"),
                      ("US-Korea", "US-Korea"), ("nk-russia-china", "NK-Russia-China"), ("Japan-Korea", "Japan-Korea"),
                      ("Semiconductors", "Semiconductors"), ("energy security", "Energy security"), ("", "Other")):
        if render._wire_label(key) != want:
            problems.append(f"_wire_label({key!r}) gave {render._wire_label(key)!r}, want {want!r}")
    d = {"digest_date": "Wednesday, October 21, 2026", "top_stories": [{"headline": "L", "body": "B."}],
         "also_today": [{"headline": "A", "body_text": "B.", "category": "DPRK"},
                        {"headline": "C", "body_text": "D.", "category": "US-Korea"}]}
    saved = render.DESIGN
    try:
        for design in ("classic", "v2"):
            render.DESIGN = design
            html = render.render(copy.deepcopy(d))
            if ">Dprk<" in html or ">Us-Korea<" in html or ">DPRK<" not in html:
                problems.append(f"{design}: Wire headings title-cased")
    finally:
        render.DESIGN = saved
    return problems


def check_v2_brand_assets():
    """The official lockup and Synthèse: published each run, an <img> with alt text in the email, embedded in the PDF."""
    import copy, re as _r, tempfile, pathlib, render, run, web_page
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        done = run.publish_assets(pathlib.Path(tmp))
        for name in run.BRAND_ASSETS:
            f = pathlib.Path(tmp) / "assets" / name
            if name not in done or not f.is_file() or f.stat().st_size == 0:
                problems.append(f"publish_assets did not copy {name}")
    logo = pathlib.Path("assets") / render._V2_LOGO
    if logo.is_file() and logo.stat().st_size > 30_000:
        problems.append(f"the lockup PNG is {logo.stat().st_size:,} bytes; resize it")
    base = "https://example.org/brief/"
    d = {"digest_date": "Wednesday, October 21, 2026", "date_slug": "2026-10-21", "web_url": base + "latest.html",
         "top_stories": [{"headline": "Lead", "body": "Body."}],
         "overnight_items": [{"headline": "O", "body_text": "B."}]}
    html = _v2_render(d)
    imgs = _r.findall(r"<img\b[^>]*>", html)
    mark = [t for t in imgs if render._V2_WORDMARK in t]
    lock = [t for t in imgs if render._V2_LOGO in t]
    if len(mark) != 1 or len(lock) != 1 or html.find(mark[0] if mark else "@") > html.find(lock[0] if lock else "@"):
        problems.append("the masthead lacks the CSIS wordmark or the footer the Korea Chair lockup")
    for tag, src, alt in ((mark[0] if mark else "", render._V2_WORDMARK, 'alt="CSIS"'),
                          (lock[0] if lock else "", render._V2_LOGO, 'alt="CSIS Korea Chair"')):
        # Images come from the repository's assets/, which exists the moment a
        # change merges; the Pages copy lags the send by a deploy.
        for need in (f'/main/assets/{src}"', 'src="https://raw.githubusercontent.com/', alt, 'width="',
                     'height="', "color:#FFFFFF"):
            if need not in tag:
                problems.append(f"<img> for {src} lacks {need!r}")
    if mark and "font-family:Georgia" not in mark[0]:
        problems.append("the wordmark's alt text is not set in Georgia")
    if "CENTER FOR STRATEGIC" in html or ">CSIS</span>" in html:
        problems.append("the masthead still fakes the wordmark in HTML text")
    if "KOREA DAILY BRIEF</h1>" not in html:
        problems.append("the brief's name is no longer live text under the logo")
    if f"src:url({base}assets/synthese-400.woff2)" not in html or "font-family:Synthese," not in html:
        problems.append("the email lacks the Synthèse @font-face enhancement")
    plain = _v2_render({k: v for k, v in d.items() if k != "web_url"})
    if "<img" in plain or "CSIS" not in plain:
        problems.append("without a web URL the lockup should fall back to HTML text")
    page = web_page.build(copy.deepcopy(d), html, "2026-10-21", archive_entries=[])
    if "@font-face" not in page or "Synthese" not in page or 'alt="CSIS Korea Chair"' not in page:
        problems.append("the web page lacks Synthèse or the lockup")
    saved = (render.DESIGN, render.FULL_TEXT, render.PRINT)
    try:
        render.DESIGN, render.FULL_TEXT, render.PRINT = "v2", True, True
        paper = render.render(copy.deepcopy(d))
    finally:
        render.DESIGN, render.FULL_TEXT, render.PRINT = saved
    if "googleapis" in paper:
        problems.append("the PDF still loads Google Fonts")
    if "src:url(data:font/woff2;base64," not in paper:
        problems.append("the PDF does not embed Synthèse as a data URI")
    if 'src="data:image/png;base64,' not in paper:
        problems.append("the PDF's lockup is not embedded")
    if base + "assets/" in paper:
        problems.append("the PDF depends on the network for an asset")
    return problems


def check_v2_round6_layout():
    """One width for band, cards and footer; charcoal Pyongyang Watch; blue date boxes; grey ROK cards; tinted approval."""
    import copy, render
    problems = []
    d = {"digest_date": "Wednesday, October 21, 2026", "date_slug": "2026-10-21",
         "web_url": "https://example.org/brief/latest.html",
         "top_stories": [{"headline": "Lead", "body": "Body."}],
         "kcna_delta": {"days_since_last_appearance": 2, "bottom_line": "Quiet.",
                        "senior_officials": [{"name": "Kim Yo Jong", "role": "Deputy Director", "activity": "Spoke."}]},
         "rok_government": [{"ministry": "Ministry of Unification", "official": "Minister", "action": "Met",
                             "detail": "Met the WHO chief.", "source": "Yonhap", "url": "https://en.yna.co.kr/x"}],
         "calendar_watch": [{"month": "Oct", "day": 22, "headline": "Audit continues"}],
         "public_sentiment": {"presidential_approval": {"value": "39%", "source": "Gallup Korea",
                                                        "last_updated": "October 13-15, 2026"},
                              "party_ruling": {"value": "36%"}}}
    html = _v2_render(d)
    band = html.find('class="mast-band"')
    foot = html.find('class="v2-foot"')
    for name, pos in (("masthead band", band), ("footer", foot)):
        gap = html.rfind('<div class="v2-gap" style="padding:0 16px', 0, pos)
        if pos == -1 or gap == -1 or pos - gap > 80:
            problems.append(f"the {name} is not in the cards' gap, so its edges differ from the cards'")
    pw = html[html.find('name="kcna"'):]
    pw = pw[:pw.find('class="v2-gap"', 50)]
    if f"background:{render._V2_PW_BG}" not in pw or f"color:{render._V2_INK}" in pw:
        problems.append("Pyongyang Watch is not on its charcoal ground with light type")
    if render._V2_PW_BG not in render._V2_DARK_BG or render._check_dark_coverage(html):
        problems.append(f"dark coverage: {render._check_dark_coverage(html)}")
    if f'class="v2-date" style="background:{render.TAEGUK_BLUE};"' not in html:
        problems.append("Upcoming lacks classic's blue date box")
    if f"background:{render._V2_ROK_FILL}" not in html or 'class="v2-rcb"' not in html:
        problems.append("ROK cards lack classic's grey fill or the pinned source row")
    if f'class="v2-pst" style="padding:10px 12px 11px;background:{render._V2_TINT};' not in html:
        problems.append("the approval block is not tinted")
    saved = (render.DESIGN, render.FULL_TEXT, render.PRINT)
    try:
        render.DESIGN, render.FULL_TEXT, render.PRINT = "v2", True, True
        paper = render.render(copy.deepcopy(d))
    finally:
        render.DESIGN, render.FULL_TEXT, render.PRINT = saved
    if f"background:{render._V2_PW_PRINT_BG}" not in paper:
        problems.append("the PDF's Pyongyang Watch is not the light grey")
    return problems


def check_v2_shortened_email():
    """In v2 only top stories run in full; other items keep their lead and link to the web page."""
    import copy, render
    problems = []
    long_body = ("Seoul announced a new measure on Monday. Officials gave no start date for it. "
                 "The closing sentence is detail that the web page carries in full for anyone who wants it.")
    d = {"digest_date": "Monday, October 19, 2026", "date_slug": "2026-10-19", "issue_no": 12,
         "web_url": "https://example.org/brief/latest.html",
         "top_stories": [{"headline": "Lead story", "body": long_body, "category_tag": "DPRK"}],
         "business_economy": [{"headline": "Chip exports rise", "body_text": long_body, "source": "Yonhap"}],
         "calendar_watch": [{"month": "Oct", "day": 20, "headline": "Assembly votes on the budget"}],
         "morning_memo": ["One.", "Two.", "Three."]}
    before = copy.deepcopy(d)
    saved = render.DESIGN
    try:
        render.DESIGN = "v2"
        html = render.render(d)
        render.DESIGN = "classic"
        classic = render.render(copy.deepcopy(before))
    finally:
        render.DESIGN = saved
    if html.count("The closing sentence is detail") != 1:
        problems.append("v2: expected the long body in full exactly once (the top story)")
    if "Some sections are shortened" in html or 'href="https://example.org/brief/digest_2026-10-19.html"' not in html:
        problems.append("v2: the shortened-note is back, or no link to the issue page remains")
    if "Shortened for email" in html:
        problems.append("v2: a per-section 'Shortened for email' line is back")
    if 'name="business"' not in html:
        problems.append("v2: the business section lost its anchor, which the web page links to")
    if "That&#8217;s today&#8217;s brief." not in html or "Assembly votes on the budget" not in html:
        problems.append("v2: sign-off missing, or without tomorrow's calendar item")
    if "border-left:5px solid" in html or "v2-edge" in html:
        problems.append("v2: a section bar still carries a coloured family edge")
    if classic.count("The closing sentence is detail") != 2:
        problems.append("classic was shortened")
    if d != {**before, "_word_count": d.get("_word_count")}:
        problems.append("v2 shortening changed the caller's digest")
    saved_full = render.FULL_TEXT
    try:
        render.DESIGN, render.FULL_TEXT = "v2", True
        web = render.render(copy.deepcopy(before))
    finally:
        render.DESIGN, render.FULL_TEXT = saved, saved_full
    if (web.count("The closing sentence is detail") != 2 or "Shortened for email" in web
            or "Some sections are shortened" in web):
        problems.append("v2 with FULL_TEXT set still shortened the bodies")
    return problems


def check_v2_kicker_outlets():
    """v2 kickers name publishers, not feeds: no variant suffixes, glued dates or repeats."""
    import render
    problems = []
    for raw, want in (("Yonhap English", "Yonhap"), ("Yonhap North Korea KO", "Yonhap"),
                      ("NK News Oct 21", "NK News"), ("ROK MOFA English", "Foreign Ministry"),
                      ("NKPro", "NK Pro"), ("Bloomberg.com", "Bloomberg"), ("Korea Times Opinion", "Korea Times"),
                      ("Yonhap EN", "Yonhap"), ("Yonhap English (KCNA)", "Yonhap (KCNA)"),
                      ("via NK News/NewsCord", "via NK News"),
                      # Names that only look like a feed variant stay as they are.
                      ("Daily NK", "Daily NK"), ("Asia Economy", "Asia Economy"), ("Korea", "Korea"),
                      ("Korea JoongAng Daily", "Korea JoongAng Daily")):
        got = render._v2_outlet(raw)
        if got != want:
            problems.append(f"_v2_outlet({raw!r}) gave {got!r}, want {want!r}")
    line = render._v2_outlets('<a href="https://en.yna.co.kr/x">Yonhap English</a> / Yonhap North Korea KO / NK News Oct 21')
    if line != '<a href="https://en.yna.co.kr/x">Yonhap</a> / NK News':
        problems.append(f"outlet list not cleaned and deduplicated: {line!r}")
    k = render._v2_kicker("ROK MOFA English", "Japan-Korea")
    text = __import__("re").sub(r"<[^>]+>", "", k)
    if text != "Foreign Ministry, Japan-Korea, Primary":
        problems.append(f"MOFA kicker reads {text!r}")
    k = render._v2_kicker("Seoul Embassy English (@x)", "", "", outlet=False)
    if "English" not in k:
        problems.append("a person's name on an X post was cleaned as an outlet")
    html = _v2_render({"top_stories": [{"headline": "Lead", "body": "Body.", "category_tag": "DPRK",
                                        "src_line": "Yonhap English / Yonhap North Korea KO / NK News Oct 21"}],
                       "overnight_items": [{"headline": "Wire item", "source": "NKPro", "category": "DPRK"}]})
    for bad in ("Yonhap English", "North Korea KO", "Oct 21", "NKPro"):
        if bad in html:
            problems.append(f"rendered v2 still shows {bad!r}")
    import copy
    saved = render.DESIGN
    try:
        render.DESIGN = "classic"
        classic = render.render({"top_stories": [{"headline": "Lead", "body": "Body.",
                                                  "src_line": "Yonhap English / NK News Oct 21"}]})
    finally:
        render.DESIGN = saved
    if "Yonhap English / NK News Oct 21" not in classic:
        problems.append("classic's source line changed")
    return problems


def check_v2_print_layout():
    """The preview PDF's v2 render (PRINT) carries embedded Synthese and none of the inbox furniture; the email is unchanged."""
    import copy, render
    problems = []
    d = {"digest_date": "Wednesday, October 21, 2026", "date_slug": "2026-10-21", "issue_no": 210,
         "web_url": "https://example.org/b/latest.html", "audio_url": "https://example.org/b/a.mp3",
         "top_stories": [{"headline": "Lead", "body": "Body.", "category_tag": "DPRK"}],
         "overnight_items": [{"headline": "One", "source": "Yonhap"}, {"headline": "Two", "source": "NK News"}],
         "calendar_watch": [{"month": "Oct", "day": 22, "headline": "Audit"}],
         "business_economy": [{"headline": "Chips", "body_text": "A. B.", "source": "Yonhap"}],
         "morning_memo": ["One.", "Two.", "Three."]}
    saved = (render.DESIGN, render.FULL_TEXT, render.PRINT)
    try:
        render.DESIGN, render.FULL_TEXT, render.PRINT = "v2", True, True
        paper = render.render(copy.deepcopy(d))
        render.PRINT = False
        email = render.render(copy.deepcopy(d))
    finally:
        render.DESIGN, render.FULL_TEXT, render.PRINT = saved
    if "font-family:Synthese" not in paper or "Liberation Sans" not in paper or "googleapis" in paper:
        problems.append("paper render lacks embedded Synthese, its Liberation fallback, or still loads Google Fonts")
    if "break-inside:avoid" not in paper or "break-after:avoid" not in paper:
        problems.append("paper render lacks its page-break rules")
    for t in ("listen-bar", "In this issue", "Past issues", "Back to top", "For internal use only"):
        if t in paper:
            problems.append(f"paper render still shows {t!r}")
    if "fonts.googleapis.com" in email or "listen-bar" not in email:
        problems.append("PRINT leaked into the email render")
    return problems


def _v2_render(d: dict) -> str:
    import copy, render
    saved = render.DESIGN
    try:
        render.DESIGN = "v2"
        return render.render(copy.deepcopy(d))
    finally:
        render.DESIGN = saved


def check_v2_no_leaders_card():
    """No Leaders' words card: a leader's quote runs under Statements or Officials on X, unfiltered."""
    problems = []
    d = {"digest_date": "Wednesday, October 21, 2026",
         "top_stories": [{"headline": "Lead", "body": "Body."}],
         "social_statements": [
             {"who": "President Lee Jae-myung", "quote_text": "AI should bridge healthcare gaps.",
              "context": "At a cabinet meeting", "url": "https://en.yna.co.kr/view/AEN1"},
             {"who": "Chung Dong-young", "quote_text": "Unification minister quote."}],
         "official_x_posts": [{"who": "Donald J. Trump", "handle_context": "@realDonaldTrump",
                               "platform_date": "@realDonaldTrump, Oct 21", "quote_text": "Korea will pay.",
                               "url": "https://x.com/realDonaldTrump/status/1"}],
         "kcna_delta": {"key_quotes": [{"speaker": "Kim Jong Un", "quote": "Strength is peace."}]}}
    html = _v2_render(d)
    if 'name="leaders"' in html or "Leaders" in html:
        problems.append("the Leaders' words card (or its contents entry) is still drawn")
    analysis = html[html.find('name="analysis"'):]
    for t in ("AI should bridge healthcare gaps.", "Unification minister quote.", "Korea will pay."):
        if t not in analysis:
            problems.append(f"Analysis lacks {t!r}: Statements still filters leaders' quotes")
    import render
    for gone in ("_v2_leaders", "_v2_leader_quotes", "_v2_leader_row"):
        if hasattr(render, gone):
            problems.append(f"render.{gone} still defined")
    return problems


def check_v2_rok_cards():
    """ROK government in v2 is a grid of agency cards that wraps to one column without the stylesheet."""
    import re as _r, render
    problems = []
    items = [{"ministry": "Blue House / President's Office", "official": "President Lee Jae-myung",
              "action": "Lee meets envoy", "detail": "Detail one.", "url": "https://www.president.go.kr/x",
              "source_label": "Presidential Office"},
             {"ministry": "Ministry of Foreign Affairs", "official": "MOFA spokesperson",
              "action": "MOFA briefs", "detail": "Detail two.", "url": "https://en.yna.co.kr/view/AEN2",
              "source_label": "Yonhap"},
             {"ministry": "Ministry of National Defense", "official": "", "action": "MND acts", "detail": "Three."}]
    html = _v2_render({"rok_government": items, "top_stories": [{"headline": "Lead", "body": "Body."}]})
    if 'class="v2-rg"' not in html:
        return ["no card grid in the ROK section"]
    cards = _r.findall(r'<div class="v2-rc" style="([^"]*)"', html)
    if len(cards) != 3:
        problems.append(f"expected 3 cards, got {len(cards)}")
    for st in cards:
        if "display:inline-block" not in st or "max-width:280px" not in st or "width:100%" not in st:
            problems.append(f"card does not wrap by itself without the stylesheet: {st}")
            break
    for head in ("Presidential Office", "Ministry of Foreign Affairs", "Ministry of National Defense"):
        if f">{head}</td>" not in html:
            problems.append(f"no agency header {head} (Blue House / President's Office reads Presidential Office)")
    if 'text-transform:uppercase;line-height:1.35;color:#001F59;">Presidential Office' not in html:
        problems.append("agency header not set in capitals")
    if "Primary</b>" not in html:
        problems.append("a government URL is not marked Primary")
    if "<!--[if mso]>" not in html.split('class="v2-rg"', 1)[1][:400]:
        problems.append("no Outlook table for the grid")
    return problems


def check_v2_preheader():
    """v2 opens its body with a hidden preview line of 90 to 110 characters; classic has none."""
    import render
    problems = []
    d = {"morning_memo": ["Kim Yo Jong ordered loudspeaker broadcasts along the full inter-Korean border by "
                          "October month-end, hours after inspecting border fortifications.",
                          "Exports rose 105%, a record.", "Seoul withdrew staff from Kyiv."],
         "top_stories": [{"headline": "Lead", "body": "Body."}]}
    pre = render._v2_preheader(d)
    if not 90 <= len(pre) <= 110:
        problems.append(f"preheader is {len(pre)} characters: {pre!r}")
    if "\u00b7" in pre or "&middot;" in pre:
        problems.append("preheader uses a middle dot")
    html = _v2_render(d)
    body = html.split("<body", 1)[1]
    first = body[body.find(">") + 1:].lstrip()
    if not first.startswith('<div class="v2-pre" style="display:none;max-height:0;overflow:hidden;mso-hide:all;'):
        problems.append("hidden preheader is not first in the body")
    return problems


# ── ROK government feeds ────────────────────────────────────────────────────

def _candidates(value) -> list[str]:
    return [value] if isinstance(value, str) else list(value)


def _gov_site_search(url: str) -> bool:
    """A Google News search limited to a .go.kr or .mil.kr site."""
    return any(t.endswith((".go.kr", ".mil.kr")) or t in ("go.kr", "mil.kr")
               for t in __import__("links").site_targets(url))


def check_rok_feeds_do_not_rest_on_site_search() -> list[str]:
    """No ROK government feed may lead with, or consist of, a site:*.go.kr search.

    Google News indexes very few .go.kr pages. Across 12-18 October 2026 the
    twenty ROK government feeds, nearly all `site:xxx.go.kr` searches,
    delivered 15 items between them, and six delivered none. Each feed must
    try something that answers first: the body's own RSS, or a search for how
    the press reports it.
    """
    problems = []
    gov = collect.ROK_GOVERNMENT_FEEDS
    for name in sorted(gov):
        value = collect.TIER1_FEEDS.get(name)
        if value is None:
            problems.append(f"ROK_GOVERNMENT_FEEDS names {name!r} but TIER1_FEEDS has no such feed")
            continue
        urls = _candidates(value)
        if _gov_site_search(urls[0]):
            problems.append(f"{name!r} leads with a bare site:*.go.kr search")
        if all(links_site(u) for u in urls):
            problems.append(f"{name!r} has only site: searches; it needs a native feed or a press search")
        if name not in collect.KOREA_NATIVE_FEEDS:
            problems.append(f"{name!r} is not in KOREA_NATIVE_FEEDS")
        for u in urls:
            # A Korean-language query belongs in the Korean edition.
            if "news.google.com" in u and re.search(r"%E[A-D]", u) and "ceid=KR:ko" not in u \
                    and name in collect.KOREAN_LANGUAGE_FEEDS and not links_site(u):
                problems.append(f"{name!r} runs a Korean press search in the US edition")
    # Every feed that looks like a ROK government body is in the set.
    for name in collect.TIER1_FEEDS:
        if name.startswith("ROK ") and name not in gov:
            problems.append(f"{name!r} looks like a ROK government feed but is not in ROK_GOVERNMENT_FEEDS")
    # And nothing anywhere in tier 1 leads with a site:*.go.kr search.
    for name, value in collect.TIER1_FEEDS.items():
        if _gov_site_search(_candidates(value)[0]):
            problems.append(f"{name!r} leads with a site:*.go.kr search")
    return problems


def links_site(url: str) -> bool:
    import links
    return bool(links.site_targets(url))


def check_rok_primary_documents_rank_first() -> list[str]:
    """A ministry's own document is in the first band; a press account of it is not.

    The ROK feeds now fall back to press searches, so one feed carries both.
    Ranking by feed name alone would put a newspaper's report in the band the
    prompt calls primary documents.
    """
    doc = {"feed": "ROK MND", "source": "ROK MND", "title": "국방부 정례브리핑",
           "url": "https://www.mnd.go.kr/bbs/mnd/13000005/DPIM_1/artclView.do", "lang": "KO"}
    gn_doc = {"feed": "ROK MOFA", "source": "외교부", "title": "외교부 보도자료",
              "url": "https://news.google.com/rss/articles/CBMiAAA", "lang": "KO",
              "publisher": "외교부", "publisher_home": "https://www.mofa.go.kr"}
    press = {"feed": "ROK MND", "source": "연합뉴스", "title": "국방부 대변인 \"북 미사일\"",
             "url": "https://news.google.com/rss/articles/CBMiBBB", "lang": "KO",
             "publisher": "연합뉴스", "publisher_home": "https://www.yna.co.kr"}
    native_press = {"feed": "ROK Joint Chiefs", "source": "뉴시스", "title": "합참은",
                    "url": "https://www.newsis.com/view/NISX1", "lang": "KO"}
    daily = {"feed": "매일경제", "source": "매일경제", "title": "x",
             "url": "https://www.mk.co.kr/news/1", "lang": "KO"}
    problems = []
    for art, want in ((doc, 0), (gn_doc, 0), (press, 2), (native_press, 2), (daily, 4)):
        got = digest._prompt_band(art)
        if got != want:
            problems.append(f"{art['source']} via {art['feed']} is in band {got}, expected {want}")
    order = [a["title"] for a in digest.rank_for_prompt([daily, press, native_press, gn_doc, doc])]
    if order[:2] != [gn_doc["title"], doc["title"]] and order[:2] != [doc["title"], gn_doc["title"]]:
        problems.append(f"primary documents are not first: {order}")
    # Press searches must not fill the tier-1 cut on their own.
    flood = [{"feed": f, "source": "연합뉴스", "title": f"{f} {i}", "lang": "KO",
              "url": f"https://www.yna.co.kr/view/{abs(hash(f))}{i}",
              "publisher_home": "https://www.yna.co.kr"}
             for f in sorted(collect.ROK_GOVERNMENT_FEEDS) for i in range(collect.ROK_FEED_MAX_ITEMS)]
    wires = [{"feed": "Korea Herald", "source": "Korea Herald", "title": f"KH {i}", "lang": "EN",
              "url": f"https://www.koreaherald.com/{i}"} for i in range(5)]
    cut = digest.rank_for_prompt(flood + wires)[:140]
    if not any(a["feed"] == "Korea Herald" for a in cut):
        problems.append("ROK press searches crowd the general press out of the tier-1 cut")
    # The prompt: primary URL first, the press report as secondary_url.
    import inspect
    src = inspect.getsource(digest)
    m = re.search(r"- rok_government:(.*?)\n", src)
    if not m:
        problems.append("rok_government spec not found in the prompt")
    else:
        spec = m.group(1)
        if "secondary_url" not in spec or "own document" not in spec:
            problems.append("rok_government spec does not ask for the primary document with "
                            "the press report as secondary_url")
    if "newspaper reports of their briefings" not in digest.SYSTEM_PROMPT:
        problems.append("PRIMARY ROK SOURCES no longer tells documents from press reports")
    return problems


def check_stale_native_candidate_falls_through() -> list[str]:
    """A native feed whose items are all old must not block the search behind it.

    korea.kr ended its RSS service in July 2026; a board that still serves
    its last file would otherwise win, be emptied by the recency filter, and
    keep the press search from ever running.
    """
    import feedparser
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz

    def entry(days_old: int, title: str):
        # Dated from the same clock the collector reads (datetime.now), not
        # time.time(): run under timetravel.py the two disagree, and a "1 day
        # old" item became a year old and lost to the fallback.
        e = feedparser.FeedParserDict()
        e["title"] = title
        e["link"] = f"https://example.invalid/{title}"
        e["published_parsed"] = (_dt.now(_tz.utc) - _td(days=days_old)).utctimetuple()
        return e

    pages = {"https://native.invalid/rss": [entry(40, "old1"), entry(30, "old2")],
             "https://native.invalid/fresh": [entry(1, "fresh")],
             "https://news.google.com/rss/search?q=x": [entry(0, "press")]}
    saved = collect._parse_one
    collect._parse_one = lambda url, retries=3: list(pages.get(url, []))
    problems = []
    try:
        got = collect._parse_feed(["https://native.invalid/rss", "https://news.google.com/rss/search?q=x"])
        if [e["title"] for e in got] != ["press"]:
            problems.append(f"a stale native feed blocked the fallback: {[e['title'] for e in got]}")
        got = collect._parse_feed(["https://native.invalid/fresh", "https://news.google.com/rss/search?q=x"])
        if [e["title"] for e in got] != ["fresh"]:
            problems.append("a live native feed did not win")
        got = collect._parse_feed(["https://native.invalid/rss"])
        if len(got) != 2:
            problems.append("the last candidate's items were discarded for being old")
    finally:
        collect._parse_one = saved
    return problems


# ── Capitol Hill stream: what gets through ──────────────────────────────────

# Headlines as the outlets write them. Each is (title, summary, feed, kept?).
_HILL_HEADLINES = [
    # Should pass: what Congress does on Korea.
    ("Senators introduce bill to keep 28,500 US troops in South Korea", "", "US Congress Korea", True),
    ("House passes NDAA with USFK troop floor and Korea shipbuilding provisions", "", "Congress USFK troops", True),
    ("House panel advances North Korea sanctions bill targeting crypto laundering", "", "Congress Korea sanctions", True),
    ("Bipartisan lawmakers urge visas for Korean workers after Georgia plant raid", "", "Korean worker visa bill", True),
    ("Rep. Young Kim introduces North Korean Human Rights Reauthorization Act", "", "US Congress Korea", True),
    ("US lawmakers press Pentagon on OPCON transfer to South Korea", "", "Congress Korea letter", True),
    ("MASGA: shipbuilding provisions added to Senate defense bill", "Hanwha Philly Shipyard", "Congress Shipbuilding Korea", True),
    ("Korea Caucus co-chairs welcome South Korean foreign minister to Capitol Hill", "", "Korea Caucus", True),
    ("CRS: U.S.-South Korea Relations", "Congressional Research Service report", "CRS Reports", True),
    ("Senate Foreign Relations hearing examines North Korea policy", "", "Congress Korea hearing", True),
    ("S. 2296, Partner with Korea Act, referred to committee", "", "Congress.gov Bills", True),
    # Should not: the National Assembly, the Party Congress, trade shows,
    # entertainment, and Hill feeds' items that are not about Korea.
    ("Korean lawmakers clash at National Assembly audit", "lawmakers", "US Congress Korea", False),
    ("Ruling party lawmaker says U.S. intelligence 'not omniscient'", "DP lawmaker", "US Congress Korea", False),
    ("North Korea sets date for Ninth Party Congress", "Workers' Party congress", "US Congress Korea", False),
    ("Ettifos showcases V2X platform at South Korea ITS congress", "", "US Congress Korea", False),
    ("PPP lawmakers demand Lee explain tariff deal with Washington", "senators in Seoul", "Congress Korea letter", False),
    ("Senate confirms new Fed governor", "", "The Hill Defense", False),
    ("Pentagon budget fight continues", "", "The Hill Defense", False),
    ("BTS member meets senators on Capitol Hill", "K-pop", "US Congress Korea", False),
]


def check_hill_relevance_headlines() -> list[str]:
    """Real Korea-on-the-Hill headlines pass; the look-alikes do not."""
    class _E(dict):
        def get(self, key, default=None):
            return dict.get(self, key, default)

    problems = []
    for title, summary, feed, want in _HILL_HEADLINES:
        if feed not in collect.CAPITOL_HILL_FEEDS:
            problems.append(f"test names {feed!r}, which is not a Capitol Hill feed")
            continue
        got = collect._is_hill_relevant(_E(title=title, summary=summary), feed)
        if got != want:
            problems.append(f"{'drops' if want else 'admits'} {title!r} ({feed})")
    return problems


def check_hill_stream_delivers() -> list[str]:
    """A firehose native feed with no Korea item must give way to its search.

    On 19-21 October 2026 every Capitol Hill feed answered and the stream
    delivered nothing: The Hill, Roll Call, Politico and congress.gov publish
    daily, so their native feeds won, the Korea filter removed every item, and
    the `Korea site:` search behind each never ran. The searches are also
    date-limited first, because a relevance-ranked search returns last
    month's items and a 48-hour window keeps none of them.
    """
    import feedparser
    import links
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz

    def entry(title: str, link: str, hours: int = 3):
        e = feedparser.FeedParserDict()
        e["title"] = title
        e["link"] = link
        e["summary"] = ""
        e["published_parsed"] = (_dt.now(_tz.utc) - _td(hours=hours)).utctimetuple()
        return e

    problems = []
    for name, cands in collect.CAPITOL_HILL_FEEDS.items():
        cands = [cands] if isinstance(cands, str) else list(cands)
        searches = [c for c in cands if "news.google.com" in c]
        if not searches or "news.google.com" not in cands[-1]:
            problems.append(f"{name}: no search behind the native feed")
            continue
        if not any("when%3A" in c for c in searches):
            problems.append(f"{name}: no date-limited search")
        if "when%3A" in cands[-1]:
            problems.append(f"{name}: the last candidate is date-limited, so nothing backs it up")
    q = links.build_gnews_query('"South Korea" OR "North Korea" Congress OR senator when:3d')
    if not q.endswith(") when:3d"):
        problems.append(f"when: does not bind to the whole search: {q!r}")

    def fake(url, retries=3):
        if "news.google.com" in url:
            return [entry("Senators introduce bill to keep US troops in South Korea - The Hill",
                          "https://news.google.com/rss/articles/CBMi-hill-" + str(abs(hash(url)) % 10**6))]
        return [entry("Senate confirms new Fed governor", url + "#fed"),
                entry("House GOP unveils farm bill", url + "#farm")]

    saved = collect._parse_one
    collect._parse_one = fake
    try:
        got = collect._collect_capitol_hill()
    finally:
        collect._parse_one = saved
    feeds = {a["feed"] for a in got}
    for name in ("The Hill Defense", "Roll Call", "Congress.gov House Floor"):
        if name not in feeds:
            problems.append(f"{name}: a native feed with no Korea item still blocked its search")
    if any("Fed governor" in a["title"] or "farm bill" in a["title"] for a in got):
        problems.append("non-Korea Hill items reached the stream")
    # And a native feed that does carry a Korea item still wins.
    pages = {"https://native.invalid/hill": [entry("NDAA keeps USFK troop floor in South Korea",
                                                   "https://native.invalid/a")],
             "https://news.google.com/rss/search?q=x": [entry("search hit", "https://news.google.com/x")]}
    collect._parse_one = lambda url, retries=3: list(pages.get(url, []))
    try:
        won = collect._parse_feed(list(pages), accept=lambda e: collect._is_hill_relevant(e, "The Hill Defense"))
    finally:
        collect._parse_one = saved
    if [e["title"] for e in won] != ["NDAA keeps USFK troop floor in South Korea"]:
        problems.append("a native feed with a Korea item did not win")
    return problems


def check_rok_press_searches_are_windowed() -> list[str]:
    """Each ROK press search asks for the last two days first, then the plain search."""
    problems = []
    for name in collect.ROK_GOVERNMENT_FEEDS:
        cands = collect.TIER1_FEEDS.get(name)
        cands = [cands] if isinstance(cands, str) else list(cands or [])
        searches = [c for c in cands if "news.google.com" in c and "site%3A" not in c]
        if not searches:
            continue
        if not any("when%3A" in c for c in searches) or "when%3A" in cands[-1]:
            problems.append(f"{name}: press search is not windowed-then-plain")
    if "vietnam.vn" not in " ".join(collect.TIER1_FEEDS["ROK MOTIE"]):
        problems.append("ROK MOTIE no longer excludes vietnam.vn's machine-translated ministry")
    return problems
def check_yonhap_is_not_a_prestige_outlet() -> list[str]:
    """Band 1 is for the outlets a rule names, matched as whole words.

    "ap " was matched as a substring and is the end of "Yonhap ": all three
    Yonhap feeds ranked as prestige, and on 21 October 2026 they took 130 of
    the 140 tier-1 slots, so no Korean daily and neither the Korea Herald nor
    the Korea Times reached the model.
    """
    problems = []
    for feed, want in (("Yonhap English", 4), ("Yonhap Politics", 4), ("Korea Herald", 4),
                       ("AP Korea", 1), ("FT Korea", 1), ("WSJ Korea", 1), ("38 North", 1),
                       ("Microsoft Korea", 5)):
        got = digest._prompt_band({"feed": feed, "lang": "KO" if feed == "Yonhap Politics" else "EN"})
        if got != want:
            problems.append(f"{feed} ranks in band {got}, expected {want}")
    arts = []
    for src, n in (("Yonhap English", 90), ("Yonhap Politics", 110), ("Yonhap North Korea", 20),
                   ("Korea Herald", 20), ("Korea Times", 60), ("조선일보", 60), ("Reuters Korea", 3)):
        arts += [{"feed": src, "source": src, "title": f"{src} item {i}", "url": f"https://x/{src}/{i}",
                  "lang": "KO" if src in ("조선일보", "Yonhap Politics") else "EN"} for i in range(n)]
    cut = digest.rank_for_prompt(arts)[:140]
    have = {a["feed"] for a in cut}
    for need in ("Korea Herald", "Korea Times", "조선일보", "Reuters Korea"):
        if need not in have:
            problems.append(f"{need} does not reach the 140-article cut")
    yonhap = sum(1 for a in cut if a["feed"].startswith("Yonhap"))
    if yonhap > 70:
        problems.append(f"Yonhap feeds take {yonhap} of 140 slots")
    return problems


def check_widely_covered_stories_reach_the_model() -> list[str]:
    """A policy story three outlets ran reaches the cut, marked; golf does not get the boost."""
    filler = [{"feed": "Korea Times", "source": "Korea Times", "lang": "EN",
               "title": f"Local item number {i} about roads {i}", "url": f"https://kt/{i}"} for i in range(300)]
    story = [{"feed": f, "source": f, "lang": "EN", "url": f"https://{f[:3]}/opcon",
              "title": "US cites evolving threat environment amid debate over OPCON transition"}
             for f in ("Yonhap English", "Korea Herald", "Korea Times")]
    golf = [{"feed": f, "source": f, "lang": "EN", "url": f"https://{f[:3]}/golf",
             "title": "PGA Tour goes to Bermuda and South Korea hosts the LPGA"}
            for f in ("Yonhap English", "Korea Herald", "Korea Times")]
    arts = filler[:150] + story + golf + filler[150:]
    cut = digest.rank_for_prompt(arts)[:20]
    problems = []
    marked = [a for a in cut if a.get("carried_by")]
    if not any("OPCON" in a["title"] for a in marked):
        problems.append("a three-outlet policy story was not moved into the cut")
    if any("PGA" in a["title"] for a in marked):
        problems.append("a three-outlet golf story was boosted")
    if "carried_by" not in digest.SYSTEM_PROMPT + _prompt_text():
        problems.append("the prompt does not tell the model what carried_by means")
    import coverage_audit as ca
    miss = ca.missed({"tier1": golf + [
        {"feed": f, "source": f, "title": "Busan tries again to guide canal-trapped shark back to sea"}
        for f in ("Yonhap English", "Korea Herald", "Korea Times")]}, {})
    if miss:
        problems.append(f"coverage audit reports noise: {[m['headline'] for m in miss]}")
    if ca.outlet_name({"source": "The Korea Times"}) != ca.outlet_name({"source": "Korea Times"}):
        problems.append("'The Korea Times' and 'Korea Times' count as two outlets")
    if ca.outlet_name({"source": "The Korea Herald"}) == ca.outlet_name({"source": "The Korea Times"}):
        problems.append("the Korea Herald and the Korea Times count as one outlet")
    return problems


def _prompt_text() -> str:
    payload = {"tier1": [{"title": "t", "url": "https://x/1", "source": "Korea Times", "lang": "EN"}],
               "tier2": [], "tier3": [], "tier4": []}
    try:
        return digest.build_user_prompt(payload, "Wednesday, October 21, 2026")
    except Exception:                                           # noqa: BLE001
        import inspect
        return inspect.getsource(digest.build_user_prompt)


def check_analysis_section() -> list[str]:
    """Think-tank reports first, 3-5 pieces, never a news story, never a repeat."""
    import run
    problems = []
    lo, hi = run.SECTION_CAPS["opeds_today"]
    if hi + run.SECTION_CAPS["academic_today"][1] < run.ANALYSIS_MAX or run.ANALYSIS_MAX > 5:
        problems.append("Analysis caps cannot deliver 3-5 pieces")
    # Sourcing: native first, a search last, a general think tank filtered.
    for tier in (collect.TIER2_FEEDS, collect.TIER3_FEEDS):
        for name, (cands, _rating) in tier.items():
            cands = [cands] if isinstance(cands, str) else list(cands)
            if "news.google.com" not in cands[-1]:
                problems.append(f"{name}: no search fallback")
            first_search = next(i for i, c in enumerate(cands) if "news.google.com" in c)
            if any("news.google.com" not in c for c in cands[first_search:]):
                problems.append(f"{name}: a native feed after a search")
    for name in ("CSIS", "Brookings", "CFR", "Carnegie", "RAND", "Stimson", "CNAS", "Heritage", "AEI",
                 "Hudson Institute", "Wilson Center", "KEIA", "Atlantic Council", "Hoover",
                 "Quincy Institute", "Pacific Forum", "ASAN Institute", "EAI", "KINU", "Sejong Institute",
                 "KIDA", "KDI", "IFANS", "Lowy Interpreter", "IISS", "Chatham House", "SIPRI", "RUSI",
                 "Foreign Affairs", "Foreign Policy", "War on the Rocks", "Texas National Security Review",
                 "NYT Opinion", "WSJ Opinion", "WaPo Opinion", "FT Opinion", "Bloomberg Opinion",
                 "Korea Herald Opinion", "JoongAng Opinion", "Chosun English Opinion"):
        if name not in collect.TIER2_FEEDS:
            problems.append(f"no tier-2 feed for {name}")
    for name in ("Int'l Security", "Asian Survey", "Pacific Affairs", "Washington Quarterly", "Survival",
                 "J. East Asian Studies", "Korean J. Def. Analysis", "Asia Policy"):
        if name not in collect.TIER3_FEEDS:
            problems.append(f"no tier-3 feed for {name}")

    class _E(dict):
        def get(self, key, default=None):
            return dict.get(self, key, default)
    if collect._analysis_relevant("Brookings", _E(title="The Fed and inflation", summary="")):
        problems.append("a general think tank's non-Korea piece passes")
    if not collect._analysis_relevant("KINU", _E(title="2027 unification budget priorities", summary="")):
        problems.append("a Korea-only institute's piece is filtered out")
    if collect.ANALYSIS_KIND.get("NKPro") != "news" or collect.ANALYSIS_KIND.get("CSIS") != "report":
        problems.append("ANALYSIS_KIND mislabels NK Pro or CSIS")
    if not collect.TIER2_OPED_HOURS < collect.TIER2_HOURS <= collect.TIER3_HOURS:
        problems.append("analysis windows are out of order")
    # Ordering: a B-rated report outranks an A-rated op-ed.
    order = digest.rank_analysis([
        {"feed": "NYT Opinion", "kind": "oped", "prestige": "A", "title": "op"},
        {"feed": "NKPro", "kind": "news", "prestige": "A", "title": "news"},
        {"feed": "Heritage", "kind": "report", "prestige": "B", "title": "report"}])
    if [a["title"] for a in order] != ["report", "op", "news"]:
        problems.append(f"Analysis ranking is {[a['title'] for a in order]}")
    # Validation: a news story is dropped, the total is capped at five.
    payload = {"tier1": [{"url": "https://yna/1", "title": "news"}],
               "tier2": [{"url": f"https://tt/{i}", "kind": "report"} for i in range(6)]
                        + [{"url": "https://nkpro/1", "kind": "news"}], "tier3": []}
    d = {"opeds_today": [{"url": "https://yna/1", "headline": "a wire story"},
                         {"url": "https://nkpro/1", "headline": "NK Pro scoop"}]
                        + [{"url": f"https://tt/{i}", "headline": f"r{i}"} for i in range(4)],
         "academic_today": [{"url": "https://j/1"}, {"url": "https://j/2"}]}
    run._drop_news_from_analysis(d, payload)
    if any(i["url"] in ("https://yna/1", "https://nkpro/1") for i in d["opeds_today"]):
        problems.append("a news story stayed in the Analysis section")
    run.validate_digest(d, None)
    if len(d["opeds_today"]) + len(d["academic_today"]) > run.ANALYSIS_MAX:
        problems.append("the Analysis section is not capped at five")
    # A piece a brief already ran this week is not offered again.
    p2 = {"tier2": [{"url": "https://tt/old", "title": "Old report"}, {"url": "https://tt/new", "title": "New"}],
          "tier3": [], "capitol_hill_articles": [{"url": "https://crs/x", "title": "CRS: Korea"}]}
    rows = [{"date": "2026-10-19", "url": "https://tt/old", "title": "Old report", "used": True},
            {"date": "2026-10-20", "url": "https://tt/new", "title": "New", "used": False},
            {"date": "2026-10-20", "url": "https://crs/x", "title": "CRS: Korea", "used": True}]
    n = run.drop_recently_used_analysis(p2, rows, "2026-10-21")
    if n != 2 or [a["url"] for a in p2["tier2"]] != ["https://tt/new"]:
        problems.append(f"recently used analysis not dropped correctly ({n})")
    if "ANALYSIS" not in _prompt_text() or "best 3-5 pieces" not in _prompt_text():
        problems.append("the prompt does not define the Analysis section's 3-5 pieces")
    return problems


def check_leaders_words() -> list[str]:
    """Lee, Trump and Kim: one verbatim quote each at most, never a paraphrase."""
    import run
    problems = []
    text = _prompt_text()
    for need in ("LEADERS' WORDS", "VERBATIM", "Lee Jae-myung", "Donald Trump", "paraphrase"):
        if need not in text:
            problems.append(f"the prompt's leaders rule lacks {need!r}")
    if "AT MOST 1 direct quote from Kim Jong Un" not in digest._KCNA_FULL_INSTRUCTIONS:
        problems.append("Kim's key_quotes are not limited to one")
    d = {"social_statements": [{"who": "President Lee Jae-myung", "quote_text": "a"},
                               {"who": "Lee Jae-myung", "quote_text": "b"},
                               {"who": "Donald Trump", "quote_text": "c"},
                               {"who": "FM Cho Hyun", "quote_text": "d"}],
         "kcna_delta": {"key_quotes": [{"quote": "x"}, {"quote": "y"}]}}
    run._cap_leader_quotes(d)
    if [s["quote_text"] for s in d["social_statements"]] != ["a", "c", "d"]:
        problems.append(f"leader cap kept {[s['quote_text'] for s in d['social_statements']]}")
    if len(d["kcna_delta"]["key_quotes"]) != 1:
        problems.append("more than one Kim quote kept")
    return problems
def check_nk_russia_timeline_sheet() -> list[str]:
    """The NK-Russia timeline is read from its Google Sheet (TimelineJS layout).

    The GitHub page the brief used to read returned 404 and the brief ran
    without the timeline. The fixture covers the title slide, HTML in cells,
    and rows with no day or no month.
    """
    import databases as db
    from datetime import datetime as _dt, timezone as _tz
    from pathlib import Path as _P
    problems = []
    text = (_P(__file__).parent / "fixtures" / "nk_russia" / "timeline_sheet.csv").read_text(encoding="utf-8")
    ev = db.parse_timeline_csv(text)
    heads = [e["headline"] for e in ev]
    if any("Timeline of North Korea-Russia" in h for h in heads):
        problems.append("the title slide was read as an event")
    if len(ev) != 4:
        problems.append(f"expected 4 events, got {len(ev)}: {heads}")
    by = {e["headline"][:12]: e for e in ev}
    treaty = by.get("Putin and Ki")
    if not treaty or treaty["date"] != "2024-06-19" or "<" in treaty["headline"] + treaty["text"] \
            or "&amp;" in treaty["text"] or treaty["tag"] != "diplomatic":
        problems.append(f"HTML row parsed wrongly: {treaty}")
    month_only = next((e for e in ev if e["headline"].startswith("Russian tourists")), None)
    if not month_only or month_only["day"] is not None or month_only["date"] != "2025-11":
        problems.append(f"month-only row parsed wrongly: {month_only}")
    year_only = next((e for e in ev if e["headline"] == "Year-only entry"), None)
    if not year_only or year_only["month"] is not None or year_only["date"] != "2023":
        problems.append(f"year-only row parsed wrongly: {year_only}")
    # The rest of databases.py reads these events without choking, and an
    # event with no day never becomes an "on this day".
    otd = db.get_on_this_day([], ev, today=_dt(2027, 6, 19, tzinfo=_tz.utc))
    if [o["event"][:12] for o in otd] != ["Putin and Ki"]:
        problems.append(f"on-this-day from the sheet: {otd}")
    if db.get_on_this_day([], ev, today=_dt(2026, 11, 1, tzinfo=_tz.utc)):
        problems.append("a month-only event was matched to the 1st of the month")
    db.get_recent_timeline_entries(ev, days=100000)
    if "docs.google.com/spreadsheets/d/" + db.NKR_SHEET_ID not in db.NKR_SHEET_CSV_URL \
            or "format=csv" not in db.NKR_SHEET_CSV_URL:
        problems.append("NKR_SHEET_CSV_URL is not the sheet's CSV export")
    # The fetcher tries the sheet first, and a sign-in page is not CSV.
    calls = []

    class _R:
        def __init__(self, body, ctype):
            self.text, self.content, self.headers = body, body.encode(), {"Content-Type": ctype}
        def raise_for_status(self):
            return None
    saved = db.requests.get
    db.requests.get = lambda url, **k: (calls.append(url), _R(text, "text/csv"))[1]
    try:
        got = db.fetch_nk_russia_timeline()
        if calls[:1] != [db.NKR_SHEET_CSV_URL] or len(got) != 4:
            problems.append(f"the sheet is not the first candidate: {calls}")
        calls.clear()
        db.requests.get = lambda url, **k: (calls.append(url),
                                            _R("<html>Sign in</html>", "text/html"))[1]
        db.fetch_nk_russia_timeline()
        if len(calls) != 2:
            problems.append("a sign-in page from the sheet did not fall back to the old page")
    finally:
        db.requests.get = saved
    # The push cannot write to a Sheet: it is skipped, not attempted.
    import os
    saved_tok = os.environ.get("GITHUB_TOKEN")
    os.environ["GITHUB_TOKEN"] = "test-token-not-used"
    saved_push = db.push_nk_russia_entry
    pushed = []
    db.push_nk_russia_entry = lambda e: pushed.append(e) or True
    try:
        out = db.process_digest_entries({"timeline_candidates": ["https://x/1"],
                                         "top_stories": [{"url": "https://x/1", "headline": "h"}]})
    finally:
        db.push_nk_russia_entry = saved_push
        if saved_tok is None:
            os.environ.pop("GITHUB_TOKEN", None)
        else:
            os.environ["GITHUB_TOKEN"] = saved_tok
    if pushed or out.get("nk_russia_added"):
        problems.append("the NK-Russia push was attempted against the Sheet")
    return problems


# ── Congressional calendar parsers ──────────────────────────────────────────

# senate.gov/general/committee_schedules/hearings.xml, in its documented shape:
# one <meeting> per scheduled meeting, with committee, sub_cmte, date (DD-MON-
# YYYY HH:MM AM), room and matter children.
_SENATE_FIXTURE = b"""<?xml version="1.0" encoding="UTF-8"?>
<css_meetings_scheduled>
 <last_updated>20-OCT-2026 05:12 PM</last_updated>
 <meetings>
  <meeting>
   <cmte_code>SSAS00</cmte_code>
   <committee>Armed Services</committee>
   <sub_cmte></sub_cmte>
   <date>21-OCT-2026 09:30 AM</date>
   <room>SD-G50</room>
   <matter>Hearings to examine the posture of United States Indo-Pacific Command and United States Forces Korea.</matter>
   <identifier>339201</identifier>
  </meeting>
  <meeting>
   <cmte_code>SSFR09</cmte_code>
   <committee>Foreign Relations</committee>
   <sub_cmte>East Asia, the Pacific, and International Cybersecurity Policy</sub_cmte>
   <date>22-OCT-2026 02:30 PM</date>
   <room>SD-419</room>
   <matter>Hearings to examine Chinese coercion of United States partners.</matter>
  </meeting>
  <meeting>
   <committee>Agriculture, Nutrition, and Forestry</committee>
   <date>21-OCT-2026 10:00 AM</date>
   <matter>Hearings to examine the farm economy and trade.</matter>
  </meeting>
  <meeting>
   <committee>Finance</committee>
   <date>23-OCT-2026 10:00 AM</date>
   <matter>Hearings to examine trade with Asian allies, including autos and steel.</matter>
  </meeting>
  <meeting>
   <committee>Commerce, Science, and Transportation</committee>
   <date>23-OCT-2026 10:00 AM</date>
   <matter>*** POSTPONED *** Hearings to examine shipbuilding and the maritime industrial base.</matter>
  </meeting>
  <meeting>
   <committee>Armed Services</committee>
   <date>04-NOV-2026 09:30 AM</date>
   <matter>Hearings to examine the nomination of a Commander, United States Forces Korea.</matter>
  </meeting>
 </meetings>
</css_meetings_scheduled>"""

# docs.house.gov/Committee/RSS.ashx?Code=FA00: one item per meeting, the
# meeting date and status in the description, pubDate the posting time.
_HOUSE_FIXTURE = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
 <title>U.S. House of Representatives - Committee on Foreign Affairs Meeting Feed</title>
 <item>
  <title>Hearing: Shipbuilding Cooperation with the Republic of Korea</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=118901</link>
  <description>Meeting Date: Wednesday, October 21, 2026 10:00 AM (Scheduled) Location: 2172 RHOB. Posted October 14, 2026.</description>
  <pubDate>Wed, 14 Oct 2026 15:00:00 GMT</pubDate>
 </item>
 <item>
  <title>Countering North Korea's Cyber Theft</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=118902</link>
  <description>Subcommittee on East Asia and the Pacific. Date: 10/22/2026 2:00 PM</description>
  <pubDate>Thu, 15 Oct 2026 15:00:00 GMT</pubDate>
 </item>
 <item>
  <title>Markup of H.R. 9001, the Indo-Pacific Partners Act</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=118903</link>
  <description>Meeting Date: Thursday, October 22, 2026 (Postponed)</description>
 </item>
 <item>
  <title>Hearing on the Korea alliance</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=118904</link>
  <description>Announced October 15, 2026 for October 23, 2026.</description>
 </item>
</channel></rss>"""


def check_hill_calendar_parsers() -> list[str]:
    """The schedule parsers read the documented formats and never guess a date."""
    from datetime import date
    problems = []
    today, horizon = date(2026, 10, 20), date(2026, 10, 27)

    senate = collect._parse_hill_schedule(_SENATE_FIXTURE, "Senate committee schedule")
    kept = collect.filter_hill_events(senate, today, horizon)
    titles = [e["title"][:40] for e in kept]
    want = ["Hearings to examine the posture of Unite",
            "Hearings to examine Chinese coercion of ",
            "Hearings to examine trade with Asian all"]
    if titles != want:
        problems.append(f"Senate fixture kept {titles}, expected {want}")
    if kept and (kept[0]["date"], kept[0]["time"]) != ("2026-10-21", "09:30 AM"):
        problems.append(f"Senate date/time read as {kept[0]['date']} {kept[0]['time']}")
    if kept and len(kept) > 1 and "East Asia" not in kept[1]["committee"]:
        problems.append("the subcommittee is missing from the committee label")
    if any("POSTPONED" in e["title"] for e in senate):
        problems.append("a postponed meeting was listed")

    # One stray HTML entity must not cost the whole Senate schedule.
    broken = _SENATE_FIXTURE.replace(b"SD-G50", b"SD&nbsp;G50")
    if len(collect._parse_hill_schedule(broken, "Senate committee schedule")) != len(senate):
        problems.append("an unparseable entity dropped the Senate schedule")

    house = collect._parse_hill_schedule(_HOUSE_FIXTURE, "House Foreign Affairs schedule")
    got = [(e["date"], e["title"][:30]) for e in house]
    want_h = [("2026-10-21", "Hearing: Shipbuilding Cooperat"),
              ("2026-10-22", "Countering North Korea's Cyber")]
    if got != want_h:
        problems.append(f"House fixture read {got}, expected {want_h} "
                        f"(meeting-only feed, labelled dates, no postponed, no two-date guess)")
    if house and house[0]["time"] != "10:00 AM":
        problems.append(f"House time read as {house[0]['time']!r}")
    if house and house[0]["committee"] != "House Foreign Affairs":
        problems.append(f"House committee read as {house[0]['committee']!r}")

    # Date reading.
    cases = [("September 30, 2026", date(2026, 9, 30)), ("Sept. 30, 2026", date(2026, 9, 30)),
             ("30-SEP-2026 10:00 AM", date(2026, 9, 30)), ("2026-10-21T10:00:00-04:00", date(2026, 10, 21)),
             ("Tuesday, October 21, 2026 10:00 AM", date(2026, 10, 21)), ("next Tuesday", None)]
    for text, want_d in cases:
        if collect._parse_event_date(text) != want_d:
            problems.append(f"{text!r} read as {collect._parse_event_date(text)}, expected {want_d}")
    if collect._event_date_in_notice("Posted October 15, 2026. Hearing October 23, 2026.") is not None:
        problems.append("a notice with two dates and no label was given one of them")

    # Relevance.
    for text, want_r in (("Hearings to examine the farm bill and trade", False),
                         ("Hearings to examine NATO alliance burden-sharing", False),
                         ("Hearings to examine U.S. alliances in the Indo-Pacific", True),
                         ("Business meeting on KORUS implementation", True)):
        if collect.hill_event_relevant(text) != want_r:
            problems.append(f"relevance of {text!r} is {not want_r}")

    # The run log line.
    import run
    line = run.hill_calendar_log_line({"hill_calendar": [{}], "hill_calendar_stats": {
        "fetched": 9, "kept": 1, "answered": 9, "feeds": 10,
        "per_source": {"Senate committee schedule": "error", "HFAC schedule": 3}}})
    if "9 event(s) fetched" not in line or "1 kept" not in line or "Senate committee schedule" not in line:
        problems.append(f"run log line does not report fetched and kept: {line!r}")
    if not collect.HILL_CALENDAR_FEEDS.get("House Foreign Affairs schedule", "").endswith("Code=FA00"):
        problems.append("the House meeting feed has no committee code")
    return problems


def check_corpus_records_feed() -> list[str]:
    """The published corpus says which feed found each item, compactly."""
    import corpus
    gn = corpus.slim_article({"url": "https://x.example/a", "title": "t", "source": "연합뉴스",
                              "feed": "ROK MND"}, 1, False, None, False)
    native = corpus.slim_article({"url": "https://x.example/b", "title": "t", "source": "조선일보",
                                  "feed": "조선일보"}, 1, False, None, False)
    problems = []
    if gn.get("feed") != "ROK MND":
        problems.append("a Google News record does not carry its feed")
    if "feed" in native:
        problems.append("a record repeats the feed when it equals the source")
    return problems


def check_tracker_state_survives_a_cache_miss() -> list[str]:
    """A cache miss or an older cached copy must not reset a tracker.

    The trackers used to live only in the Actions cache, and each one treats a
    missing file as "start empty" and saves. restore_state.py picks the newer
    of cache and repository; the workflow commits the trackers so there is a
    repository copy to pick.
    """
    import json
    import tempfile
    from pathlib import Path
    import restore_state
    problems = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        repo_kim = {"appearances": [{"date": "2026-10-19"}], "last_updated": "2026-10-20T11:05:00"}
        (root / "kim_tracker.json").write_text(json.dumps(repo_kim))
        (root / "feed_health.json").write_text(json.dumps({"total_runs": 40, "feeds": {"A": {}}}))
        (root / "kcna_tracker.json").write_text(json.dumps({"days": [1], "last_updated": "2026-10-20"}))
        (root / "metrics.jsonl").write_text('{"date": "2026-10-19"}\n{"date": "2026-10-20"}\n')
        restore_state.stash(root)
        # The cache restore: Kim missing (a miss), feed health older, KCNA
        # corrupt, metrics a day short.
        (root / "kim_tracker.json").unlink()
        (root / "feed_health.json").write_text(json.dumps({"total_runs": 12, "feeds": {}}))
        (root / "kcna_tracker.json").write_text("{not json")
        (root / "metrics.jsonl").write_text('{"date": "2026-10-19"}\n')
        notes = restore_state.reconcile(root)
        if json.loads((root / "kim_tracker.json").read_text()) != repo_kim:
            problems.append("a tracker missing from the cache was not restored from the repository")
        if json.loads((root / "feed_health.json").read_text()).get("total_runs") != 40:
            problems.append("an older cached feed_health.json beat the newer committed one")
        if json.loads((root / "kcna_tracker.json").read_text()).get("days") != [1]:
            problems.append("a corrupt cached tracker was kept over a readable committed one")
        if (root / "metrics.jsonl").read_text().count("\n") != 2:
            problems.append("metrics.jsonl rows in the repository were lost to the cache copy")
        if not any("bp_tracker.json" in n and "starts empty" in n for n in notes):
            problems.append("a tracker in neither copy is not annotated as a cold start")
    gi = Path(__file__).parent / ".gitignore"
    ignored = {l.strip() for l in gi.read_text().splitlines()} if gi.exists() else set()
    for name in restore_state.TRACKERS:
        if name in ignored:
            problems.append(f"{name} is gitignored, so the commit step can never add it")
    wf = Path(__file__).parent / ".github/workflows/daily-digest.yml"
    if wf.exists():
        text = wf.read_text(encoding="utf-8")
        for name in restore_state.TRACKERS:
            if name not in text.split("Commit updated README", 1)[-1].split("Save tracker data", 1)[0]:
                problems.append(f"the workflow does not commit {name}")
        if "restore_state.py stash" not in text or "restore_state.py reconcile" not in text:
            problems.append("the workflow does not reconcile cached and committed trackers")
    return problems


def check_send_guard_counts_sends_not_runs() -> list[str]:
    """The fallback crons skip only when a send step succeeded today.

    Counting successful runs counted the guard's own skips (a run that skips
    concludes success), so after DST an hour-floor skip of the 7:30 fallback
    stopped the 9:00 one. A test send must not count either.
    """
    import re
    from pathlib import Path
    problems = []
    wf = Path(__file__).parent / ".github/workflows/daily-digest.yml"
    if not wf.exists():
        return problems
    text = wf.read_text(encoding="utf-8")
    # Step blocks by name; PyYAML is not a dependency of the pipeline.
    blocks = {m.group(1).strip(): m.group(2) for m in re.finditer(
        r"^      - name: ([^\n]+)\n(.*?)(?=^      - |\Z)", text, re.M | re.S)}
    guard = blocks.get("Check if already sent today", "")
    if '.name == "Generate and send digest"' not in guard:
        problems.append("the send guard no longer keys on the send step")
    if "--status success" in guard:
        problems.append("the send guard counts successful runs again, which includes skipped ones")
    send = blocks.get("Generate and send digest", "")
    if "inputs.send_to == ''" not in send or "--send-to" in send:
        problems.append("a test send can run under the step name the guard counts as a real send")
    for name in ("Deploy to GitHub Pages", "Commit updated README + Gallup baseline"):
        if "inputs.send_to == ''" not in blocks.get(name, ""):
            problems.append(f"{name} runs on a test send, publishing the test as the issue")
    if not re.search(r"^concurrency:", text, re.M):
        problems.append("runs are not serialised, so two guards can decide at once")
    return problems


def _web_sample() -> dict:
    """A small digest with one long top story, for the web edition checks."""
    long_body = " ".join(f"Sentence {i} carries word{i} for the record." for i in range(70))
    return {
        "re_line": "DPRK test · Seoul responds",
        "web_url": "https://example.org/kdb/latest.html", "date_slug": "2026-10-20",
        "issue_no": 12, "listen_url": "https://example.org/kdb/listen/2026-10-20.html?utm_source=email",
        "audio_url": "https://example.org/kdb/digest_2026-10-20.mp3",
        "morning_memo": ["North Korea tested a missile.", "Seoul convened the NSC.", "KOSPI fell."],
        "top_stories": [{"headline": "North Korea fires a missile", "body": long_body,
                         "source": "Yonhap", "url": "https://example.org/a"},
                        {"headline": "Seoul convenes NSC", "body": "Short body.", "source": "Korea Herald",
                         "url": "https://example.org/b"}],
        "overnight_items": [{"headline": f"Overnight {i}", "body": "One line.", "source": "Reuters",
                             "url": f"https://example.org/o{i}"} for i in range(3)],
        "business_economy": [{"headline": "KOSPI falls", "body": "Chips led.", "source": "Bloomberg",
                              "url": "https://example.org/c"}],
    }


def check_web_edition() -> list[str]:
    """The published page is the web edition: folding sections, a menu, every word, a fallback."""
    import re
    import render
    import web_page
    problems = []
    d = _web_sample()
    saved = (render.DESIGN, render.FULL_TEXT)
    archive = [{"date": "2026-10-19"}, {"date": "2026-10-20"}, {"date": "2026-10-21"}]
    page = web_page.build(d, "<html>EMAIL</html>", "2026-10-20", archive_entries=archive)
    if (render.DESIGN, render.FULL_TEXT) != saved:
        problems.append("web_page.build left render.DESIGN or render.FULL_TEXT changed")
    if page == "<html>EMAIL</html>":
        return problems + ["web_page.build fell back to the email on a valid digest"]
    n_details = page.count('<details open class="wsec"')
    if n_details < 3 or page.count("<summary") != n_details:
        problems.append(f"sections are not <details open> with a <summary> bar ({n_details} found)")
    menu = re.search(r'<nav class="wmenu[^"]*" id="wmenu".*?</nav>', page, re.S)
    if not menu:
        problems.append("no section menu")
    else:
        for anchor in ("top-stories", "overnight", "business"):
            if f'href="#{anchor}"' not in menu.group(0):
                problems.append(f"the menu does not link #{anchor}")
            if f'id="{anchor}"' not in page:
                problems.append(f"the menu links #{anchor}, which the page does not have")
    if "position:sticky" not in page:
        problems.append("the menu is not sticky")
    text = re.sub(r"<[^>]+>", " ", page)
    if not all(f"word{i}" in text for i in range(70)):
        problems.append("a long body is not shown in full")
    if 'href="digest_2026-10-19.html"' not in page or 'href="digest_2026-10-21.html"' not in page:
        problems.append("previous/next issue links missing")
    if 'href="listen/2026-10-20.html"' not in page or 'href="archive.html#search"' not in page:
        problems.append("Listen or archive search link missing")
    if 'href="#top"' not in page or '<meta name="robots" content="noindex">' not in page:
        problems.append("Back to top or noindex missing")
    if "@media print" not in page or "prefers-color-scheme: dark" not in page:
        problems.append("print or dark-mode stylesheet missing")
    if not re.search(r'<meta name="description" content="[^"]+">', page):
        problems.append("no meta description")
    if re.search(r"<(?:script|link)[^>]+(?:src|href)=\"https?://", page):
        problems.append("the web edition loads an external script or stylesheet")
    chrome = page.split("</head>", 1)[0] + "".join(re.findall(r'<nav class="wmenu.*?</nav>|<div class="wnav-in">.*?</div>', page, re.S))
    if re.search("[·—▲▼←-⇿]|&middot;|&rarr;|&larr;", chrome.split("<style", 1)[0] + chrome.split("</style>")[-1]):
        problems.append("middle dot, em dash, arrow or triangle in the web chrome")
    sizes = [int(s) for s in re.findall(r"font-size:(\d+)px", web_page._CSS)]
    if max(sizes) > 16:
        problems.append(f"the web stylesheet sets a {max(sizes)}px font")
    # Without the manifest, prev/next are left to the page and start hidden.
    bare = web_page.build(d, "<html>EMAIL</html>", "2026-10-20", archive_entries=None)
    if re.search(r'<a data-wprev="" href="digest_', bare):
        problems.append("a previous-issue link was baked in without an archive")
    # Anything failing inside returns the email HTML.
    import contextlib
    import io
    real = web_page._render_v2
    try:
        web_page._render_v2 = lambda _d: (_ for _ in ()).throw(RuntimeError("boom"))
        with contextlib.redirect_stdout(io.StringIO()):
            fell_back = web_page.build(d, "<html>EMAIL</html>", "2026-10-20")
        if fell_back != "<html>EMAIL</html>":
            problems.append("web_page.build does not fall back to the email HTML when it fails")
    finally:
        web_page._render_v2 = real
    return problems


def check_run_falls_back_to_the_email_page() -> list[str]:
    """run.build_web_html never raises: if web_page raises, the page is the email, with a warning."""
    import contextlib
    import io
    from pathlib import Path
    import run
    import web_page
    problems = []
    real = web_page.build
    out = io.StringIO()
    try:
        def boom(*a, **k):
            raise RuntimeError("web edition broke")
        web_page.build = boom
        with contextlib.redirect_stdout(out):
            got = run.build_web_html({}, "<html>EMAIL</html>", "2026-10-20", None)
        if got != "<html>EMAIL</html>":
            problems.append("run.build_web_html did not fall back to the email HTML")
        if "::warning" not in out.getvalue():
            problems.append("the fallback printed no ::warning annotation")
    finally:
        web_page.build = real
    src = (Path(__file__).parent / "run.py").read_text(encoding="utf-8")
    if 'write_text(web_html' not in src or 'html_from_input(Path("latest.html"))' not in src:
        problems.append("run.py does not publish the web edition, or the PDF is not from the email")
    return problems


def check_archive_search() -> list[str]:
    """The archive page searches past headlines from the published corpus shards, and writes nothing."""
    from pathlib import Path
    import archive_page
    problems = []
    page = archive_page.build([{"date": "2026-10-20", "headline_re": "x", "url": "digest_2026-10-20.html"}],
                              title="Korea Daily Brief", chair="CSIS Korea Chair", accent="#167EFF",
                              latest_href="latest.html", prefix="digest_")
    for needle in ('id="q"', 'id="hits"', 'id="hit-list"', '"corpus/"', "manifest.json", "index_",
                   'data-date="2026-10-20"', "used"):
        if needle not in page:
            problems.append(f"archive search markup missing {needle!r}")
    off = archive_page.build([], title="t", chair="c", accent="#167EFF", corpus_dir=None)
    if "manifest.json" in off:
        problems.append("corpus_dir=None still loads the corpus")
    src = (Path(__file__).parent / "archive_page.py").read_text(encoding="utf-8")
    if "write_text" in src or "open(" in src:
        problems.append("archive_page writes a file; the search must only read published indexes")
    return problems


def check_status_line_kcna_trend_and_provocations():
    """The status line's KCNA trend and provocation count come from data, and drop out without it."""
    import run, render
    problems = []
    today = {"date_slug": "2026-10-28", "kcna_delta": {"watch_flag": True}}
    prev = {"kcna_delta": {"watch_flag": False}}
    hist = [{"date": "2026-10-28", "watch_flag": True}] + [
        {"date": f"2026-10-{d}", "watch_flag": d in (25, 26)} for d in range(27, 21, -1)]
    t = run.kcna_trend(today, prev, hist)
    if not t or t.get("prev_watch_flag") is not False or t.get("watch_days_week") != 3 or t.get("week_days") != 7:
        problems.append(f"kcna_trend wrong: {t}")
    if run.kcna_trend({"kcna_delta": {"data_unavailable": True}}, prev, hist) is not None:
        problems.append("kcna_trend invented a trend without KCNA data")
    recs = [{"date": "2026-10-27"}, {"date": "2026-10-20"}, {"date": "2026-10-28"}]
    w = run.provocation_window(recs, "2026-10-28")
    if not w or w["count"] != 2 or w["latest"] != "2026-10-28":
        problems.append(f"provocation_window wrong: {w}")
    if run.provocation_window(recs, "2026-10-21") is not None:
        problems.append("provocation_window counted across the database's gap")
    facts = render._v2_status_facts({**today, "_kcna_trend": t, "_provocations": w})
    joined = " ".join(facts)
    if "from none yesterday" not in joined or "3 of the last 7 days" not in joined:
        problems.append(f"status line lacks the KCNA trend: {facts}")
    if "2 provocations logged in the last 7 days" not in joined:
        problems.append(f"status line lacks the provocation count: {facts}")
    if "provocation" in " ".join(render._v2_status_facts({**today, "_provocations": {"count": 0, "days": 7}})):
        problems.append("status line claimed a quiet week from a zero count")
    return problems


def check_banned_prose_and_single_headline_link():
    """Banned words are named, not rewritten; a top story's headline outlet is not linked twice."""
    import run, render
    problems = []
    d = {"top_stories": [{"headline": "Seoul acts amid strain", "body": "It signals a shift.",
                          "url": "https://a.example/1", "src_line": "Reuters / AP",
                          "source_links": [{"label": "Reuters", "url": "https://a.example/1"},
                                           {"label": "AP", "url": "https://b.example/2"}]}],
         "bp_locations": [{"note": "redeployed amid tensions"}]}
    got = run.banned_prose(d)
    if got != ["amid (top_stories)", "signals (top_stories)"]:
        problems.append(f"banned_prose found {got}")
    line = render._top_story_sources(d["top_stories"][0])
    if line.count("https://a.example/1") or "Reuters" not in line or line.count("https://b.example/2") != 1:
        problems.append(f"headline outlet linked twice or other outlet lost: {line}")
    return problems


def check_preview_pdf_link():
    """The design preview's PDF link opens the preview's PDF; no preview, no preview PDF."""
    import os, run, render
    from pathlib import Path
    problems, sent = [], []
    d = {"digest_date": "Wednesday, October 21, 2026", "date_slug": "2026-10-21",
         "web_url": "https://example.org/b/latest.html", "re_line": "A line for the subject",
         "top_stories": [{"headline": "Lead", "body": "Body.", "category_tag": "DPRK"}],
         "morning_memo": ["One.", "Two.", "Three."]}
    saved = os.environ.get("DESIGN_PREVIEW_TO")
    try:
        os.environ.pop("DESIGN_PREVIEW_TO", None)
        if run.write_preview_pdf(d, Path("."), "2026-10-21") != "":
            problems.append("a preview PDF was made with no preview configured")
        os.environ["DESIGN_PREVIEW_TO"] = "p@example.org"
        run.send_design_preview(d, lambda html, **k: sent.append(html), "Lead",
                                pdf_url="https://example.org/b/digest_2026-10-21-preview.pdf")
        if not sent or "digest_2026-10-21-preview.pdf" not in sent[0]:
            problems.append("the preview does not link its own PDF")
        render.DESIGN = "classic"
        if "-preview.pdf" in render.render(dict(d)):
            problems.append("the list's email links the preview PDF")
    finally:
        if saved is None:
            os.environ.pop("DESIGN_PREVIEW_TO", None)
        else:
            os.environ["DESIGN_PREVIEW_TO"] = saved
    return problems


def check_validation_does_not_hold_a_real_brief():
    """X posts are input, not fabrications; on the last attempt an unsourced item costs itself, not the brief."""
    import run
    problems = []
    payload = {"tier1": [{"url": "https://news.example/a", "title": "Seoul acts"}],
               "x_signals": [{"url": "https://x.com/Jaemyung_Lee/status/1", "text": "post"}]}
    d = {"social_statements": [{"who": "Lee Jae-myung", "quote_text": "q", "url": "https://x.com/Jaemyung_Lee/status/1"}],
         "overnight_items": [{"headline": "Real", "url": "https://news.example/a"},
                             {"headline": "Invented", "url": "https://made.up/zzz"}],
         "top_stories": [{"headline": "Lead", "url": "https://made.up/lead"}]}
    w = run.validate_digest(d, payload=payload)
    fab = [x for x in w if x.startswith("FABRICATED ARTICLE CRITICAL")]
    if any("x.com" in x for x in fab):
        problems.append("an X post in the input was flagged as fabricated")
    if not any("made.up/zzz" in x for x in fab):
        problems.append("an invented URL was not flagged")
    lines = run.drop_unsourced_items(d, payload)
    if [i["headline"] for i in d["overnight_items"]] != ["Real"] or d["top_stories"][0]["url"]:
        problems.append(f"drop_unsourced_items wrong: {lines}")
    if len(d["social_statements"]) != 1:
        problems.append("drop_unsourced_items dropped a sourced X quote")
    return problems


def check_inbox_preview_and_test_send_preview():
    """The list's email opens with a hidden preview line; a test send also gets the design preview."""
    import os, run, render
    problems, sent = [], []
    d = {"digest_date": "Wednesday, October 21, 2026", "re_line": "A line for the subject",
         "morning_memo": ["Kim Yo Jong ordered loudspeakers along the border.", "Exports surged.", "Seoul pulled staff."],
         "top_stories": [{"headline": "Lead", "body": "Body.", "category_tag": "DPRK"}]}
    saved = render.DESIGN
    try:
        render.DESIGN = "classic"
        h = render.render(dict(d))
        b = h.find(">", h.find("<body")) + 1
        head = h[b:b + 400]
        if "display:none" not in head or "Kim Yo Jong ordered loudspeakers" not in head:
            problems.append("the classic email does not open with a hidden preview line")
    finally:
        render.DESIGN = saved
    env = os.environ.pop("DESIGN_PREVIEW_TO", None)
    try:
        got = run.send_design_preview(d, lambda html, **k: sent.append(k), "Lead", to=["tester@example.org"])
        if got != ["tester@example.org"] or not sent or sent[0].get("recipients") != ["tester@example.org"]:
            problems.append(f"a test send did not get the design preview: {got}")
    finally:
        if env is not None:
            os.environ["DESIGN_PREVIEW_TO"] = env
    return problems


def check_audio_drops_empty_cued_sections():
    """A written script's Capitol Hill or Korea and the World segment goes when the brief has neither."""
    import podcast
    problems = []
    seg = podcast.SEGMENT
    text = (f"Opening.\n\n{seg}\n\nFirst, a lead.\n\n{seg}\n\n{podcast.CUE_HILL} An envoy said X.\n\n{seg}\n\n"
            f"{podcast.CUE_WORLD} Poland signed.\n\n{seg}\n\nFinally, the markets.")
    out = podcast._drop_empty_sections(text, {"capitol_hill": [], "hill_calendar": [], "korea_world": [{"headline": "x"}]})
    if podcast.CUE_HILL in out or podcast.CUE_WORLD not in out or "First, a lead." not in out:
        problems.append("empty Capitol Hill segment kept, or a real segment lost")
    out = podcast._drop_empty_sections(text, {"capitol_hill": [{"headline": "NDAA"}], "korea_world": []})
    if podcast.CUE_HILL not in out or podcast.CUE_WORLD in out:
        problems.append("a Hill segment with items was dropped, or an empty world segment kept")
    return problems


def check_content_farms_dropped():
    """Aggregators and machine-translated mirrors never reach the model."""
    import collect
    kept = collect._drop_content_farms([
        {"source": "BigGo Finance", "url": "https://finance.biggo.com/news/1"},
        {"source": "Vietnam.vn", "url": "https://www.vietnam.vn/en/x"},
        {"source": "Yonhap English", "url": "https://en.yna.co.kr/view/AEN1"},
        {"source": "Reuters", "url": "https://www.reuters.com/world/asia-pacific/x"}])
    names = [a["source"] for a in kept]
    return [] if names == ["Yonhap English", "Reuters"] else [f"content-farm filter kept {names}"]


def check_oct22_fixes():
    """Korean Hill headlines kept; labels in English; no anniversaries; Analysis fill bounded."""
    import collect, english, korea_calendar, digest
    from datetime import date
    problems = []
    src = "Korean press on Congress"
    if src not in collect.CAPITOL_HILL_FEEDS or src not in collect.HILL_SEARCH_FEEDS:
        problems.append("Korean press search on Congress missing from the Hill feeds")
    for t, want in (("미 하원, 대북 제재 강화 법안 통과", True), ("미국 의회, 한국 조선업 협력 법안 발의", True),
                    ("국회 본회의 한미 관세 협정 비준", False), ("미 하원의원, 일본 방문", False)):
        if collect._is_hill_relevant({"title": t, "summary": ""}, src) != want:
            problems.append(f"Hill filter wrong on {t!r}")
    for raw, want in (("新华网", "Xinhua"), ("Reuters (Korai Flix SPAC artic…", "Reuters"),
                      ("Asahi (朝日新聞)", "Asahi"), ("ТАСС", "TASS"), ("Yonhap (op-ed)", "Yonhap (op-ed)")):
        if english.outlet(raw) != want:
            problems.append(f"label {raw!r} -> {english.outlet(raw)!r}, want {want!r}")
    d = {"social_statements": [{"source": "Facebook", "url": "https://www.yna.co.kr/view/AKR1",
                                "quote_text": "We will respond."}]}
    english.apply(d)
    if d["social_statements"][0]["source"] != "Yonhap":
        problems.append(f"platform label not replaced: {d['social_statements'][0]['source']!r}")
    q = {"social_statements": [{"quote_text": "대한민국 국가 전체를 위해선 해야 한다 / For the sake of the whole country, we must."}]}
    english.apply(q)
    if not q["social_statements"]:
        problems.append("a Korean quote with its translation after a slash was dropped")
    items = korea_calendar.merge([{"month": "Oct", "day": 25, "headline": "80th anniversary of the UN"},
                                  {"month": "Oct", "day": 28, "headline": "BOK rate decision"}],
                                 date(2026, 10, 22))
    if [i["headline"] for i in items] != ["BOK rate decision"]:
        problems.append(f"calendar kept {[i['headline'] for i in items]}")
    if any(korea_calendar.anniversary(i) for i in korea_calendar.merge([], date(2026, 12, 10))):
        problems.append("a computed anniversary filled Upcoming")
    full = {"opeds_today": [{"headline": "a"}, {"headline": "b"}, {"headline": "c"}]}
    if digest.fill_analysis({}, full) != []:
        problems.append("fill_analysis acted on a full section")
    if "MINIMUM 3" not in digest.SYSTEM_PROMPT + digest.build_user_prompt({}, "Thursday") \
            or "ENGLISH ONLY: quote_text" not in digest.SYSTEM_PROMPT + digest.build_user_prompt({}, "Thursday"):
        problems.append("prompt lost the Analysis minimum or the quote translation rule")
    return problems


def check_weekly_v2():
    """The Week in Review in the daily's design, in English, with computed numbers."""
    import weekly
    from datetime import date
    problems = []
    ds = [{"_date": "2026-10-17", "market_indicators": {"kospi": {"value": "5,668.05"}, "usd_krw": {"value": "1,329.60"}}},
          {"_date": "2026-10-23", "market_indicators": {"kospi": {"value": "5,550.30"}, "usd_krw": {"value": "1,325.22"}},
           "public_sentiment": {"presidential_approval": {"value": "39%", "source": "Gallup Korea",
                                                          "last_updated": "October 13-15, 2026"}}}]
    mk = weekly.market_week(ds)
    if round(mk["kospi"]["change_pct"], 1) != -2.1 or "krw" not in mk:
        problems.append(f"weekly market figures wrong: {mk}")
    if weekly._summarize_digest(ds[1])["market_indicators"].get("usd_krw") is None:
        problems.append("weekly prompt reads the wrong won key")
    evs = weekly.next_week_events([{"date": "2026-10-27", "headline": "Court hearing"},
                                   {"date": "2026-10-23", "headline": "Today"},
                                   {"date": "2026-10-28", "headline": "One-year anniversary of X"}], date(2026, 10, 23))
    if [e["headline"] for e in evs] != ["Court hearing"]:
        problems.append(f"next week kept {[e['headline'] for e in evs]}")
    html = weekly.render_weekly({"week_label": "October 17-23, 2026", "re_line": "Lead.",
                                 "top_10": [{"headline": "H", "body": "B.", "category": "DPRK", "sources": ["Reuters"]}],
                                 "calendar_next_week": [], "bottom_line": "Bottom."}, ds)
    for want in ("KOREA WEEK IN REVIEW", "sec-bar", "v2-card", "Week in Review as a member", "Lee approval"):
        if want not in html:
            problems.append(f"weekly v2 page lacks {want!r}")
    pw = weekly.pyongyang_week([
        {"_date": "2026-10-19", "kcna_delta": {"kim_appearance_today": False, "days_since_last_appearance": 4,
                                               "bottom_line": "KCNA led with a loudspeaker threat; watch for more.",
                                               "senior_officials": [{"name": "Kim Yo Jong", "activity": "Statement"}]}},
        {"_date": "2026-10-20", "kcna_delta": {"kim_appearance_today": True, "kim_activity": "Kim Jong Un toured an expo",
                                               "senior_officials": [{"name": "Kim Yo Jong", "activity": "Inspection"}]}}])
    if (pw["kim_seen"] != [("Tue Oct 20", "toured an expo")] or pw["longest_gap"] != 4
            or pw["days"][0][1] != "KCNA led with a loudspeaker threat." or pw["officials"][0][1] != ["Oct 19", "Oct 20"]):
        problems.append(f"weekly Pyongyang Watch wrong: {pw}")
    if "%%" in html or "Daily Brief as a member" in html:
        problems.append("weekly page left a placeholder or the daily's footer line")
    return problems


def check_think_tank_events():
    """An event listing never runs as analysis, in print or in the audio."""
    import collect, digest, run
    from datetime import date
    problems = []
    t2 = [{"title": "Press Briefing: Previewing President Trump's Trip to Asia",
           "url": "https://www.csis.org/events/press-briefing-previewing-president-trumps-trip-asia", "kind": "report"},
          {"title": "Mapping Security Influence in the Pacific", "url": "https://www.csis.org/analysis/x", "kind": "report"}]
    saved = collect.requests.get
    class R:
        status_code = 200
        text = f'<div class="date">November 9, {date.today().year + 1}</div>'
    collect.requests.get = lambda *a, **k: R()
    try:
        rest, events = collect.split_events(t2)
    finally:
        collect.requests.get = saved
    if [a["title"] for a in rest] != ["Mapping Security Influence in the Pacific"] or len(events) != 1:
        problems.append("event listing not taken out of tier 2")
    elif not events[0].get("event_date", "").startswith("20"):
        problems.append("event date not read from the page")
    if collect.event_date("<p>Posted October 1, 2026</p><p>November 9, 2026</p>", date(2026, 10, 28)) != "2026-11-09":
        problems.append("event date picked a past date")
    prompt = digest.build_user_prompt({"think_tank_events": [dict(events[0], event_date="2026-11-09")] if events else []}, "Wednesday")
    if "THINK-TANK EVENTS" not in prompt:
        problems.append("dated events not offered to the model")
    cal = {"calendar_watch": [{"month": "Oct", "day": 30, "headline": "Hoguk ends"}]}
    run.add_think_tank_events(cal, {"think_tank_events": [
        {"title": t2[0]["title"], "url": t2[0]["url"], "source": "CSIS Korea Chair", "event_date": "2026-11-09"},
        {"title": "Old event", "url": "https://x.org/events/o", "event_date": "2026-10-01"}]}, date(2026, 10, 28))
    heads = [c["headline"] for c in cal["calendar_watch"]]
    if heads != ["Hoguk ends", t2[0]["title"]] or cal["calendar_watch"][1]["source"] != "CSIS":
        problems.append(f"Upcoming events wrong: {heads}")
    d = {"opeds_today": [{"headline": "Press Briefing", "url": t2[0]["url"]}]}
    run._drop_news_from_analysis(d, {"tier2": [], "tier1": []})
    if d["opeds_today"]:
        problems.append("an event page survived in Analysis")
    return problems


def check_bok_rate_and_calendar_dates():
    """The BOK rate comes from ECOS or today's reporting; Upcoming keeps only sourced, dated items."""
    import collect, run
    problems = []
    src = open("collect.py", encoding="utf-8").read()
    if "StatisticSearch/json/" in src:
        problems.append("the ECOS request has no API key in it")
    got = collect.bok_rate_from_news([{"title": "Bank of Korea holds rate at 3.00% after back-to-back hikes"},
                                      {"title": "한은, 기준금리 연 3.00%로 동결"}])
    if not got or got["value"] != "3.00%":
        problems.append(f"BOK rate not read from the reporting: {got}")
    if collect.bok_rate_from_news([{"title": "BOK cut to 2.75%"}]) is not None:
        problems.append("a single mention set the BOK rate")
    url = "https://en.yna.co.kr/view/AEN1"
    d = {"calendar_watch": [
        {"month": "Nov", "day": 1, "headline": "ROK-US defense ministerial", "url": url,
         "detail": "Agreed to hold a ministerial next month; no precise date given."},
        {"month": "Nov", "day": 3, "headline": "Court ruling", "detail": "Set for Nov 3.", "url": url},
        {"month": "Nov", "day": 4, "headline": "Uncited", "detail": "Set for Nov 4."},
        {"month": "Nov", "day": 9, "headline": "CSIS event", "_source": "think_tank_event"}]}
    run.verify_calendar(d, {"tier1": [{"url": url, "title": "t"}]})
    heads = [c["headline"] for c in d["calendar_watch"]]
    if heads != ["Court ruling", "CSIS event"]:
        problems.append(f"Upcoming check kept {heads}")
    return problems


def check_fact_check_enforces():
    """Unsourced figures and dates are removed; sourced ones, rounded or in Korean, stay."""
    import factcheck
    from datetime import date
    problems = []
    wsj = "https://www.wsj.com/economy/bok-holds"
    yna = "https://en.yna.co.kr/view/AEN2"
    payload = {"tier1": [
        {"url": wsj, "title": "Bank of Korea Holds Rate Steady After Back-to-Back Hikes", "summary": "", "pub_date": "2026-10-28"},
        {"url": "https://www.yna.co.kr/x", "title": "한은, 기준금리 연 3.00%로 동결", "summary": "", "pub_date": "2026-10-28"},
        {"url": yna, "title": "Births up 13% in August", "summary": "Births rose 13.2 percent to 21,803; the fertility rate was 0.87.",
         "pub_date": "2026-10-28"}],
        "market_indicators": {"bok_rate": {"value": "2.50%"}, "kospi": {"value": "6,012.44", "change_pct": 2.47}}}
    d = {"top_stories": [{"headline": "A", "url": yna, "body": "x"}, {"headline": "B", "url": yna, "body": "y"},
                         {"headline": "Bank of Korea holds rate at 2.50%", "url": wsj, "body": "It held."}],
         "overnight_items": [{"headline": "Births up 13%", "url": yna,
                              "body_text": "Births rose 13.2% to about 21,800. The rate was 0.87. It was the 26th straight rise."}],
         "business_economy": [{"headline": "Bank of Korea holds at 3.00%", "url": wsj, "body_text": "Held at 3.00%."}],
         "morning_memo": ["The BOK held at 2.50%.", "Births up 13%."]}
    log, _ = factcheck.apply(d, payload, date(2026, 10, 28))
    heads = [t["headline"] for t in d["top_stories"]]
    if "Bank of Korea holds rate at 2.50%" in heads:
        problems.append("a lead with an unsourced figure survived")
    body = d["overnight_items"][0]["body_text"]
    if "13.2%" not in body or "0.87" not in body or "26th" in body:
        problems.append(f"sentence cuts wrong: {body!r}")
    if not d["business_economy"]:
        problems.append("a figure sourced by a Korean report of the same decision was removed")
    if d["morning_memo"] != ["Births up 13%."]:
        problems.append(f"glance kept {d['morning_memo']}")
    # A distinctive figure stated by any article in today's input is sourced,
    # even when the item cites another outlet's report (11 November: 1조6000억).
    bb = "https://www.bloomberg.com/news/bond-dealers"
    pl = {"tier1": [{"url": bb, "title": "Korea Fines Bond Dealers Record $1.2 Billion", "summary": ""},
                    {"url": "https://www.khan.co.kr/x", "title": "국고채 담합 15곳에 과징금",
                     "summary": "은행·증권사 15곳에 1조6000억원대 과징금을 부과했다."}]}
    g = {"morning_memo": ["Korea fined 15 bond dealers a record 1.6 trillion won."],
         "key_stat": {"number": "1.6 trillion won"}}
    factcheck.apply(g, pl, date(2026, 11, 11))
    if not g["morning_memo"] or not g.get("key_stat"):
        problems.append("a figure stated in a Korean report of the same story was removed")
    # A date another article on the same subject gives is sourced (3 December:
    # the item cited "this month"; News1 said "on 10th").
    y = "https://en.yna.co.kr/view/hearings"
    cal = {"calendar_watch": [{"month": "Dec", "day": 10, "headline": "FM nominee Lim Woong-soon confirmation hearing", "url": y},
                              {"month": "Dec", "day": 19, "headline": "FM nominee Lim Woong-soon confirmation hearing", "url": y}]}
    factcheck.apply(cal, {"tier1": [
        {"url": y, "title": "Foreign, unification minister nominees to undergo confirmation hearings this month", "summary": ""},
        {"url": "https://www.news1.kr/x", "title": "National Assembly Panel Approves Hearings for Lim Woong-soon on 10th, Hong Ik-pyo on 14th",
         "summary": ""}]}, date(2026, 12, 3))
    if [c["day"] for c in cal["calendar_watch"]] != [10]:
        problems.append(f"calendar date check wrong: {[c['day'] for c in cal['calendar_watch']]}")
    if not factcheck.date_supported(10, 27, "said on Tuesday", date(2026, 10, 28), date(2026, 10, 28)):
        problems.append("a weekday in the source did not support its date")
    if factcheck.date_supported(11, 1, "a ministerial next month", date(2026, 10, 28), date(2026, 10, 28)):
        problems.append("'next month' supported November 1")
    # A checker that would gut the brief changes nothing.
    many = {"overnight_items": [{"headline": f"Item {n}", "url": yna, "body_text": f"It rose {40 + n}%."} for n in range(12)]}
    log, found = factcheck.apply(many, payload, date(2026, 10, 28))
    if len(many["overnight_items"]) != 12 or "nothing was removed" not in " ".join(log):
        problems.append("the safety limit did not hold")
    return problems


def check_health_report():
    """The owner's run report sorts what was removed, flagged and fell back."""
    import health_report
    lines = ["::notice title=Fact check::top_stories: removed 'Bank of Korea holds rate at 2.50%' (2.50% not in its source)",
             "    ⚠  BOK rate: ECOS unavailable, using last known (3.00%)",
             "::warning title=Analysis left out::the Analysis section ran 1 piece(s)",
             "::warning title=::Node.js 20 is deprecated",
             "  🚫  Skipping email due to critical validation failures."]
    groups = health_report.grouped(lines)
    if (len(groups["Removed by the checks"]) != 1 or len(groups["Fell back to stored data"]) != 1
            or len(groups["Flagged"]) != 1 or len(groups["Problems"]) != 1):
        return [f"report groups wrong: { {k: len(v) for k, v in groups.items()} }"]
    subject, page = health_report.build(lines, {"sent": True, "words": 2500})
    problems = []
    if "1 removed" not in subject or "Analysis left out: the Analysis section" not in page:
        problems.append(f"report subject or body wrong: {subject!r}")
    return problems


def check_fulltext_for_english():
    """The top English articles are read in full; the extractor keeps the article, not the menu."""
    import collect
    problems = []
    page = ("<html><body><nav><p>Politics North Korea Economy Sports Entertainment World Opinion Video</p></nav>"
            "<article><p>SEOUL, Oct. 28 (Yonhap) -- South Korea and the United States agreed to hold the 58th "
            "Security Consultative Meeting in early 2027, the defense ministry said Wednesday.</p>"
            "<p>Defense Minister Kang Shin-chul and U.S. Defense Secretary Pete Hegseth reached the agreement in "
            "Cebu, on the sidelines of the 13th ADMM-Plus meeting of defense ministers.</p>"
            "<p>The two sides also agreed that the transfer of wartime operational control should proceed on "
            "schedule, and set a separate ministerial meeting in Washington.</p>"
            "<p>Copyright Yonhap News Agency. All rights reserved.</p>" + "<p>.</p>" * 40 + "</article></body></html>")
    body = collect._extract_body(page)
    if "58th" not in body or "Politics North Korea" in body or "Copyright" in body:
        problems.append(f"extractor kept the wrong text: {body[:120]!r}")
    arts = [{"title": f"Story {n} about South Korea", "url": f"https://en.yna.co.kr/view/AEN{n}", "lang": "EN",
             "summary": "short", "source": "Yonhap"} for n in range(3)]
    arts.append({"title": "WSJ story", "url": "https://www.wsj.com/x", "lang": "EN", "summary": "short", "source": "WSJ"})
    saved = collect.requests.get
    calls = []

    class R:
        status_code = 200
        text = page
        apparent_encoding = "utf-8"
        encoding = "utf-8"

    def fake(url, *a, **k):
        calls.append(url)
        return R()
    collect.requests.get = fake
    try:
        t1, _, stats = collect.add_fulltext_en(arts, [])
    finally:
        collect.requests.get = saved
    if stats["fetched"] != 3 or any("wsj.com" in u for u in calls):
        problems.append(f"full-text pass wrong: {stats}, fetched {calls}")
    if not all(a.get("fulltext") and "58th" in a["summary"] for a in t1[:3]):
        problems.append("fetched text did not replace the headline-only summary")
    import digest
    prompt = digest.build_user_prompt({"tier1": [dict(t1[0], summary="x" * 1700)]}, "Wednesday")
    if "x" * 1700 not in prompt:
        problems.append("the prompt still cuts a full-text article to 800 characters")
    return problems


def check_weekly_audio():
    """The Week in Review has an episode: its script reads the weekly as written, and the email a Listen card."""
    import podcast, weekly
    problems = []
    w = {"week_label": "October 24-30, 2026", "bottom_line": "The week turned on the border.",
         "top_10": [{"headline": "Kim Yo Jong orders loudspeakers", "body": "She set a deadline."}],
         "dprk_statements": {"summary": "Posture escalated."}}
    script = podcast.build_weekly_script(w, {"days": [1] * 7, "kim_seen": [("Tue Oct 27", "x")]},
                                         [{"month": "Nov", "day": 3, "headline": "Court ruling"}])
    for want in ("Korea Week in Review from the CSIS Korea Chair, read by an AI voice",
                 "First: Kim Yo Jong orders loudspeakers. She set a deadline.", "November 3: Court ruling.",
                 "1 of 7 days", "daily brief returns"):
        if want not in script:
            problems.append(f"weekly script lacks {want!r}")
    if ".." in script or "—" in script:
        problems.append("weekly script has a doubled full stop or a dash")
    html = weekly.render_weekly(dict(w, audio_url="https://x/weekly_2026-10-30.mp3", audio_minutes=6), [])
    if "Listen, 6 min" not in html or "weekly_2026-10-30.mp3" not in html:
        problems.append("weekly email has no Listen card")
    if "Listen, " in weekly.render_weekly(w, []):
        problems.append("a Listen card with no episode")
    wf = open(".github/workflows/weekly-summary.yml", encoding="utf-8").read()
    if "ELEVENLABS_API_KEY" not in wf or "publish_dir: ./weekly_public" not in wf:
        problems.append("the weekly workflow neither voices nor publishes the episode")
    return problems


def check_front_pages_dropped():
    """A site's front page or a section listing is never collected as an article."""
    import collect, run
    problems = []
    arts = [{"title": "Beyond Parallel", "url": "https://beyondparallel.csis.org/", "source": "Beyond Parallel"},
            {"title": "재단법인 아산정책연구원", "url": "https://www.asaninst.org/", "source": "ASAN Institute"},
            {"title": "재단법인 아산정책연구원", "url": "https://news.google.com/rss/articles/CBMiAsan", "source": "ASAN Institute"},
            {"title": "North Korea", "url": "https://www.38north.org/topics/north-korea/", "source": "38 North"},
            {"title": "Barbara Demick > Speakers-Speakers", "url": "https://news.google.com/rss/articles/CBMiDemick",
             "source": "ASAN Institute"},
            {"title": "Did the United States and Russia Just Agree to Collaborate",
             "url": "https://beyondparallel.csis.org/did-the-united-states-and-russia/", "source": "Beyond Parallel"},
            {"title": "Bank of Korea holds rate", "url": "https://news.google.com/rss/articles/CBMi", "source": "WSJ"}]
    kept = [a["title"] for a in collect._drop_content_farms(arts)]
    if kept != ["Did the United States and Russia Just Agree to Collaborate", "Bank of Korea holds rate"]:
        problems.append(f"front-page filter kept {kept}")
    d = {"opeds_today": [{"headline": "Beyond Parallel", "url": "https://beyondparallel.csis.org/", "source": "Beyond Parallel"}]}
    run._drop_news_from_analysis(d, {"tier1": [], "tier2": []})
    if d["opeds_today"]:
        problems.append("a front page survived in Analysis")
    return problems


def check_korea_chair_podcasts():
    """The Impossible State and Capital Cable, from their transcripts: own section, verbatim quotes only."""
    import chair_podcasts as cp, digest, render, io, zipfile
    problems = []
    if cp.show_of("IS Ep. 214 - Kim's New Constitution.docx")[0] != "The Impossible State" \
            or cp.show_of("Capital Cable #146 transcript.docx")[0] != "Capital Cable":
        problems.append("show not read from the file name")
    if cp.episode_title("IS Ep. 214 - Kim's New Constitution (transcript).docx") != "Ep. 214 - Kim's New Constitution":
        problems.append(f"episode title: {cp.episode_title('IS Ep. 214 - Kim' + chr(39) + 's New Constitution (transcript).docx')!r}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document><w:body><w:p><w:r><w:t>Victor Cha:</w:t></w:r>'
                   '<w:r><w:t xml:space="preserve"> Welcome back.</w:t></w:r></w:p><w:p><w:r><w:t>Line two</w:t></w:r></w:p>'
                   '</w:body></w:document>')
    if cp.docx_text(buf.getvalue()) != "Victor Cha: Welcome back.\nLine two":
        problems.append("docx text not read")
    ep = {"show": "The Impossible State", "show_url": "https://www.csis.org/podcasts/impossible-state",
          "title": "Ep. 214 - Kim's New Constitution",
          "text": "Victor Cha: Welcome. " * 100 + "Andy Lim: The two-state line is now law. It added 3 articles."}
    kept, _ = cp.validate([{"episode_title": "Ep. 214 - Kim's New Constitution", "summary":
                            "They discuss it. It added 3 articles. It added 12 clauses.",
                            "key_quote": "The two-state line is now law.", "quote_speaker": "Andy Lim"},
                           {"episode_title": "Something invented", "summary": "x.", "key_quote": "Never said."}], [ep])
    if len(kept) != 1 or "12 clauses" in kept[0]["summary"] or kept[0].get("key_quote") != "The two-state line is now law.":
        problems.append(f"validation wrong: {kept}")
    bad, _ = cp.validate([{"episode_title": ep["title"], "summary": "A.", "key_quote": "Words nobody said."}], [ep])
    if bad and bad[0].get("key_quote"):
        problems.append("a quote not in the transcript survived")
    if cp.fetch() != []:
        problems.append("fetch did something with no folder configured")
    prompt = digest.build_user_prompt({"chair_podcasts": [ep]}, "Wednesday")
    if "KOREA CHAIR PODCASTS" not in prompt or "korea_chair_podcasts" not in digest.SYSTEM_PROMPT + prompt:
        problems.append("the prompt does not offer the transcripts")
    html = render.render({"korea_chair_podcasts": kept, "top_stories": []})
    if 'name="chair"' not in html or "Ep. 214" not in html:
        problems.append("no From the Korea Chair section")
    if 'name="chair"' in render.render({"korea_chair_podcasts": [], "top_stories": []}):
        problems.append("an empty Korea Chair section was rendered")
    return problems


def check_analysis_pool():
    """The Analysis pool holds analysis: Korean op-ed feeds keep only opinion, CSIS Korea Chair takes the Korea filter."""
    import collect
    problems = []
    keep = lambda src, title, link="https://www.koreaherald.com/article/1": collect._analysis_relevant(
        src, {"title": title, "summary": "", "link": link})
    for title, want in (("[Editorial] Don't legitimize NK nukes", True), ("[Wang Son-taek] From diplomatic dynamism", True),
                        ("Baemin's delivery robots go 7,000 km a month", False),
                        ("Jeon Do-yeon makes history as first Asian best actress", False)):
        if keep("Korea Herald Opinion", title) != want:
            problems.append(f"Korea Herald Opinion filter wrong on {title!r}")
    if not keep("Chosun English Opinion", "Audit reversal", "https://www.chosun.com/english/opinion-en/2026/12/03/x/"):
        problems.append("a Chosun opinion URL was dropped")
    if keep("CSIS Korea Chair", "Yemen's Trajectory and the Need for a New Strategy", "https://www.csis.org/analysis/yemen"):
        problems.append("CSIS Korea Chair still bypasses the Korea filter")
    if not keep("CSIS Korea Chair", "Kim Jong-un's State Visit: China and North Korea, Together Again?", "https://www.csis.org/analysis/kim"):
        problems.append("a CSIS Korea piece was dropped")
    for t in ("- CSIS | Center for Strategic and International Studies", "Expected inflation and saving | 국외연구자료 | KDI"):
        if keep("KDI" if "KDI" in t else "CSIS Korea Chair", t):
            problems.append(f"junk kept: {t!r}")
    return problems


def check_bok_rate_persists():
    """A rate read from ECOS or the news is kept for later runs; the fallback is the stored one."""
    import collect, os, tempfile
    problems = []
    saved = collect.BOK_RATE_FILE
    with tempfile.TemporaryDirectory() as d:
        collect.BOK_RATE_FILE = os.path.join(d, "bok_rate.json")
        try:
            if collect._stored_bok_rate()["value"] != collect.BOK_RATE_FALLBACK["value"]:
                problems.append("no stored rate did not fall back to the constant")
            collect._store_bok_rate({"value": "3.50%", "source": "today's reporting"})
            if collect._stored_bok_rate()["value"] != "3.50%":
                problems.append("a rate read from the news was not kept")
        finally:
            collect.BOK_RATE_FILE = saved
    if collect.bok_rate_from_news([{"title": "한은, 기준금리 3.25%로 인상"}, {"title": "반도체 호황·물가 부담에…한은, 기준금리 3.25%로 인상"}]) \
            != {"value": "3.25%", "last_change": "", "source": "today's reporting"}:
        problems.append("the 26 November hike was not read from the Korean headlines")
    if "bok_rate.json" not in open(".github/workflows/daily-digest.yml", encoding="utf-8").read():
        problems.append("the workflow does not commit bok_rate.json")
    return problems


CHECKS = [
    ("BOK rate persists between runs", check_bok_rate_persists),
    ("Analysis pool holds analysis", check_analysis_pool),
    ("Korea Chair podcasts from transcripts", check_korea_chair_podcasts),
    ("front pages and listings are not articles", check_front_pages_dropped),
    ("Week in Review audio edition", check_weekly_audio),
    ("English articles read in full", check_fulltext_for_english),
    ("fact check enforces sourced figures and dates", check_fact_check_enforces),
    ("owner's run report", check_health_report),
    ("BOK rate sourced; Upcoming dates verified", check_bok_rate_and_calendar_dates),
    ("think-tank events kept out of Analysis and audio", check_think_tank_events),
    ("Week in Review in the v2 design", check_weekly_v2),
    ("Oct 22 fixes: Korean Hill press, labels, anniversaries, Analysis", check_oct22_fixes),
    ("content farms dropped", check_content_farms_dropped),
    ("audio drops empty cued sections", check_audio_drops_empty_cued_sections),
    ("inbox preview line; test send gets the design preview", check_inbox_preview_and_test_send_preview),
    ("validation does not hold a real brief", check_validation_does_not_hold_a_real_brief),
    ("design preview links its own PDF", check_preview_pdf_link),
    ("banned words named; headline outlet linked once", check_banned_prose_and_single_headline_link),
    ("status line: KCNA trend and provocations", check_status_line_kcna_trend_and_provocations),
    ("web edition: folding sections, menu, full text, fallback", check_web_edition),
    ("run.py falls back to the email page", check_run_falls_back_to_the_email_page),
    ("archive page searches past headlines", check_archive_search),
    ("tracker state survives a cache miss", check_tracker_state_survives_a_cache_miss),
    ("send guard counts sends, not runs", check_send_guard_counts_sends_not_runs),
    ("design preview goes only to the preview list", check_design_preview_goes_only_to_preview_list),
    ("v2 status line drops missing facts", check_v2_status_line),
    ("v2 shortening cuts at real sentence ends", check_v2_first_sentence),
    ("v2 email keeps two sentences or about fifty words", check_v2_lead),
    ("The Wire's headings keep their acronyms", check_wire_labels),
    ("v2 one width, charcoal Pyongyang Watch, date boxes, grey ROK cards", check_v2_round6_layout),
    ("v2 brand: lockup image with alt text, Synthese, assets published", check_v2_brand_assets),
    ("v2 contents line plain; Public Sentiment approval, party boxes, trend", check_v2_contents_and_sentiment),
    ("v2 email runs top stories in full, the rest shortened", check_v2_shortened_email),
    ("v2 no Leaders' words card; its quotes stay under Statements", check_v2_no_leaders_card),
    ("v2 ROK government card grid", check_v2_rok_cards),
    ("v2 hidden inbox preview line", check_v2_preheader),
    ("v2 kickers name publishers, not feeds", check_v2_kicker_outlets),
    ("v2 paper layout for the preview PDF", check_v2_print_layout),
    ("v2 stat of the day: navy bar over the blue card", check_v2_stat_bar),
    ("v2 Upcoming: events, observances and hearings, once each", check_v2_upcoming_merge),
    ("preview PDF: running header and page footer", check_preview_pdf_running_header),
    ("audio is formatted for the ear", check_audio_formatting),
    ("no Korean script on the page", check_english_only),
    ("API cost is recorded and kept", check_api_cost_is_recorded),
    ("audio chapters, transcript, feed and player page", check_audio_extras),
    ("no raw markdown reaches the reader", check_no_raw_markdown_reaches_the_reader),
    ("subject line is the house format", check_subject_is_the_house_format),
    ("prestige rule is enforceable", check_prestige_rule_is_enforceable),
    ("masthead is mobile-safe", check_masthead_is_mobile_safe),
    ("emphasis cannot inject markup", check_emphasis_cannot_inject),
    ("nav links land where they say", check_nav_links_land_where_they_say),
    ("hex colours are well formed", check_colours_are_colours),
    ("primary ROK sources reach the model", check_primary_sources_reach_the_model),
    ("Korean ministry headlines survive", check_korean_headlines_survive),
    ("filter still rejects world news", check_filter_still_rejects_world_news),
    ("named institutions have feeds", check_named_institutions_exist),
    ("mandatory outlets reach the prompt", check_mandatory_outlets_reach_the_prompt),
    ("Google News dependence not regressing", check_google_news_dependence_not_regressing),
    ("native feeds are tried first", check_native_feeds_come_first),
    ("major feeds have native paths", check_major_feeds_have_native_paths),
    ("length has a ceiling", check_length_has_a_ceiling),
    ("audio narrates only the brief", check_audio_script_is_the_brief),
    ("coverage audit flags missed stories", check_coverage_audit),
    ("Capitol Hill and Korea and the World are wired", check_new_sections_are_wired),
    ("Hill and world streams reach the model", check_new_streams_reach_the_model),
    ("Hill and world feeds follow the sourcing rules", check_new_streams_sourcing),
    ("new sections render in place", check_new_sections_render),
    ("new sections are narrated", check_new_sections_audio),
    ("Korean 억 figures are scaled", check_korean_units_are_scaled),
    ("process notes never reach readers", check_process_notes_never_reach_readers),
    ("non-US deals are filtered on headline and parties", check_non_us_deals_are_filtered),
    ("calendar items render in every reader", check_calendar_items_render),
    ("the email fits under Gmail's clip", check_email_fits_gmail),
    ("ROK feeds do not rest on site:*.go.kr searches", check_rok_feeds_do_not_rest_on_site_search),
    ("ROK primary documents rank first", check_rok_primary_documents_rank_first),
    ("a stale native feed falls through to its fallback", check_stale_native_candidate_falls_through),
    ("Hill calendar parsers read the documented formats", check_hill_calendar_parsers),
    ("corpus records carry their feed", check_corpus_records_feed),
    ("Hill relevance passes Congress on Korea, not look-alikes", check_hill_relevance_headlines),
    ("Hill native feeds give way to their searches", check_hill_stream_delivers),
    ("ROK press searches are date-limited first", check_rok_press_searches_are_windowed),
    ("Yonhap is not ranked as a prestige outlet", check_yonhap_is_not_a_prestige_outlet),
    ("widely covered stories reach the model; noise does not", check_widely_covered_stories_reach_the_model),
    ("Analysis section: reports first, 3-5 pieces, no news", check_analysis_section),
    ("leaders' words: one verbatim quote each", check_leaders_words),
    ("NK-Russia timeline reads its Google Sheet", check_nk_russia_timeline_sheet),
]


# ── 21 October 2026 test-send fixes ─────────────────────────────────────────

_SENATE_OCT = b"""<?xml version="1.0" encoding="UTF-8"?>
<css_meetings_scheduled><meetings>
 <meeting><committee>Armed Services</committee><sub_cmte></sub_cmte>
  <date>22-OCT-2026 09:30 AM</date>
  <matter>Hearings to examine the posture of United States Indo-Pacific Command and United States Forces Korea.</matter></meeting>
 <meeting><committee>Foreign Relations</committee><sub_cmte></sub_cmte>
  <date>23-OCT-2026 10:00 AM</date>
  <matter>Hearings to examine AUKUS implementation and submarine industrial base.</matter></meeting>
 <meeting><committee>Armed Services</committee><sub_cmte>Seapower</sub_cmte>
  <date>26-OCT-2026 02:30 PM</date>
  <matter>Hearings to examine shipbuilding programs.</matter></meeting>
 <meeting><committee>Agriculture, Nutrition, and Forestry</committee>
  <date>22-OCT-2026 10:00 AM</date><matter>Hearings to examine the farm bill.</matter></meeting>
 <meeting><committee>Armed Services</committee>
  <date>24-SEP-2026 09:30 AM</date>
  <matter>Hearings to examine the nomination of a Commander, United States Forces Korea.</matter></meeting>
 <meeting><committee>Foreign Relations</committee>
  <date>12-NOV-2026 10:00 AM</date><matter>Hearings to examine North Korea policy.</matter></meeting>
</meetings></css_meetings_scheduled>"""

_HOUSE_OCT = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Committee on Foreign Affairs Meeting Feed</title>
 <item><title>Countering PRC Maritime Coercion</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=1</link>
  <description>Subcommittee on East Asia and the Pacific. Meeting Date: Thursday, October 22, 2026 2:00 PM (Scheduled)</description></item>
 <item><title>Deterrence in the Taiwan Strait</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=2</link>
  <description>Meeting Date: Friday, October 23, 2026 10:00 AM (Scheduled)</description></item>
 <item><title>Taiwan, Japan and our treaty allies in the Western Pacific</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=3</link>
  <description>Meeting Date: Monday, October 26, 2026 10:00 AM (Scheduled)</description></item>
 <item><title>Markup of the Western Hemisphere Partnership Act</title>
  <link>https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=4</link>
  <description>Meeting Date: Tuesday, September 15, 2026 10:00 AM (Scheduled)</description></item>
</channel></rss>"""


def check_hill_calendar_keeps_realistic_titles() -> list[str]:
    """The calendar keeps Indo-Pacific, USFK, AUKUS and shipbuilding hearings and
    says why it dropped the rest (127 fetched and 0 kept could not be read)."""
    from datetime import date
    import run
    problems = []
    today, horizon = date(2026, 10, 21), date(2026, 10, 28)
    events = (collect._parse_hill_schedule(_SENATE_OCT, "Senate committee schedule")
              + collect._parse_hill_schedule(_HOUSE_OCT, "House Foreign Affairs schedule"))
    reasons: dict = {}
    kept = collect.filter_hill_events(events, today, horizon, reasons=reasons)
    titles = [e["title"][:34] for e in kept]
    want = ["Hearings to examine the posture of",
            "Countering PRC Maritime Coercion",
            "Hearings to examine AUKUS implemen",
            "Taiwan, Japan and our treaty allie",      # 26 Oct, 10:00 AM
            "Hearings to examine shipbuilding p"]      # 26 Oct, 2:30 PM
    if titles != want:
        problems.append(f"kept {titles}, expected {want}")
    sub = next((e for e in kept if e["title"].startswith("Countering")), {})
    if "East Asia and the Pacific" not in sub.get("committee", ""):
        problems.append(f"the subcommittee named in the notice is not in the label: {sub.get('committee')!r}")
    if any("Taiwan Strait" in e["title"] for e in kept):
        problems.append("a Taiwan-only hearing was kept")
    want_r = {"past": 2, "beyond_window": 1, "not_relevant": 2}
    got_r = {k: reasons.get(k, 0) for k in want_r}
    if got_r != want_r:
        problems.append(f"drop reasons {got_r}, expected {want_r}")
    if reasons.get("date_range") != "2026-09-15..2026-11-12":
        problems.append(f"date range {reasons.get('date_range')!r}")
    for text, want_rel in (("U.S. Indo-Pacific Command posture", True),
                           ("Hearing on United States Forces Korea", True),
                           ("East Asia and the Pacific subcommittee hearing", True),
                           ("Asia-Pacific security architecture", True),
                           ("AUKUS Pillar II", True), ("Seventh Fleet readiness", True),
                           ("Army posture in Asia", True), ("Taiwan Relations Act at 47", False),
                           ("South and Central Asia budget", False)):
        if collect.hill_event_relevant(text) != want_rel:
            problems.append(f"relevance of {text!r} should be {want_rel}")
    # A recess reads as a recess in the run log.
    line = run.hill_calendar_log_line({"hill_calendar": [], "hill_calendar_stats": {
        "fetched": 127, "kept": 0, "answered": 6, "feeds": 6, "per_source": {},
        "window": "2026-10-21..2026-10-28",
        "dropped": {"past": 120, "not_relevant": 7, "date_range": "2026-01-13..2026-10-02"}}})
    if "120 already held" not in line or "7 not Korea/Indo-Pacific" not in line \
            or "2026-01-13..2026-10-02" not in line:
        problems.append(f"the log line does not say why events were dropped: {line!r}")
    if len(collect.HILL_CALENDAR_FEEDS) != 6:
        problems.append(f"{len(collect.HILL_CALENDAR_FEEDS)} schedules; the four dead committee-site "
                        f"schedules should be gone and the six official ones kept")
    return problems


def check_kcna_watch_parser() -> list[str]:
    """Both KCNA Watch link shapes parse; old and undated links do not."""
    from datetime import datetime as _dt, timezone as _tz
    now = _dt(2026, 10, 21, 12, tzinfo=_tz.utc)
    ts = int(_dt(2026, 10, 21, 3, tzinfo=_tz.utc).timestamp())
    old = int(_dt(2026, 10, 1, 3, tzinfo=_tz.utc).timestamp())
    html = (f'<article><span class="category">Rodong Sinmun</span>'
            f'<a class="title" href="/newstream/{ts}-551234/kim-jong-un-inspects/">'
            f'<h3>Respected Comrade Kim Jong Un Inspects Munitions Factory</h3></a></article>'
            f'<a href="https://kcnawatch.org/newstream/2026/10/20/fm-statement/">DPRK FM spokesperson '
            f'statement on US-ROK drills</a>'
            f'<a href="/newstream/{old}-1/old-item/">An item from three weeks ago here</a>'
            f'<a href="/newstream/{ts}-551234/kim-jong-un-inspects/">Read more</a>'
            f'<a href="/newstream/about/">About KCNA Watch and its sources</a>')
    got = collect._parse_kcna_watch_html(html, now)
    problems = []
    if [a["title"][:20] for a in got] != ["Respected Comrade Ki", "DPRK FM spokesperson"]:
        problems.append(f"parsed {[a['title'] for a in got]}")
    if got and (got[0]["url"] != f"https://kcnawatch.org/newstream/{ts}-551234/kim-jong-un-inspects/"
                or got[0]["category"] != "Rodong Sinmun"):
        problems.append(f"first item read as {got[0]}")
    return problems


def check_gallup_parser() -> list[str]:
    """Gallup figures are read from the press as Gallup reports them, and never mixed."""
    problems = []
    baseline = {"survey_dates": "October 13-15, 2026", "poll": "Gallup Korea (October 13-15, 2026)",
                "presidential_approval": {"value": "39%"}, "party_ruling": {"value": "36%"},
                "party_opposition": {"value": "27%"}, "party_independent": {"value": "29%"}}
    p = collect.parse_gallup_report
    # The forms Korean outlets use for the weekly report.
    cases = [
        ("[한국갤럽] 李대통령 직무 긍정률 41%…민주 38%·국힘 26%, 무당층 27%", (41, 38, 26, 27)),
        ("이재명 대통령 지지율 41%…민주당 38% 국민의힘 26% [한국갤럽]", (41, 38, 26, None)),
        ("한국갤럽 2026년 10월 20~22일 조사, 이 대통령 직무 긍정 평가 41%, 부정 평가 50%", (41, None, None, None)),
        ("Lee's approval rating rose to 41 percent, Gallup Korea said; the Democratic Party 38%, "
         "People Power Party 26%", (41, 38, 26, None)),
    ]
    for text, want in cases:
        r = p(text, "2026-10-24")
        got = tuple(None if r.get(k) is None else int(r[k]) for k in ("approval", "dp", "ppp", "ind"))
        if got != want:
            problems.append(f"{text[:40]!r} read as {got}, expected {want}")
    if p("리얼미터 李 지지율 52.1%… 민주 45.3% 국힘 30.2%", "2026-10-21"):
        problems.append("a Realmeter poll was read as Gallup")
    if p("한국갤럽 2026년 10월 20~22일 조사")["survey_label"] != "October 20-22, 2026":
        problems.append("survey dates not read")

    # Merge only within one poll: the independents figure from another
    # article naming the same survey dates.
    reports = [p("이 대통령 지지율 41%, 민주당 38% 국민의힘 26% - 한국갤럽 2026년 10월 20~22일 조사", "2026-10-24"),
               p("한국갤럽 2026년 10월 20~22일 조사에서 무당층 27%", "2026-10-24")]
    poll = collect.pick_gallup_poll(reports, baseline)
    if (poll.get("approval"), poll.get("ind"), poll.get("survey_label")) != (41, 27, "October 20-22, 2026"):
        problems.append(f"same-poll merge gave {poll}")
    # A newer poll without its independents figure is not completed from an older poll.
    if collect.pick_gallup_poll(reports[:1], baseline):
        problems.append("a new poll was completed with last week's independents figure")
    # The baseline's own poll, reported without independents, takes the baseline's.
    same = collect.pick_gallup_poll([p("한국갤럽 대통령 지지율 39%, 민주 36% 국힘 27%", "2026-10-17")], baseline)
    if (same.get("ind"), same.get("survey_label")) != (29.0, "October 13-15, 2026"):
        problems.append(f"the baseline week's report read as {same}")
    # An older poll than the baseline is not used.
    if collect.pick_gallup_poll([p("갤럽 대통령 지지율 37%, 민주 33% 국힘 25% 무당층 30%", "2026-10-01")], baseline):
        problems.append("a poll older than the baseline was used")
    # Implausible numbers (a party share read as approval) are rejected.
    if collect.pick_gallup_poll([p("한국갤럽 대통령 지지율 4%, 민주 38% 국힘 26% 무당층 27%", "2026-10-24")], baseline):
        problems.append("an implausible approval figure was accepted")
    # The searches are finished URLs, not URLs searched for as text.
    import inspect
    src = inspect.getsource(collect._collect_sentiment)
    if "_gnews_kr(" in src or "_gnews(_gnews" in src:
        problems.append("the poll searches are wrapped in _gnews twice again")
    seen = []
    saved = collect._parse_feed
    collect._parse_feed = lambda url, accept=None: seen.append(url) or []
    try:
        collect._collect_sentiment()
    finally:
        collect._parse_feed = saved
    from urllib.parse import unquote
    nested = [u for u in seen if "news.google.com" in unquote(u.split("q=", 1)[-1])]
    if len(seen) < 4:
        problems.append(f"only {len(seen)} search(es) made")
    if nested:
        problems.append(f"a poll search asks Google News to search for a URL: {nested[0][:90]}")
    return problems


def check_feed_403_retries_as_browser() -> list[str]:
    """A publisher feed that 403s the collector's agent is asked once more as a browser."""
    calls = []

    class _R:
        def __init__(self, code):
            self.status_code, self.content = code, b"<rss><channel><item><title>t</title></item></channel></rss>"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    def fake_get(url, timeout=None, headers=None):
        calls.append((url, headers.get("User-Agent", "")))
        return _R(200 if "Mozilla" in headers.get("User-Agent", "") else 403)

    saved = collect.requests.get
    collect.requests.get = fake_get
    problems = []
    try:
        got = collect._parse_one("https://www.aei.org/feed/", retries=1)
        if len(got) != 1 or len(calls) != 2:
            problems.append(f"403 then browser retry gave {len(got)} entries over {len(calls)} calls")
        calls.clear()
        collect._parse_one("https://news.google.com/rss/search?q=x", retries=1)
        if len(calls) != 1:
            problems.append("a Google News search was retried as a browser")
    finally:
        collect.requests.get = saved
    return problems


CHECKS.extend([
    ("dead native feed URLs stay gone; silent feeds fixed or retired", check_dead_native_urls_stay_gone),
    ("Hill calendar keeps realistic Korea/Indo-Pacific hearings", check_hill_calendar_keeps_realistic_titles),
    ("KCNA Watch scrape reads both link shapes", check_kcna_watch_parser),
    ("Gallup parser reads the press and never mixes polls", check_gallup_parser),
    ("a 403 feed is retried once as a browser", check_feed_403_retries_as_browser),
])


def check_link_quality() -> list[str]:
    """Every link a reader can click: see test_links.py."""
    import test_links
    problems = []
    for label, fn in test_links.CHECKS:
        try:
            problems += [f"{label}: {p}" for p in fn()]
        except Exception as e:                                  # noqa: BLE001
            problems.append(f"{label}: raised {type(e).__name__}: {e}")
    return problems


CHECKS.append(("link quality (publisher, decoding, repair, dedup, labels)", check_link_quality))


def main() -> int:
    failed = 0
    for label, fn in CHECKS:
        problems = fn()
        print(f"  {'FAIL' if problems else 'OK  '}  {label}")
        for p in problems:
            print(f"          {p}")
        failed += bool(problems)
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
