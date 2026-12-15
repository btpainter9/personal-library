"""ISBN handling, Amazon links, and metadata lookup (Open Library, then Google Books)."""
import json, os, re, ssl, threading, time
import urllib.error, urllib.parse, urllib.request

USER_AGENT = "PersonalLibrary/0.1 (%s)" % os.environ.get("LIBRARY_CONTACT", "personal use")
COVER_HOSTS = {"covers.openlibrary.org", "books.google.com", "books.googleusercontent.com"}


class LookupFailed(Exception):
    """A metadata service could not be reached (different from 'book not found')."""


def clean_isbn(text):
    """Return the ISBN-13 for a valid ISBN-10 or ISBN-13, otherwise None."""
    s = re.sub(r"[\s-]", "", text or "").upper()
    if re.fullmatch(r"\d{9}[\dX]", s):
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(s))
        if total % 11:
            return None
        core = "978" + s[:9]
        return core + str((10 - sum(int(c) * (1, 3)[i % 2] for i, c in enumerate(core))) % 10)
    if re.fullmatch(r"97[89]\d{10}", s):
        if sum(int(c) * (1, 3)[i % 2] for i, c in enumerate(s)) % 10 == 0:
            return s
    return None


# ---------- Amazon links ----------

AMAZON_HOST = re.compile(r"(^|\.)(amazon\.(com|ca|co\.uk|de|fr|it|es|in|co\.jp|com\.au|com\.mx|com\.br|nl|se|pl)|amzn\.to|amzn\.com|amzn\.eu|a\.co)$")


def is_amazon(url):
    return bool(AMAZON_HOST.search((urllib.parse.urlparse(url).hostname or "").lower()))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def expand_short_link(url):
    """Read where a.co / amzn.to links point, without downloading Amazon's pages."""
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_ssl_context()))
    for _ in range(4):
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if host not in ("a.co", "amzn.to", "amzn.eu", "amzn.com"):
            return url
        try:
            opener.open(urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT}), timeout=10)
            return url
        except urllib.error.HTTPError as e:
            target = e.headers.get("Location")
            if not target or not is_amazon(urllib.parse.urljoin(url, target)):
                return url
            url = urllib.parse.urljoin(url, target)
        except OSError:
            raise LookupFailed("Couldn't open that short link. Paste the full amazon.com address instead.")
    return url


def parse_amazon(url):
    """Return (isbn13 or None, title guess from the address or '')."""
    path = urllib.parse.unquote(urllib.parse.urlparse(url).path)
    m = re.search(r"/(?:dp|gp/product|gp/aw/d|ASIN)/([A-Za-z0-9]{10})(?=/|$)", path)
    isbn = clean_isbn(m.group(1)) if m else None
    title = ""
    slug = re.match(r"/([^/]+)/dp/", path)
    if slug:
        words = slug.group(1).split("-")
        noise = {"ebook", "paperback", "hardcover", "audiobook"}
        title = " ".join(w for w in words if w.lower() not in noise)
    return isbn, title


# ---------- Genres ----------

GENRES = [
    ("Science Fiction", r"science fiction|dystopi|space opera"),
    ("Fantasy", r"\bfantasy\b|wizards|dragons"),
    ("Mystery & Thriller", r"mystery|thriller|detective|suspense|crime fiction"),
    ("Romance", r"\bromance\b|love stories"),
    ("Horror", r"horror|ghost stories"),
    ("Historical Fiction", r"historical fiction|fiction, historical"),
    ("Biography & Memoir", r"biograph|memoir"),
    ("History", r"^history|, history|\bworld history\b"),
    ("Science", r"^science$|physics|biology|astronomy|mathematics|popular science"),
    ("Self-Help", r"self-help|self help|personal growth|success"),
    ("Business", r"business|economics|management|entrepreneur"),
    ("Young Adult", r"young adult"),
    ("Children's", r"juvenile|children's"),
    ("Poetry", r"\bpoetry\b|\bpoems\b"),
    ("Cooking", r"cooking|cookbook|recipes"),
]


def guess_genres(subjects):
    found = []
    for name, pattern in GENRES:
        hits = sum(1 for s in subjects if re.search(pattern, s, re.I))
        if hits:
            found.append((hits, name))
    return [name for _, name in sorted(found, key=lambda x: -x[0])[:3]]


# ---------- Metadata services ----------

def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


_pace = threading.Lock()
_last_open_library = [0.0]
_google_paused_until = [0.0]


def _wait_turn(host):
    """Open Library asks unidentified apps to make at most one request a second."""
    if host == "openlibrary.org":
        with _pace:
            time.sleep(max(0, _last_open_library[0] + 1.05 - time.time()))
            _last_open_library[0] = time.time()


def fetch_json(url):
    host = urllib.parse.urlparse(url).hostname
    google = host == "www.googleapis.com"
    if google and time.time() < _google_paused_until[0]:
        raise LookupFailed("Google Books is refusing requests for now")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in (1, 2):
        try:
            _wait_turn(host)
            with urllib.request.urlopen(request, timeout=12, context=_ssl_context()) as r:
                return json.load(r)
        except (OSError, ValueError) as e:
            if google and getattr(e, "code", None) in (403, 429):
                _google_paused_until[0] = time.time() + 600
                raise LookupFailed("Google Books is refusing requests (%s)" % e)
            if attempt == 2:
                raise LookupFailed("%s didn't answer (%s)" % (host, e))
            time.sleep(1.2)


def _book(isbn="", title="", authors="", publisher="", published="", pages=None,
          description="", cover_url="", subjects=(), source=""):
    return {"isbn": isbn, "title": title, "authors": authors, "publisher": publisher,
            "published": published, "pages": pages, "description": description,
            "cover_url": cover_url, "genres": guess_genres(list(subjects)), "source": source}


def _names(items):
    return ", ".join(i.get("name", "") for i in items or [] if i.get("name"))


def from_open_library(isbn):
    key = "ISBN:" + isbn
    data = fetch_json("https://openlibrary.org/api/books?bibkeys=%s&format=json&jscmd=data" % key).get(key)
    if not data or not data.get("title"):
        return None
    title = data["title"] + (": " + data["subtitle"] if data.get("subtitle") else "")
    cover = data.get("cover") or {}
    return _book(isbn, title, _names(data.get("authors")), _names(data.get("publishers")),
                 data.get("publish_date", ""), data.get("number_of_pages"), "",
                 cover.get("large") or cover.get("medium") or "",
                 [s.get("name", "") for s in data.get("subjects", [])], "Open Library")


def _google(query, limit):
    params = {"q": query, "maxResults": limit}
    if os.environ.get("GOOGLE_BOOKS_KEY"):
        params["key"] = os.environ["GOOGLE_BOOKS_KEY"]
    data = fetch_json("https://www.googleapis.com/books/v1/volumes?" + urllib.parse.urlencode(params))
    out = []
    for item in data.get("items", []):
        v = item.get("volumeInfo", {})
        ids = [clean_isbn(i.get("identifier", "")) for i in v.get("industryIdentifiers", [])
               if i.get("type", "").startswith("ISBN")]
        images = v.get("imageLinks") or {}
        cover = (images.get("thumbnail") or "").replace("http://", "https://")
        title = v.get("title", "") + (": " + v["subtitle"] if v.get("subtitle") else "")
        out.append(_book(next((i for i in ids if i), ""), title, ", ".join(v.get("authors", [])),
                         v.get("publisher", ""), v.get("publishedDate", ""), v.get("pageCount"),
                         v.get("description", ""), cover, v.get("categories", []), "Google Books"))
    return out


def lookup_isbn(isbn):
    """Open Library first; Google Books fills gaps or covers misses."""
    errors, primary, backup = [], None, None
    try:
        primary = from_open_library(isbn)
    except LookupFailed as e:
        errors.append(str(e))
    if not primary or not (primary["cover_url"] and primary["description"] and primary["genres"]):
        try:
            results = _google("isbn:" + isbn, 1)
            backup = results[0] if results else None
        except LookupFailed as e:
            errors.append(str(e))
    if primary and backup:
        for field, value in backup.items():
            if field != "source" and not primary[field]:
                primary[field] = value
    book = primary or backup
    if book:
        book["isbn"] = isbn
        book["incomplete"] = bool(errors)
    return book


def search(query):
    errors = []
    try:
        params = urllib.parse.urlencode({
            "q": query, "limit": 6,
            "fields": "title,author_name,first_publish_year,cover_i,isbn,subject,number_of_pages_median"})
        docs = fetch_json("https://openlibrary.org/search.json?" + params).get("docs", [])
        found = []
        for d in docs:
            isbn = next((c for c in map(clean_isbn, d.get("isbn", [])) if c), "")
            cover = "https://covers.openlibrary.org/b/id/%s-L.jpg" % d["cover_i"] if d.get("cover_i") else ""
            found.append(_book(isbn, d.get("title", ""), ", ".join(d.get("author_name", [])), "",
                               str(d.get("first_publish_year", "")), d.get("number_of_pages_median"),
                               "", cover, d.get("subject", []), "Open Library"))
        if found:
            return found
    except LookupFailed as e:
        errors.append(str(e))
    try:
        return _google(query, 6)
    except LookupFailed as e:
        errors.append(str(e))
    if len(errors) == 2:
        raise LookupFailed("; ".join(errors))
    return []


def resolve(text):
    """Turn an Amazon link, ISBN or title into {'matches': [...], 'note': str}."""
    text = (text or "").strip()
    if not text:
        return {"matches": [], "note": "Paste a link, ISBN or title first."}
    link = re.search(r"(https?://\S+|(?:www\.)?(?:amazon\.[a-z.]+|a\.co|amzn\.to)/\S+)", text)
    if link:
        url = link.group(1)
        url = url if url.startswith("http") else "https://" + url
        if not is_amazon(url):
            return {"matches": [], "note": "Only Amazon links are supported. Try the ISBN or title."}
        isbn, title = parse_amazon(expand_short_link(url))
        if isbn:
            book = lookup_isbn(isbn)
            if book:
                return {"matches": [book], "note": ""}
        if title:
            return {"matches": search(title),
                    "note": "That link has no usable ISBN (common for Kindle and audiobooks). "
                            "Pick the right book from this title search."}
        return {"matches": [], "note": "Couldn't identify a book from that link. Type the title instead."}
    isbn = clean_isbn(text)
    if isbn:
        book = lookup_isbn(isbn)
        note = "" if book else "No record for ISBN %s. Search by title, or add it by hand." % isbn
        return {"matches": [book] if book else [], "note": note, "isbn": isbn}
    matches = search(text)
    return {"matches": matches, "note": "" if matches else "No matches. You can add it by hand."}
