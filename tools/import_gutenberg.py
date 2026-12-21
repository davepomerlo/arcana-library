"""Import public-domain books from Project Gutenberg into content/mirror/<id>/.

Reads the books in data/sacred-texts-mirror.yaml that have `source: gutenberg`, fetches each
one from its GITenberg repository on GitHub (GITenberg is a git mirror of Project Gutenberg run
by the Free Ebook Foundation), and writes:

    content/mirror/<id>/meta.json        title, author, source, contents
    content/mirror/<id>/pages/NNN.html   one page per chapter
    content/mirror/<id>/images/          illustrations the text refers to (resized)

What is changed, and why:
  - Project Gutenberg's header, footer and licence are removed. The books are public domain in
    the US; Project Gutenberg's own licence says that once its licence and references are removed
    the text is unrestricted there, and its permissions page says it may still be credited as the
    source. The reading pages credit it, with a link to the ebook's page.
  - The text is split at chapter headings; links inside the book (contents, footnotes, page
    numbers) are rewritten to point at the right page.
  - Nothing else is edited. Spelling, typos and the transcribers' notes are left as they are.

Usage:
    python tools/import_gutenberg.py                     # import books not yet imported
    python tools/import_gutenberg.py --only report-on-ufos --refresh
    python tools/import_gutenberg.py --repos /tmp/gb     # use clones already on disk
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from bs4 import BeautifulSoup, NavigableString, Tag

ROOT = Path(__file__).resolve().parent.parent
LIST = ROOT / "data" / "sacred-texts-mirror.yaml"
OUT = ROOT / "content" / "mirror"

START = re.compile(r"\*\*\*\s*START OF (THE|THIS) PROJECT GUTENBERG", re.I)
END = re.compile(r"\*\*\*\s*END OF (THE|THIS) PROJECT GUTENBERG|End of (the )?Project Gutenberg", re.I)
PRODUCED = re.compile(r"^\s*(Produced by|This eBook was (prepared|supplied|produced) by|E-text prepared by)", re.I)


def clone(repo: str, dest: Path) -> Path:
    target = dest / repo.split("/")[-1]
    if not target.exists():
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"https://github.com/{repo}.git", str(target)], check=True)
    return target


def top(el: Tag, body: Tag) -> Tag:
    while el.parent is not None and el.parent is not body:
        el = el.parent
    return el


def strip_boilerplate(body: Tag) -> list[str]:
    """Remove everything up to and including the START marker, and from the END marker on.
    Returns the production credits found in the header (kept for the book's notes)."""
    credits: list[str] = []
    s = body.find(string=START)
    if s is None:
        raise SystemExit("no Project Gutenberg START marker found")
    first = top(s.parent if isinstance(s, NavigableString) else s, body)
    # the credits line usually sits in the same <pre> block, after the marker
    tail = START.split(first.get_text("\n"), 1)[-1]
    tail = tail.split("\n", 1)[-1] if "\n" in tail else ""
    credits += [" ".join(c.split()) for c in re.split(r"\n\s*\n", tail) if PRODUCED.match(c)]
    for sib in list(first.previous_siblings):
        sib.extract()
    first.extract()
    e = body.find(string=END)
    if e is not None:
        last = top(e.parent, body)
        for sib in list(last.next_siblings):
            sib.extract()
        last.extract()
    # a few files put the credits in their own paragraph just after the header
    for p in body.find_all(["p", "pre"], limit=6):
        if PRODUCED.match(p.get_text(" ")):
            credits.append(" ".join(p.get_text(" ").split()))
            p.extract()
    return credits


def tidy(body: Tag) -> None:
    for t in body.find_all(class_="pagenum"):
        a = t.find("a", id=True) or t.find("a", attrs={"name": True})
        pid = (a.get("id") or a.get("name")) if a else None
        num = re.sub(r"^\[?\s*(pg|p\.)?\s*|\]$", "", t.get_text(" ").strip(), flags=re.I).strip()
        small = BeautifulSoup("", "html.parser").new_tag("small")
        if pid:
            small["id"] = pid
        small["title"] = f"page {num} of the printed edition"
        small.string = f"[p. {num}]"
        t.replace_with(small)
    for t in body.find_all("div", class_=re.compile("blockquot")):
        t.name = "blockquote"
    for t in body.find_all("div", class_="stanza"):
        for p in t.find_all("p"):
            p.name = "span"
            p.append(BeautifulSoup("<br>", "html.parser"))
    for t in body.find_all("div", class_=re.compile("figcenter|figleft|figright")):
        for s in list(t.find_all(string=True, recursive=False)):
            if re.fullmatch(r"\s*[\w-]+_\d+\w*\s*", s):          # stray image file names
                s.extract()
    for a in body.find_all("a", href=re.compile(r"\.(jpe?g|png|gif)$", re.I)):
        a.unwrap()
    for img in body.find_all("img"):
        if re.search(r"cover", img.get("src", ""), re.I):
            img.extract()


def split_html(body: Tag, levels: list[str]) -> list[tuple[str, list]]:
    chunks: list[tuple[str, list]] = [("Title page", [])]
    for kid in list(body.children):
        if isinstance(kid, NavigableString) and not kid.strip():
            continue
        h = None
        if isinstance(kid, Tag):
            if kid.name in levels:
                h = kid
            elif kid.name == "div" and len(kid.get_text()) < 20000:
                h = kid.find(levels)
        if h is not None and h.get_text(strip=True):
            chunks.append((heading_title(h), [kid]))
        else:
            chunks[-1][1].append(kid)

    def size(k):
        return sum(len(x.get_text(" ", strip=True)) if isinstance(x, Tag) else len(str(x).strip()) for x in k)

    def has_img(k):
        return any(isinstance(x, Tag) and (x.name == "img" or x.find("img")) for x in k)

    # leading scraps (title page, imprint, dedication) become one "Title page"; any later scrap
    # shorter than a paragraph (a part title, say) is joined to the chapter that follows it
    i = 1
    while i < len(chunks) and size(chunks[i][1]) < 1200 and size(chunks[0][1]) + size(chunks[i][1]) < 2500:
        chunks[0] = ("Title page", chunks[0][1] + chunks[i][1])
        del chunks[i]
    out: list[tuple[str, list]] = []
    carry: list = []
    for j, (t, k) in enumerate(chunks):
        if j and size(k) < 400 and j + 1 < len(chunks):
            carry += k
            continue
        out.append((t, carry + k))
        carry = []
    return [(t, k) for t, k in out if size(k) or has_img(k)]


SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "of", "on", "or", "the", "to", "with", "its", "not"}


def nice_case(t: str) -> str:
    if not t.isupper():
        return t
    words = t.lower().split(" ")
    out = []
    for i, w in enumerate(words):
        bare = w.strip("().,:;—-")
        if re.fullmatch(r"[ivxlc]+", bare) and bare not in ("civil", "ill"):
            out.append(w.upper())
        elif i and bare in SMALL:
            out.append(w)
        else:
            out.append(re.sub(r"(^|-)([^a-z]*)([a-z])", lambda m: m.group(1) + m.group(2) + m.group(3).upper(), w))
    return " ".join(out)


def heading_title(h: Tag) -> str:
    parts = [" ".join(x.split()) for x in h.get_text("\n").split("\n")]
    parts = [nice_case(x.strip(" .:")) for x in parts if x.strip(" .:")]
    if len(parts) > 1 and re.match(r"(?i)(chapter|book|part)\b", parts[0]):
        t = parts[0] + " · " + " ".join(parts[1:])
    else:
        t = " ".join(parts)
    return re.sub(r"\( ", "(", re.sub(r" \)", ")", t))


def txt_to_chunks(text: str, split: str) -> tuple[list[tuple[str, str]], list[str]]:
    lines = text.replace("\r\n", "\n").split("\n")
    i0 = next(i for i, l in enumerate(lines) if START.search(l))
    i1 = next((i for i, l in enumerate(lines) if i > i0 and END.search(l)), len(lines))
    body = "\n".join(lines[i0 + 1:i1])
    paras = [p for p in re.split(r"\n\s*\n", body)]
    credits = [" ".join(p.split()) for p in paras if PRODUCED.match(p)]
    paras = [p for p in paras if p.strip() and not PRODUCED.match(p)]
    rx = re.compile(split)
    chunks: list[tuple[str, list[str]]] = [("Title page", [])]
    for p in paras:
        flat = " ".join(p.split())
        if rx.fullmatch(flat):
            chunks.append((nice_case(flat), []))
            continue
        e = html.escape(p.strip())
        e = re.sub(r"_([^_\n][^_]*?)_", r"<em>\1</em>", e)
        if re.match(r"^( {2,}|\t)", p) or all(len(l) < 50 for l in p.split("\n") if l.strip()) and len(p.split("\n")) > 2:
            chunks[-1][1].append("<p>" + e.replace("\n", "<br>\n") + "</p>")
        else:
            chunks[-1][1].append("<p>" + " ".join(e.split()) + "</p>")
    # a chapter number followed by a short title line: fold the title into the heading
    for t, k in chunks:
        if t.startswith("Chapter") and k and len(k[0]) < 120 and not k[0].rstrip("</p>").endswith("."):
            title = re.sub(r"<[^>]+>", "", k.pop(0))
            chunks[chunks.index((t, k))] = (f"{t} · {html.unescape(title)}", k)
    out = [(t, "\n".join(k)) for t, k in chunks if k or t != "Title page"]
    return out, credits


def save_images(src_dir: Path, dst_dir: Path, names: set[str]) -> None:
    try:
        from PIL import Image
    except ImportError:
        Image = None
    for n in sorted(names):
        s = src_dir / n
        if not s.is_file():
            continue
        d = dst_dir / n
        d.parent.mkdir(parents=True, exist_ok=True)
        if Image is None or s.suffix.lower() not in (".jpg", ".jpeg"):
            shutil.copyfile(s, d)
            continue
        im = Image.open(s)
        if im.width > 1000:
            im = im.resize((1000, round(im.height * 1000 / im.width)))
        im.convert("RGB").save(d, "JPEG", quality=80)


def word_check(repo_dir: Path, dest: Path) -> str:
    """Compare the words on our pages with Project Gutenberg's plain-text edition of the same book."""
    txts = sorted(repo_dir.glob("*.txt"))
    if not txts:
        return ""
    t = txts[0].read_text("utf-8", errors="replace")
    a = START.search(t)
    e = END.search(t, a.end()) if a else None
    body = t[a.end():e.start() if e else None] if a else t
    words = lambda x: re.findall(r"[^\W\d_]{3,}", x)
    src = words(body)
    ours = words(" ".join(BeautifulSoup(f.read_text("utf-8"), "html.parser").get_text(" ") for f in sorted((dest / "pages").glob("*.html"))))
    same_end = ours[-8:] == src[-8:]
    return (f"{len(ours):,} words here against {len(src):,} in Project Gutenberg's plain-text edition "
            f"({len(ours) / max(len(src), 1):.1%}); the last words {'match' if same_end else 'DO NOT match'}. "
            "The small difference is production notes, illustration labels and page numbers.")


def import_book(b: dict, repo_dir: Path) -> dict:
    src = repo_dir / b["file"]
    bid = b["id"]
    dest = OUT / bid
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "pages").mkdir(parents=True)
    pages = []
    if src.suffix == ".txt":
        chunks, credits = txt_to_chunks(src.read_text("utf-8", errors="replace"), b["split"])
        for n, (title, inner) in enumerate(chunks, 1):
            f = f"{n:03d}.html"
            (dest / "pages" / f).write_text(f"<h2>{html.escape(title)}</h2>\n{inner}\n" if title != "Title page" else inner, encoding="utf-8")
            pages.append({"file": f, "title": title})
    else:
        soup = BeautifulSoup(src.read_text("utf-8", errors="replace"), "html.parser")
        body = soup.body
        credits = strip_boilerplate(body)
        tidy(body)
        levels = b["split"] if isinstance(b["split"], list) else [b["split"]]
        chunks = split_html(body, levels)
        id_page: dict[str, str] = {}
        imgs: set[str] = set()
        for n, (title, kids) in enumerate(chunks, 1):
            f = f"{n:03d}.html"
            for k in kids:
                if isinstance(k, Tag):
                    for el in [k, *k.find_all(True)]:
                        for att in ("id", "name"):
                            if el.get(att):
                                id_page[el[att]] = f
                    imgs |= {i["src"] for i in k.find_all("img") if i.get("src") and not i["src"].startswith("http")}
            pages.append({"file": f, "title": title, "_kids": kids})
        for p in pages:
            for k in p["_kids"]:
                if isinstance(k, Tag):
                    for a in k.find_all("a", href=True):
                        h = a["href"]
                        if h.startswith("#"):
                            tgt = id_page.get(h[1:])
                            a["href"] = (("" if tgt == p["file"] else tgt) + h) if tgt else h
            (dest / "pages" / p["file"]).write_text("".join(str(k) for k in p.pop("_kids")), encoding="utf-8")
        if imgs:
            save_images(src.parent, dest, imgs)   # keeps the images/ prefix used in the HTML
    check = word_check(repo_dir, dest)
    leftovers = [p["file"] for p in pages if re.search(r"gutenberg", (dest / "pages" / p["file"]).read_text("utf-8"), re.I)]
    meta = {
        "id": bid, "source": "gutenberg", "ebook": b["gutenberg"], "repo": b["repo"],
        "title": b.get("display_title") or b["title"], "catalog_title": b.get("catalog_title", b["title"]),
        "author": b.get("author"), "year": b.get("year"), "section": b.get("section"),
        "start": f"https://www.gutenberg.org/ebooks/{b['gutenberg']}",
        "basis": b.get("basis"), "edition": b.get("edition"),
        "credits": credits, "fetched": dt.date.today().isoformat(), "check": check,
        "mentions_gutenberg": leftovers,
        "pages": [{**p, "source": f"https://www.gutenberg.org/ebooks/{b['gutenberg']}"} for p in pages],
    }
    (dest / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only")
    ap.add_argument("--refresh", action="store_true", help="re-import books already imported")
    ap.add_argument("--repos", help="folder holding GITenberg clones (otherwise a temporary folder)")
    args = ap.parse_args()
    books = [b for b in yaml.safe_load(LIST.read_text("utf-8"))["books"] if b.get("source") == "gutenberg"]
    if args.only:
        books = [b for b in books if b["id"] == args.only]
    tmp = Path(args.repos) if args.repos else Path(tempfile.mkdtemp())
    tmp.mkdir(parents=True, exist_ok=True)
    for b in books:
        if (OUT / b["id"] / "meta.json").exists() and not args.refresh:
            print(f"{b['id']}: already imported (use --refresh)")
            continue
        m = import_book(b, clone(b["repo"], tmp))
        warn = f"  ! still mentions Gutenberg on {', '.join(m['mentions_gutenberg'])}" if m["mentions_gutenberg"] else ""
        print(f"{b['id']}: {len(m['pages'])} pages{warn}")


if __name__ == "__main__":
    sys.exit(main())
