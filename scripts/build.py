#!/usr/bin/env python3
"""researchmap の公開データからサイトを組み立てる。

使い方:
    python scripts/build.py            # researchmap から取得して public/ に出力
    python scripts/build.py --offline  # data/ に保存済みの JSON だけで組み立てる

標準ライブラリだけで動く。外部パッケージは使わない。
"""
import argparse
import hashlib
import html
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "public"
DATA = ROOT / "data"
API = "https://api.researchmap.jp"

# researchmap の区分。(API 上の名前, 見出しの英字, 見出しの日本語)
CATEGORIES = [
    ("published_papers", "Papers", "論文"),
    ("misc", "Misc", "MISC"),
    ("books_etc", "Books", "書籍等出版物"),
    ("presentations", "Presentations", "講演・口頭発表等"),
    ("industrial_property_rights", "Patents", "産業財産権"),
    ("awards", "Awards", "受賞"),
    ("research_projects", "Grants", "共同研究・競争的資金等の研究課題"),
]

# 区分ごとに、題目・人名・掲載先・日付が入っている可能性のある項目名。
# 先頭から順に探し、最初に見つかったものを使う。
TITLE_KEYS = ["paper_title", "book_title", "presentation_title", "award_name",
              "industrial_property_right_title", "research_project_title", "title"]
PEOPLE_KEYS = ["authors", "presenters", "winners", "inventors", "investigators"]
VENUE_KEYS = ["publication_name", "event", "association", "publisher",
              "offer_organization"]
DATE_KEYS = ["publication_date", "award_date", "registration_date",
             "patent_announcement_date", "application_date", "from_date",
             "from_event_date"]

BOOK_ROLES = {"sole_author": "単著", "joint_author": "共著", "editor": "編者",
              "joint_editor": "共編者", "supervisor": "監修", "contributor": "分担執筆",
              "sole_translator": "単訳", "joint_translation": "共訳",
              "joint_translator": "共訳"}
PROJECT_ROLES = {"principal_investigator": "研究代表者", "coinvestigator": "研究分担者"}

LANG = "ja"  # 組み立て中の言語。build_site() が切り替える
BASE = ""  # 正規URLの起点。build_site() が site.json の site_url から設定する

TEXT = {
    "ja": {
        "lead": "筆頭著者", "referee": "査読有り", "corresponding": "責任著者",
        "invited": "招待有り", "award": "受賞", "for": "対象：",
        "registered": "登録", "published": "公開", "filed": "出願",
        "role": "担当：", "scope": "範囲：", "original": "原著：", "sep": "，",
        "nav": ["プロフィール", "研究", "業績一覧", "担当授業", "お知らせ"],
        "cv": "教育研究業績書（PDF）", "other_lang": "English",
        "research": "研究", "featured": "主な業績", "teaching": "担当授業", "news": "お知らせ",
        "related": "関連業績",
        "all_pubs": "すべての業績を見る　→", "pubs_title": "業績一覧",
        "pubs_note": "この一覧は {rm} から自動で取得しています。　最終取得日：{date}",
        "pubs_desc": "{name}の業績一覧。researchmap から自動で取得しています。",
        "photo_alt": "{name}の写真", "site_nav": "サイト内", "cat_nav": "区分",
        "refereed": "査読あり論文", "nonrefereed": "査読なし論文・プレプリント",
    },
    "en": {
        "lead": "Lead author", "referee": "Peer-reviewed", "corresponding": "Corresponding",
        "invited": "Invited", "award": "Award", "for": "For: ",
        "registered": "Registered", "published": "Published", "filed": "Filed",
        "role": "Role: ", "scope": "Scope: ", "original": "Original: ", "sep": ", ",
        "nav": ["Profile", "Research", "Publications", "Teaching", "News"],
        "cv": "CV (PDF, in Japanese)", "other_lang": "日本語",
        "research": "", "featured": "Selected", "teaching": "", "news": "",
        "related": "Related work",
        "all_pubs": "All publications　→", "pubs_title": "Publications",
        "pubs_note": "This list is generated automatically from {rm}.　Last retrieved: {date}",
        "pubs_desc": "Publications of {name}, generated automatically from researchmap.",
        "photo_alt": "Portrait of {name}", "site_nav": "Site", "cat_nav": "Categories",
        "refereed": "Peer-reviewed papers", "nonrefereed": "Other papers and preprints",
    },
}
CATEGORY_EN = {"論文": "Papers", "MISC": "Misc", "書籍等出版物": "Books",
               "講演・口頭発表等": "Presentations", "産業財産権": "Patents", "受賞": "Awards",
               "共同研究・競争的資金等の研究課題": "Research grants"}
MONTHS = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "June", "July", "Aug.", "Sept.",
          "Oct.", "Nov.", "Dec."]
BOOK_ROLES_EN = {"sole_author": "sole author", "joint_author": "co-author", "editor": "editor",
                 "joint_editor": "co-editor", "supervisor": "supervisor",
                 "contributor": "contributor", "sole_translator": "translator",
                 "joint_translation": "co-translator", "joint_translator": "co-translator"}
PROJECT_ROLES_EN = {"principal_investigator": "Principal investigator",
                    "coinvestigator": "Co-investigator"}


def t(key):
    return TEXT[LANG][key]


FONTS = ("https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600"
         "&family=Montserrat:wght@300;500;600;700"
         "&family=Noto+Sans+JP:wght@400;500;700&display=swap")


def esc(value):
    """HTML に埋め込む文字列は必ずここを通す。"""
    return html.escape(str(value), quote=True)


def safe_url(url):
    """http(s) のリンクだけを通す。"""
    if isinstance(url, str) and url.startswith(("https://", "http://")):
        return esc(url)
    return None


LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")


def linkify(text):
    """文中の [文字](https://...) をリンクにする。それ以外の部分はエスケープする。"""
    out, pos = [], 0
    for m in LINK.finditer(text):
        out.append(esc(text[pos:m.start()]))
        out.append(f'<a href="{safe_url(m.group(2))}">{esc(m.group(1))}</a>')
        pos = m.end()
    out.append(esc(text[pos:]))
    return "".join(out)


def pick(obj):
    """{"ja": ..., "en": ...} の形から、組み立て中の言語を優先して取り出す。"""
    if isinstance(obj, dict):
        other = "en" if LANG == "ja" else "ja"
        return obj.get(LANG) or obj.get(other) or ""
    return obj or ""


def first(item, keys):
    for key in keys:
        if item.get(key):
            return item[key]
    return ""


def fetch_category(permalink, name):
    """1 区分を全件取得する。件数が多い場合は続きを順に取りに行く。"""
    items, start, total = [], 1, None
    while total is None or len(items) < total:
        url = f"{API}/{permalink}/{name}?format=json&limit=100&start={start}"
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                     "User-Agent": "keishinomura.com site builder (+https://www.keishinomura.com/)"})
        with urllib.request.urlopen(req, timeout=30) as res:
            page = json.load(res)
        got = page.get("items", [])
        total = page.get("total_items", len(got))
        if not got:
            break
        items.extend(got)
        start += len(got)
        time.sleep(1)  # 相手のサーバーに負荷をかけない
    return {"total_items": total or len(items), "items": items}


def load(permalink, offline):
    """全区分のデータを返す。取得できた分は data/ に保存する。"""
    DATA.mkdir(exist_ok=True)
    result = {}
    for name, _, _ in CATEGORIES:
        cache = DATA / f"{name}.json"
        if not offline:
            try:
                data = fetch_category(permalink, name)
                cache.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
            except (urllib.error.URLError, TimeoutError, ValueError) as err:
                print(f"[error] {name} を取得できませんでした: {err}", file=sys.stderr)
                raise SystemExit(1)
        if cache.exists():
            result[name] = json.loads(cache.read_text(encoding="utf-8"))
        else:
            print(f"[warn] {name}: 保存済みのデータがありません", file=sys.stderr)
            result[name] = {"total_items": 0, "items": []}
    return result


def is_public(item):
    return item.get("display", "disclosed") == "disclosed"


def format_date(value):
    """2026-12 → 2026年12月。"""
    if not value:
        return ""
    parts = str(value).split("-")
    if LANG == "en":
        return f"{MONTHS[int(parts[1]) - 1]} {parts[0]}" if len(parts) > 1 else parts[0]
    text = f"{parts[0]}年"
    if len(parts) > 1:
        text += f"{int(parts[1])}月"
    return text


def people(item, own_names):
    value = first(item, PEOPLE_KEYS)
    names = pick(value)
    if not isinstance(names, list):
        text = pick(item.get("presenters_text") or item.get("winners_text"))
        return esc(text) if isinstance(text, str) else ""
    out = []
    for person in names:
        name = person.get("name", "") if isinstance(person, dict) else str(person)
        if not name:
            continue
        out.append(f"<b>{esc(name)}</b>" if name in own_names else esc(name))
    return ", ".join(out)


def date_range(item):
    date = first(item, DATE_KEYS)
    if not date:
        return ""
    text = format_date(date)
    if item.get("to_date"):
        text += f" - {format_date(item['to_date'])}"
    return text


def venue(item):
    """題目の下に出す 1 行。区分によって使う項目が違う。"""
    parts = []
    if "industrial_property_right_title" in item:  # 産業財産権
        if item.get("patent_number"):
            parts.append(esc(item["patent_number"]))
            parts.append(t("registered") + " " + format_date(item.get("registration_date")))
        elif item.get("patent_announcement_number"):
            parts.append(esc(item["patent_announcement_number"]))
            parts.append(t("published") + " " + format_date(item.get("patent_announcement_date")))
        elif item.get("application_number"):
            parts.append(esc(item["application_number"]))
        if item.get("application_date"):
            parts.append(t("filed") + " " + format_date(item["application_date"]))
        return "　".join(parts)
    if "research_project_title" in item:  # 競争的資金
        org = pick(item.get("offer_organization"))
        system, category = pick(item.get("system_name")), pick(item.get("category"))
        scheme = system if category and category in system else f"{system} {category}".strip()
        parts = [esc(x) for x in (org, scheme) if x]
        roles = PROJECT_ROLES if LANG == "ja" else PROJECT_ROLES_EN
        role = roles.get(item.get("research_project_owner_role"))
        if role:
            parts.append(role)
        parts.append(date_range(item))
        return "　".join(x for x in parts if x)
    if "book_title" in item:  # 書籍
        roles = BOOK_ROLES if LANG == "ja" else BOOK_ROLES_EN
        role = roles.get(item.get("book_owner_role"))
        scope = pick(item.get("book_owner_range"))
        if role or scope:
            label = t("sep").join(x for x in (t("role") + role if role else "",
                                              t("scope") + scope if scope else "") if x)
            parts.append(esc(label))
        origin = pick(item.get("originators"))
        if isinstance(origin, list) and origin:
            names = ", ".join(esc(o.get("name", "")) for o in origin if isinstance(o, dict))
            parts.append(t("original") + names)
        parts.append(esc(pick(item.get("publisher"))))
        parts.append(date_range(item))
        isbn = (item.get("identifiers") or {}).get("isbn") or []
        if isbn:
            parts.append(f"ISBN: {esc(isbn[0])}")
        return "　".join(x for x in parts if x)
    name = pick(first(item, VENUE_KEYS))
    if name:
        parts.append(esc(name))
    vol, num = item.get("volume"), item.get("number")
    if vol:
        parts.append(esc(vol) + (f"({esc(num)})" if num else ""))
    elif num:
        parts.append(f"({esc(num)})")
    start, end = item.get("starting_page"), item.get("ending_page")
    if start:
        parts.append(esc(start) + (f"-{esc(end)}" if end and end != start else ""))
    parts.append(date_range(item))
    return "　".join(x for x in parts if x)


def link_of(item):
    for ref in item.get("see_also", []) or []:
        if ref.get("label") == "doi" and safe_url(ref.get("@id")):
            return safe_url(ref["@id"])
    for ref in item.get("see_also", []) or []:
        if ref.get("label") == "url" and safe_url(ref.get("@id")):
            return safe_url(ref["@id"])
    return None


def badges(item, extra=()):
    out = []
    roles = item.get("published_paper_owner_roles") or []
    if "lead" in roles:
        out.append(f'<span class="badge lead">{t("lead")}</span>')
    if item.get("referee"):
        out.append(f'<span class="badge">{t("referee")}</span>')
    if "corresponding" in roles:
        out.append(f'<span class="badge">{t("corresponding")}</span>')
    if item.get("invited"):
        out.append(f'<span class="badge">{t("invited")}</span>')
    out.extend(extra)
    return f'<div class="badges">{"".join(out)}</div>' if out else ""


def by_date(items):
    """新しい順に並べる。日付のないものは最後。"""
    return sorted(items, key=lambda i: str(first(i, DATE_KEYS)), reverse=True)


def render_list(items, own_names, notes=None, awarded=()):
    """年表のように、同じ年が続くあいだは年を 1 度だけ出す。"""
    out, last_year = [], None
    for item in by_date(items):
        year = str(first(item, DATE_KEYS))[:4]
        rm_id = item.get("rm:id")
        extra = (f'<span class="badge award">{t("award")}</span>',) if rm_id in awarded else ()
        out.append(render_item(item, own_names, (notes or {}).get(rm_id, ""), extra,
                               show_year=(year != last_year)))
        last_year = year
    return "".join(out)


def render_item(item, own_names, note="", extra_badges=(), show_year=True):
    title = esc(pick(first(item, TITLE_KEYS)))
    url = link_of(item)
    if url:
        title = f'<a href="{url}">{title}</a>'
    year = esc(str(first(item, DATE_KEYS))[:4])
    who = people(item, own_names)
    where = venue(item)
    if note:
        where += ("　／　" if where else "") + esc(note)
    rows = [badges(item, extra_badges), f'<div class="title">{title}</div>']
    subject = pick(item.get("award_title"))
    if subject:
        rows.append(f'<div class="meta">{t("for")}{esc(subject)}</div>')
    if who:
        rows.append(f'<div class="meta">{who}</div>')
    if where:
        rows.append(f'<div class="meta">{where}</div>')
    cls = "item new-year" if show_year else "item same-year"
    year_html = year if show_year else ""
    return (f'<div class="{cls}"><div class="year num">{year_html}</div>'
            f'<div class="body">{"".join(rows)}</div></div>')


def sec(en, ja, anchor, count=None):
    tail = f'<div class="count num">{count}</div>' if count is not None else ""
    sub = f'<span class="ja">{esc(ja)}</span>' if ja else ""
    return (f'<div class="sec" id="{esc(anchor)}"><h2><span class="cap">{esc(en)}</span>'
            f'{sub}</h2><div class="line"></div>{tail}</div>')


def root():
    """assets や別言語のページへの相対パスの起点。"""
    return "" if LANG == "ja" else "../"


def css_version():
    """style.css の中身から作る短い印。CSS を変えると印も変わり，
    ブラウザが古い CSS を使い続けるのを防ぐ。"""
    data = (ROOT / "assets" / "style.css").read_bytes()
    return hashlib.sha256(data).hexdigest()[:8]


def page(title, body, aside, description, filename):
    name = "" if filename == "index.html" else filename
    ja_url, en_url = f"{BASE}/{name}", f"{BASE}/en/{name}"
    canonical = ja_url if LANG == "ja" else en_url
    return f"""<!doctype html>
<html lang="{LANG}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(canonical)}">
<link rel="alternate" hreflang="ja" href="{esc(ja_url)}">
<link rel="alternate" hreflang="en" href="{esc(en_url)}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{esc(FONTS)}">
<link rel="stylesheet" href="{root()}assets/style.css?v={css_version()}">
<link rel="icon" type="image/png" href="{root()}assets/favicon.png">
<link rel="apple-touch-icon" href="{root()}assets/apple-touch-icon.png">
</head>
<body>
<div class="shell">
<main>
{body}
</main>
<aside>
{aside}
</aside>
</div>
</body>
</html>
"""


def aside_html(site, current, filename, has_teaching=True):
    labels = t("nav")
    nav = [("index.html", labels[0], "home"),
           ("index.html#research", labels[1], ""),
           ("publications.html", labels[2], "pubs")]
    if has_teaching:
        nav.append(("index.html#teaching", labels[3], ""))
    nav.append(("index.html#news", labels[4], ""))
    links = ""
    for href, label, key in nav:
        mark = ' aria-current="page"' if key == current else ""
        links += f'<a href="{href}"{mark}>{esc(label)}</a>'
    rm = f'https://researchmap.jp/{esc(site["researchmap_id"])}'
    cv = safe_url(site.get("cv_url"))
    cv_link = f'<a href="{cv}">{t("cv")}</a>' if cv else ""
    other = f"../{filename}" if LANG == "en" else f"en/{filename}"
    other_code = "ja" if LANG == "en" else "en"
    return (f'<nav aria-label="{t("site_nav")}">{links}</nav><div class="sep"></div>'
            f'<div class="links">{cv_link}<a href="{rm}">researchmap</a>'
            f'<a href="{other}" lang="{other_code}" hreflang="{other_code}">{t("other_lang")}</a></div>'
            f'<div class="copy">© {esc(site["name_en"])}</div>')


def featured_papers(site, papers):
    """トップページの「主な業績」。researchmap の主要業績の印を優先する。"""
    marked = [p for p in papers if p.get("major_achievement")]
    if marked:
        return marked
    by_id = {p.get("rm:id"): p for p in papers}
    return [by_id[i] for i in site["featured"]["ids"] if i in by_id]


def localized(site):
    """site.json のうち、組み立て中の言語の内容を返す。"""
    if LANG == "ja":
        return site
    merged = dict(site)
    merged.update(site.get("en", {}))
    return merged


def build_index(site, data):
    loc = localized(site)
    own = set(site["own_names"])
    papers = [p for p in data["published_papers"]["items"] if is_public(p)]
    rm = f'https://researchmap.jp/{esc(site["researchmap_id"])}'
    cv = safe_url(site.get("cv_url"))

    affil = "".join(f'<div>{esc(a["org"])}　<b>{esc(a["role"])}</b></div>'
                    for a in loc["affiliations"])
    pills = "".join(f'<span class="pill">{esc(k)}</span>' for k in loc["keywords"])
    buttons = f'<a class="btn solid" href="{cv}">{t("cv")}</a>' if cv else ""
    buttons += f'<a class="btn" href="{rm}">researchmap</a>'

    by_id = {}
    for name, _, _ in CATEGORIES:
        for it in data[name]["items"]:
            if is_public(it):
                by_id[str(it.get("rm:id"))] = it

    def related(i, a):
        """柱ごとの関連業績。site.json の research[].related に researchmap の ID を並べる。"""
        ids = a.get("related") or site["research"][i - 1].get("related", [])
        rows = []
        for rm_id in ids:
            it = by_id.get(str(rm_id))
            if not it:
                continue
            title = esc(pick(first(it, TITLE_KEYS)))
            url = link_of(it)
            if url:
                title = f'<a href="{url}">{title}</a>'
            rows.append(f'<li><span class="t">{title}</span>'
                        f'<span class="v">{venue(it)}</span></li>')
        if not rows:
            return ""
        return (f'<div class="related"><div class="label">{t("related")}</div>'
                f'<ul>{"".join(rows)}</ul></div>')

    def figure_html(i, a):
        """柱に添える図。site.json の research[].figure に名前を書くと，
        content/<名前>.<言語>.html を差し込む（自分で書いたファイルなのでそのまま入れる）。"""
        shared = site["research"][i - 1] if i <= len(site["research"]) else {}
        name = a.get("figure") or shared.get("figure") or ""
        if not name.replace("-", "").isalnum():
            return ""
        for lang in (LANG, "ja"):
            path = ROOT / "content" / f"{name}.{lang}.html"
            if path.exists():
                return path.read_text(encoding="utf-8")
        return ""

    def area(i, a):
        en = f'<div class="en cap">{esc(a["en"])}</div>' if a.get("en") else ""
        return (f'<div class="area"><div class="num">{i:02d}</div><div>'
                f'<h3>{esc(a["title"])}</h3>{en}<p>{esc(a["text"])}</p>'
                f'{figure_html(i, a)}{related(i, a)}</div></div>')
    areas = "".join(area(i, a) for i, a in enumerate(loc["research"], 1))

    notes = loc.get("featured_notes") or site["featured"].get("notes", {})
    pubs = render_list(featured_papers(site, papers), own, notes,
                       set(site["featured"].get("awarded", [])))

    teaching_items = loc.get("teaching") or []
    teaching = ""
    if teaching_items:
        cells = "".join(
            f'<div><h3>{esc(x["title"])}</h3><div class="text">{esc(x["text"])}</div>'
            f'<div class="period">{esc(x["period"])}</div></div>' for x in teaching_items)
        teaching = (f'<section>{sec("Teaching", t("teaching"), "teaching")}'
                    f'<div class="grid">{cells}</div></section>')
    news = "".join(
        f'<div class="news"><div class="date">{esc(n["date"])}</div>'
        f'<div class="text">{linkify(n["text"])}</div></div>' for n in loc["news"])

    if LANG == "ja":
        name_line = (f'<span class="name-ja">{esc(site["name_ja"])}</span>'
                     f'<span class="name-en cap">{esc(site["name_reading"])}</span>')
        title = f'{site["name_ja"]}（{site["name_en"]}）'
        shown_name = site["name_ja"]
    else:
        name_line = f'<span class="name-ja" lang="ja">{esc(site["name_ja"])}</span>'
        title = site["name_en"]
        shown_name = site["name_en"]

    body = f"""<section>
<h1>{esc(site["name_en"])}</h1>
<div class="rule"></div>
<div class="who">
<img src="{root()}assets/portrait.jpg" alt="{esc(t("photo_alt").format(name=shown_name))}" width="148" height="148">
<div class="who-text">
<div class="name">{name_line}</div>
<div class="affil">{affil}<div class="sub">{esc(loc["degree_and_fields"])}</div></div>
</div>
</div>
<p class="intro">{esc(loc["intro"])}</p>
<div class="pills">{pills}</div>
<div class="buttons">{buttons}</div>
</section>
<section>{sec("Research", t("research"), "research")}{areas}</section>
<section>{sec("Publications", t("featured"), "publications")}{pubs}
<a class="more" href="publications.html">{t("all_pubs")}</a></section>
{teaching}
<section>{sec("News", t("news"), "news")}{news}</section>"""
    return page(title, body, aside_html(site, "home", "index.html", bool(teaching_items)),
                loc["intro"], "index.html")


def build_publications(site, data, updated):
    loc = localized(site)
    own = set(site["own_names"])
    rm = f'https://researchmap.jp/{esc(site["researchmap_id"])}'
    groups = []
    for name, en, ja in CATEGORIES:
        items = [i for i in data[name]["items"] if is_public(i)]
        if name == "published_papers":
            refereed = [i for i in items if i.get("referee")]
            others = [i for i in items if not i.get("referee")]
            groups.append(("Peer-reviewed", "査読あり論文", t("refereed"), "papers", refereed))
            groups.append(("Other papers", "査読なし論文・プレプリント", t("nonrefereed"),
                           "papers-other", others))
        else:
            label = ja if LANG == "ja" else CATEGORY_EN.get(ja, en)
            groups.append((en, ja, label, name.replace("_", "-"), items))
    groups = [g for g in groups if g[4]]

    jump = "".join(f'<a class="pill" href="#{esc(a)}">{esc(label)}　{len(items)}</a>'
                   for _, _, label, a, items in groups)
    sections = "".join(
        f'<section>{sec(en, ja if LANG == "ja" else "", a, len(items))}'
        f'{render_list(items, own)}</section>'
        for en, ja, _, a, items in groups)
    shown_name = site["name_ja"] if LANG == "ja" else site["name_en"]
    note = t("pubs_note").format(rm=f'<a href="{rm}"><b>researchmap</b></a>', date=esc(updated))
    body = f"""<section>
<h1>Publications</h1>
<div class="rule"></div>
<div class="lead-line"><span class="big">{esc(t("pubs_title") if LANG == "ja" else shown_name)}</span><span class="small">{esc(shown_name if LANG == "ja" else "")}</span></div>
<p class="note">{note}</p>
<nav class="pills" aria-label="{t("cat_nav")}">{jump}</nav>
</section>
{sections}"""
    title = f'{t("pubs_title")} | {shown_name}'
    return page(title, body,
                aside_html(site, "pubs", "publications.html", bool(loc.get("teaching"))),
                t("pubs_desc").format(name=shown_name), "publications.html")


# 旧サイト（Google Sites）のアドレス。訪問者を新しいページへ送る。
# 値が None のものは site.json の cv_url を使う。
REDIRECTS = {"home": "./", "contact": "./", "cv": None}


def redirect_page(target, canonical):
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>Redirecting</title>
<link rel="canonical" href="{esc(canonical)}">
<meta http-equiv="refresh" content="0; url={esc(target)}">
<meta name="robots" content="noindex">
</head>
<body>
<p><a href="{esc(target)}">{esc(canonical)}</a></p>
</body>
</html>
"""


def not_found_page(site):
    name = f'{site["name_ja"]}（{site["name_en"]}）'
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Page not found | {esc(name)}</title>
<meta name="robots" content="noindex">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{esc(FONTS)}">
<link rel="stylesheet" href="/assets/style.css?v={css_version()}">
<link rel="icon" type="image/png" href="/assets/favicon.png">
</head>
<body>
<div class="shell">
<main>
<header>
<h1>Not Found</h1>
<div class="rule"></div>
<p class="intro">お探しのページは見つかりませんでした。<br><span lang="en">The page you are looking for could not be found.</span></p>
<div class="buttons">
<a class="btn solid" href="/">トップページ</a>
<a class="btn" href="/publications.html">業績一覧</a>
<a class="btn" href="/en/" lang="en" hreflang="en">English</a>
</div>
</header>
</main>
</div>
</body>
</html>
"""


def write_extras(site):
    """旧アドレスからの転送、404 のページ、サイトマップを書き出す。"""
    base = site["site_url"].rstrip("/")
    for name, target in REDIRECTS.items():
        if target is None:
            target = site["cv_url"] if safe_url(site.get("cv_url")) else "./"
        canonical = target if target.startswith("http") else f"{base}/"
        (OUT / f"{name}.html").write_text(redirect_page(target, canonical), encoding="utf-8")
    (OUT / "404.html").write_text(not_found_page(site), encoding="utf-8")
    pages = ["/", "/publications.html", "/en/", "/en/publications.html"]
    urls = "".join(f"<url><loc>{esc(base + path)}</loc></url>\n" for path in pages)
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n", encoding="utf-8")
    (OUT / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true",
                        help="researchmap に接続せず、data/ の保存済みデータで組み立てる")
    args = parser.parse_args()

    site = json.loads((ROOT / "content" / "site.json").read_text(encoding="utf-8"))
    data = load(site["researchmap_id"], args.offline)
    now = datetime.now(timezone.utc)

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "assets").mkdir(parents=True)
    for src in (ROOT / "assets").iterdir():
        shutil.copy2(src, OUT / "assets" / src.name)
    global LANG, BASE
    BASE = site["site_url"].rstrip("/")
    for lang, folder in (("ja", OUT), ("en", OUT / "en")):
        LANG = lang
        folder.mkdir(exist_ok=True)
        if lang == "ja":
            updated = f"{now.year}年{now.month}月{now.day}日"
        else:
            updated = f"{now.day} {MONTHS[now.month - 1]} {now.year}"
        (folder / "index.html").write_text(build_index(site, data), encoding="utf-8")
        (folder / "publications.html").write_text(
            build_publications(site, data, updated), encoding="utf-8")
    write_extras(site)
    cname = ROOT / "CNAME"
    if cname.exists():
        shutil.copy2(cname, OUT / "CNAME")
    counts = ", ".join(f'{n}={len(data[n]["items"])}' for n, _, _ in CATEGORIES)
    print(f"[ok] public/ に出力しました（{counts}）")


if __name__ == "__main__":
    main()
