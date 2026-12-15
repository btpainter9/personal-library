"""Book reviews: one Markdown file per book. The file is the source of truth."""
import glob, hashlib, json, os, re, tempfile, time, unicodedata
from pathlib import Path

from markdown_it import MarkdownIt
from dotenv import load_dotenv

load_dotenv()

FOLDER = Path(os.environ.get("LIBRARY_REVIEWS", "/Users/btpainter/Documents/code_projects/personal-library/libraryReviews"))
# html=False: raw HTML is shown as text, so a review can't run scripts in the app.
MARKDOWN = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable(["table", "strikethrough"])
FRONT = re.compile(r"\A---[ \t]*\n.*?\n---[ \t]*\n\n?", re.S)


class Conflict(Exception):
    pass


def render(text):
    out = MARKDOWN.render(text)
    return re.sub(r"(<li>(?:\s*<p>)?)\[([ xX])\] ",
                  lambda m: m[1] + ("☐ " if m[2] == " " else "☑ "), out)


def _norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _sanitize_prefix(book):
    name = " - ".join(x for x in (book.get("title"), (book.get("authors") or "").split(",")[0]) if x)
    name = " ".join(re.sub(r'[\\/:*?"<>|#[\]\x00-\x1f]', " ", name).split()).lstrip(".")
    return name.encode()[:150].decode(errors="ignore")


def _frontmatter_meta(path):
    try:
        raw = _raw(path)
    except OSError:
        return {}
    m = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*\n", raw, re.S)
    if not m:
        return {}
    meta = {}
    for line in m.group(1).splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        try:
            meta[k] = json.loads(v)
        except Exception:
            meta[k] = v.strip('"\'')
    return meta


def find(book):
    """The book's review file, or None. Reconnects by review_file, ISBN, filename, or frontmatter."""
    if not FOLDER.is_dir():
        return None

    # 1. Exact review_file stored on the book record (case-insensitive fallback)
    if book.get("review_file"):
        direct = FOLDER / book["review_file"]
        if direct.is_file():
            return direct
        target_lower = book["review_file"].lower()
        for p in FOLDER.glob("*.md"):
            if p.name.lower() == target_lower:
                return p

    # 2. Match by ISBN in filename *(ISBN).md or in YAML frontmatter
    isbn = (book.get("isbn") or "").strip()
    if isbn:
        matches = sorted(FOLDER.glob("*(%s).md" % glob.escape(isbn)))
        if matches:
            return matches[0]
        clean_target = re.sub(r"[\s-]", "", isbn).upper()
        for p in sorted(FOLDER.glob("*.md")):
            if "(%s)" % clean_target in p.name.upper():
                return p
            meta = _frontmatter_meta(p)
            meta_isbn = re.sub(r"[\s-]", "", str(meta.get("isbn", ""))).upper()
            if meta_isbn and meta_isbn == clean_target:
                return p

    # 3. Match by sanitized "Title - Author" prefix or normalized title/author in frontmatter/filename
    prefix = _sanitize_prefix(book)
    if prefix:
        exact = FOLDER / (prefix + ".md")
        if exact.is_file():
            return exact
        pref_matches = sorted(FOLDER.glob("%s*.md" % glob.escape(prefix)))
        if pref_matches:
            return pref_matches[0]

    want_title = _norm(book.get("title"))
    want_author = _norm((book.get("authors") or "").split(",")[0])
    if want_title:
        for p in sorted(FOLDER.glob("*.md")):
            meta = _frontmatter_meta(p)
            m_title = _norm(str(meta.get("title", "")))
            m_author = _norm(str(meta.get("author", "")).split(",")[0])
            if m_title and m_title == want_title and (not want_author or not m_author or m_author == want_author):
                return p
            stem_norm = _norm(re.sub(r"\([^)]*\)$", "", p.stem))
            if stem_norm == want_title or (want_author and stem_norm == f"{want_title} {want_author}"):
                return p

    return None


def _new_path(book):
    name = _sanitize_prefix(book) or "Review"
    if book.get("isbn"):
        name += " (%s)" % book["isbn"]
    path, n = FOLDER / (name + ".md"), 2
    while path.exists():
        path, n = FOLDER / ("%s %d.md" % (name, n)), n + 1
    return path


def _raw(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def _version(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path else ""


def read(book):
    path = find(book)
    text = FRONT.sub("", _raw(path), count=1) if path else ""
    return {"text": text, "html": render(text), "version": _version(path),
            "path": str(path or ""), "folder": str(FOLDER)}


def _write(path, book, text):
    head = {"title": book["title"], "author": book["authors"] or "", "isbn": book["isbn"] or "",
            "rating": book["rating"], "updated": time.strftime("%Y-%m-%d")}
    front = "".join("%s: %s\n" % (k, json.dumps(v, ensure_ascii=False)) for k, v in head.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write("---\n%s---\n\n%s\n" % (front, text))
    os.replace(temp, path)


def save(book, text, version):
    """Save and return the file name. Refuses to overwrite edits made outside the app."""
    text = text.replace("\r\n", "\n").rstrip()
    if not text.strip():
        raise ValueError("The review is empty")
    path = find(book)
    if _version(path) != version:
        raise Conflict("This review changed outside this window. Copy your text, close, and reopen it.")
    path = path or _new_path(book)
    _write(path, book, text)
    return path.name


def update_rating(book):
    path = find(book)
    if path:
        _write(path, book, FRONT.sub("", _raw(path), count=1).rstrip())
