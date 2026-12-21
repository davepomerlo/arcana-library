"""Reading pages for full public-domain books kept in content/mirror/<id>/.

The books come from Project Gutenberg (tools/import_gutenberg.py) or, when it allows downloads,
from sacred-texts.com (tools/mirror_sacred_texts.py). Here the pages are sanitised again (only
safe tags and attributes survive), wrapped in the site's layout with a note on where the text
comes from and its copyright status, and written to _site/mirror/.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import yaml
from bs4 import BeautifulSoup, Comment

ALLOWED_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "center", "cite", "code", "dd", "div", "dl", "dt", "em",
    "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "li", "ol", "p", "pre", "q", "s", "small",
    "span", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}
ALLOWED_ATTRS = {"href", "src", "alt", "id", "name", "title", "colspan", "rowspan", "width", "height", "lang", "dir", "rel"}

GUTENBERG_NOTE = (
    "Public domain in the United States. The text comes from "
    '<a href="https://www.gutenberg.org/ebooks/{n}" rel="noopener">Project Gutenberg eBook #{n}</a>, '
    "with Project Gutenberg's header, footer and licence removed; the book itself is unchanged, "
    "typos included. Outside the US, check your country's copyright rules before reusing it."
)

TERMS_NOTE = (
    "Reproduced from the Internet Sacred Text Archive (sacred-texts.com) with its attribution notice intact, "
    "under the archive's terms, which allow non-commercial electronic copies. This page is <strong>not</strong> "
    "covered by the Arcana Library's CC BY-SA licence and may not be used commercially."
)


def sanitise(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
        c.extract()
    for t in soup.find_all(True):
        if t.name not in ALLOWED_TAGS:
            if t.name in ("script", "style", "iframe", "object", "embed", "form", "noscript", "svg", "math"):
                t.decompose()
            else:
                t.unwrap()
            continue
        for k in list(t.attrs):
            v = t.attrs[k]
            v = " ".join(v) if isinstance(v, list) else str(v)
            if k not in ALLOWED_ATTRS or (k in ("href", "src") and re.match(r"\s*(javascript|data|vbscript):", v, re.I)):
                del t.attrs[k]
        if t.name == "a" and str(t.get("href", "")).startswith("http"):
            t["rel"] = "noopener"
    return str(soup)


def load(root: Path) -> list[dict]:
    books = []
    for meta_path in sorted((root / "content" / "mirror").glob("*/meta.json")):
        meta = json.loads(meta_path.read_text("utf-8"))
        meta["_dir"] = meta_path.parent
        books.append(meta)
    return books


def run(b, site, secs) -> list[dict]:
    OUT, ROOT, esc, page = b.OUT, b.ROOT, b.esc, b.page
    books = load(ROOT)
    planned = yaml.safe_load((ROOT / "data" / "sacred-texts-mirror.yaml").read_text("utf-8")).get("books", [])
    done_ids = {m["id"] for m in books}
    mdir = OUT / "mirror"
    mdir.mkdir(exist_ok=True)

    def note_for(m, p=None):
        if m.get("source") == "gutenberg":
            return GUTENBERG_NOTE.format(n=esc(str(m["ebook"])))
        orig = f' Original page: <a href="{esc(p["source"])}" rel="noopener">{esc(p["source"])}</a>.' if p else ""
        return TERMS_NOTE + orig

    for m in books:
        bid = m["id"]
        bout = mdir / bid
        bout.mkdir(parents=True, exist_ok=True)
        if (m["_dir"] / "images").is_dir():
            shutil.copytree(m["_dir"] / "images", bout / "images", dirs_exist_ok=True)
        pages = m.get("pages", [])
        gut = m.get("source") == "gutenberg"
        book_attrib = next((p["attribution"] for p in pages if p.get("attribution")), "")
        head = f'<nav class="crumbs"><a href="../../index.html">Home</a> › <a href="../index.html">Full-text books</a> › <a href="index.html">{esc(m["title"])}</a></nav>'
        for i, p in enumerate(pages):
            inner = sanitise((m["_dir"] / "pages" / p["file"]).read_text("utf-8"))
            prev_l = f'<a class="mn-prev" href="{pages[i - 1]["file"]}"><small>← Previous</small>{esc(pages[i - 1].get("title") or "")}</a>' if i else '<span class="mn-prev"></span>'
            next_l = f'<a class="mn-next" href="{pages[i + 1]["file"]}"><small>Next →</small>{esc(pages[i + 1].get("title") or "")}</a>' if i + 1 < len(pages) else '<span class="mn-next"></span>'
            nav = f'<nav class="mirror-nav" aria-label="Chapters">{prev_l}<a class="mn-toc" href="index.html">Contents</a>{next_l}</nav>'
            missing = ""
            if not gut and not p.get("attribution"):
                missing = f'<p class="muted">Attribution: {esc(book_attrib or m["title"] + ", at sacred-texts.com")}</p>'
            note = f'<div class="note mirror-note"><p>{note_for(m, p)}</p>{missing}</div>'
            body = f'{head}{nav}<article class="mirror-text">{inner}</article>{nav}{note}'
            title = p.get("title") or m["title"]
            (bout / p["file"]).write_text(page(site, title=f"{title} — {m['title']}", body=body, depth=2, body_class="mirror"), encoding="utf-8")
        toc = "".join(f'<li><a href="{esc(p["file"])}">{esc(p.get("title") or p["file"])}</a></li>' for p in pages)
        pd = f'<p><strong>Copyright status:</strong> {esc(m.get("basis") or "")}' + (
            f' The archive says: “{esc(m["public_domain_statement"])}”' if m.get("public_domain_statement") else "") + "</p>"
        sec = secs.get(m.get("section"), {})
        if gut:
            extra = (f'<p><strong>Edition:</strong> {esc(m.get("edition") or "")}</p>' if m.get("edition") else "") + (
                f'<p><strong>Transcription:</strong> {esc(" ".join(m.get("credits") or []))}</p>' if m.get("credits") else "")
            if m.get("check"):
                extra += f'<p><strong>Checked:</strong> {esc(m["check"])}</p>'
            src_line = f'{extra}<p class="muted">Imported {esc(m.get("fetched", ""))} with <code>tools/import_gutenberg.py</code>.</p>'
            kicker = "Full text · from Project Gutenberg"
        else:
            src_line = f'<p>Attribution: {esc(book_attrib or m["title"] + ", at sacred-texts.com")} · original: <a href="{esc(m["start"])}" rel="noopener">{esc(m["start"])}</a> · downloaded {esc(m.get("fetched", ""))}.</p>'
            kicker = "Full text · mirrored from sacred-texts.com"
        body = f"""<nav class="crumbs"><a href="../../index.html">Home</a> › <a href="../index.html">Full-text books</a></nav>
<p class="kicker">{kicker}{(' · ' + esc(sec['title'])) if sec else ''}</p>
<h1>{esc(m['title'])}</h1>
<p class="lede">{esc(m.get('author') or '')}{(' · ' + esc(str(m['year']))) if m.get('year') else ''}</p>
<p><a class="btn-start" href="{esc(pages[0]['file']) if pages else '#'}">Start reading →</a></p>
<h2>Contents</h2>
<ol class="mirror-toc">{toc}</ol>
<div class="note mirror-note"><p>{note_for(m)}</p>{src_line}{pd}</div>"""
        (bout / "index.html").write_text(page(site, title=m["title"], body=body, depth=2, body_class="mirror"), encoding="utf-8")

    def row(m):
        src = "Project Gutenberg" if m.get("source") == "gutenberg" else "sacred-texts.com"
        yr = f' · {m["year"]}' if m.get("year") else ""
        return (f'<li class="work"><a href="{esc(m["id"])}/index.html">{esc(m["title"])}</a>'
                f'<span class="w-meta">{esc(m.get("author") or "")}{yr} · {len(m.get("pages", []))} parts · from {src}</span></li>')
    rows = "".join(row(m) for m in sorted(books, key=lambda m: str(m.get("year") or "")))
    waiting = [x for x in planned if x["id"] not in done_ids]
    wait_html = ("<h2>Linked, not copied</h2><p class=\"muted\">These books are only on sacred-texts.com, which refuses automated downloads from GitHub's servers (every request answered “403 Forbidden”, December 2026), and neither Project Gutenberg nor Wikisource has them. So for now they are linked.</p><ul class=\"works\">"
                 + "".join(f'<li class="work"><a href="{esc(x["start"][0])}" rel="noopener">{esc(x["title"])}</a><span class="w-meta">{esc(x.get("author") or "")} · read at sacred-texts.com</span></li>' for x in waiting)
                 + "</ul>") if waiting else ""
    has_st = any(m.get("source") != "gutenberg" for m in books)
    st_note = f'<p>{TERMS_NOTE.replace("This page is", "Copies from sacred-texts.com are")}</p>' if has_st else ""
    body = f"""<nav class="crumbs"><a href="../index.html">Home</a> › <a href="../library.html">Library</a></nav>
<h1>Full-text books</h1>
<p class="lede">Complete public-domain books, split into chapters, to read beside this archive's own texts. All of them are also on the Internet Sacred Text Archive; the copies here come from Project Gutenberg.</p>
<div class="note"><p>These books are public domain in the United States. Project Gutenberg's header, footer and licence have been removed, as its licence allows; the texts are otherwise as Project Gutenberg published them, and each book links to its source. They are reproduced as historical documents: the UFO books in particular are period accounts, and their claims are their authors', not checked facts.</p>{st_note}</div>
{('<ul class="works">' + rows + '</ul>') if rows else '<p class="muted">No books have been imported yet.</p>'}
{wait_html}"""
    (mdir / "index.html").write_text(page(site, title="Full-text books", body=body, depth=1), encoding="utf-8")
    return books
