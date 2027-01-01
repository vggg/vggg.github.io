#!/usr/bin/env python3
"""Checks for vggg.github.io. Standard library only.

    python3 scripts/check_site.py            # standard check
    python3 scripts/check_site.py --strict   # also fails on orphan files in assets/

Fails on: a missing local asset, a PNG over 350 KB, a slide image that is not
16:9, an <img> without an onerror fallback, an external script, stylesheet or
font, a privacy leak, or a project card that is missing a required part.

Private names are never listed in this public file. To check for them, put one
case-insensitive regular expression per line in a file outside the repository
and point SITE_DENYLIST at it, or keep it in an untracked `.denylist` here.
"""
import os
import re
import struct
import sys
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_PNG = 350 * 1024
# Images that index.html does not show but the share-card generator reads.
SHARE_SOURCES = {"assets/vikram.jpg", "assets/shuttler-report.jpg",
                 "assets/tiq-dashboard.jpg", "assets/presentable-tree.jpg"}
CARD_PARTS = ("project-header", "punchline", "lesson", "stack")

PRIVACY = [
    ("local filesystem path", re.compile(r"(?:/Users|/home)/[A-Za-z]|file://")),
    ("dollar amount", re.compile(r"\$\s?\d")),
    ("exact token count", re.compile(r"\d[\d,.]*\s*(?:k|K|M|million|thousand)?\s+tokens\b")),
    ("email address", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
]
REVIEW = [("the word 'token' (relative figures need explicit approval)", re.compile(r"\btokens?\b", re.I))]


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.imgs, self.refs, self.external, self.cards, self.thread_rows = [], [], [], [], []
        self.stack, self.card, self.text = [], None, []
        self.in_thread = self.in_td = False
        self.td_seen = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag not in ("img", "meta", "link", "br", "hr", "input"):
            self.stack.append(tag)
        if tag == "img":
            self.imgs.append(a)
        if tag == "script" and a.get("src"):
            self.external.append("script " + a["src"])
        if tag == "link" and "stylesheet" in (a.get("rel") or ""):
            self.external.append("stylesheet " + (a.get("href") or ""))
        if tag == "link" and re.search(r"fonts\.|\.woff", a.get("href") or ""):
            self.external.append("font " + a["href"])
        for key in ("src", "href"):
            v = a.get(key)
            if v and not re.match(r"(?:https?:|mailto:|#|data:)", v):
                self.refs.append(v.split("?")[0].split("#")[0])
        if tag == "article" and "project" in cls:
            self.card = {"id": a.get("id"), "classes": set(), "h2": "", "badge": False, "line": self.getpos()[0]}
            self.cards.append(self.card)
        if self.card is not None:
            self.card["classes"].update(cls)
            if "badge" in cls:
                self.card["badge"] = True
            if tag == "h2":
                self.card["_h2"] = True
        if a.get("id") == "thread-heading":
            self.in_thread = True
        if self.in_thread and tag == "tr":
            self.td_seen = 0
        if self.in_thread and tag == "td":
            self.td_seen += 1
            self.in_td = self.td_seen == 1

    def handle_endtag(self, tag):
        if tag == "article":
            self.card = None
        if tag == "h2" and self.card is not None:
            self.card.pop("_h2", None)
        if tag == "td":
            self.in_td = False
        if tag == "table":
            self.in_thread = False

    def handle_data(self, data):
        self.text.append(data)
        if self.card is not None and self.card.get("_h2"):
            self.card["h2"] += data
        if self.in_td and data.strip():
            self.thread_rows.append(data.strip())


def png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def denylist():
    path = os.environ.get("SITE_DENYLIST") or os.path.join(ROOT, ".denylist")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return [re.compile(line.strip(), re.I) for line in fh if line.strip() and not line.startswith("#")]


def main():
    strict = "--strict" in sys.argv
    fails, notes = [], []
    index = os.path.join(ROOT, "index.html")
    raw = open(index, encoding="utf-8").read()
    page = Page()
    page.feed(raw)

    # 1. assets
    for ref in sorted(set(page.refs)):
        if not os.path.isfile(os.path.join(ROOT, ref)):
            fails.append("missing local file: %s" % ref)
    for img in page.imgs:
        src = img.get("src") or ""
        if re.match(r"https?:", src):
            fails.append("image on an external host: %s" % src)
        if "onerror" not in img:
            fails.append("<img> without an onerror fallback: %s" % src)
    for base, _, files in os.walk(os.path.join(ROOT, "assets")):
        for name in files:
            path = os.path.join(base, name)
            rel = os.path.relpath(path, ROOT)
            if name.lower().endswith(".png") and "/share/" not in rel and name not in ("og.png", "apple-touch-icon.png"):
                if os.path.getsize(path) > MAX_PNG:
                    fails.append("%s is %d KB, over 350 KB" % (rel, os.path.getsize(path) // 1024))
            if re.match(r"presentable-slide-\d+\.png$", name):
                size = png_size(path)
                if not size or abs(size[0] * 9 - size[1] * 16) > 16:
                    fails.append("%s is not 16:9 (%s)" % (rel, size))
    for ext in page.external:
        fails.append("external dependency: %s" % ext)

    # 2. privacy
    lines = raw.splitlines()
    for label, rx in PRIVACY:
        for n, line in enumerate(lines, 1):
            m = rx.search(line)
            if m and not (label == "email address" and "mailto:" in line):
                fails.append("privacy, %s, line %d: %r" % (label, n, m.group(0)))
    for label, rx in REVIEW:
        hits = [n for n, line in enumerate(lines, 1) if rx.search(line)]
        if hits:
            notes.append("review: %s on line(s) %s" % (label, ", ".join(map(str, hits))))
    deny = denylist()
    if deny is None:
        notes.append("no private denylist found (SITE_DENYLIST or .denylist): private names were not checked")
    else:
        for rx in deny:
            for n, line in enumerate(lines, 1):
                if rx.search(line):
                    fails.append("privacy, denylisted term, line %d" % n)

    # 3. card structure
    thread = " | ".join(page.thread_rows).lower()
    if not page.cards:
        fails.append("no project cards found")
    for card in page.cards:
        name = card["h2"].strip() or "(no name)"
        if not card["id"]:
            fails.append("card %r has no id" % name)
        if not card["h2"].strip():
            fails.append("card at line %d has no <h2> name" % card["line"])
        if not card["badge"]:
            fails.append("card %r has no status badge" % name)
        for part in CARD_PARTS:
            if part not in card["classes"]:
                fails.append("card %r has no .%s" % (name, part))
        key = name.lower().replace("a claims checker for documents", "claims checker")
        if key not in thread:
            fails.append("card %r has no row in the thread table" % name)

    # 4. orphans (strict)
    if strict:
        used = set(page.refs) | SHARE_SOURCES
        used |= set(re.findall(r"assets/[\w./-]+", raw))
        for base, dirs, files in os.walk(ROOT):      # other pages (the poster) use assets too
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                if name.endswith(".html") and os.path.join(base, name) != os.path.join(ROOT, "index.html"):
                    with open(os.path.join(base, name), encoding="utf-8") as fh:
                        used |= set(re.findall(r"assets/[\w./-]+", fh.read()))
        for base, _, files in os.walk(os.path.join(ROOT, "assets")):
            for name in files:
                rel = os.path.relpath(os.path.join(base, name), ROOT)
                if rel not in used and "/share/" not in rel and not name.startswith("."):
                    fails.append("orphan file: %s" % rel)

    for note in notes:
        print("NOTE  " + note)
    for fail in fails:
        print("FAIL  " + fail)
    print("%d card(s), %d image(s), %d local reference(s): %s" % (
        len(page.cards), len(page.imgs), len(set(page.refs)), "FAILED" if fails else "ok"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
