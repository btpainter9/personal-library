#!/usr/bin/env python3
"""Personal Library: a local web app. Run it, then open http://localhost:8000"""
import io, json, os, re, secrets, socket, sqlite3, sys, urllib.parse, urllib.request, webbrowser
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from dotenv import load_dotenv

import books
import reviews

load_dotenv()

HERE = Path(__file__).resolve().parent
DEFAULT_DATA = (Path.home() / "Library/Application Support/PersonalLibrary"
                if sys.platform == "darwin" else Path.home() / ".personal-library")
DATA = Path(os.environ.get("LIBRARY_DATA", DEFAULT_DATA))
COVERS = DATA / "covers"
PORT = int(os.environ.get("LIBRARY_PORT", "8000"))
STATUSES = ["Read", "Want to Read", "Currently Reading"]  # a book has at most one
RENAMED = {"Want to Read": "Want to read", "Currently Reading": "Reading"}
FIELDS = ["isbn", "title", "authors", "publisher", "published", "pages", "description"]


@contextmanager
def db():
    con = sqlite3.connect(str(DATA / "library.db"), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    COVERS.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS books(
                id INTEGER PRIMARY KEY, isbn TEXT UNIQUE, title TEXT NOT NULL, authors TEXT,
                publisher TEXT, published TEXT, pages INTEGER, description TEXT, cover TEXT,
                rating INTEGER DEFAULT 0, notes TEXT DEFAULT '', added TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS shelves(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, kind TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS book_shelves(
                book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
                shelf_id INTEGER REFERENCES shelves(id) ON DELETE CASCADE,
                PRIMARY KEY(book_id, shelf_id));
        """)
        if "review_file" not in [c["name"] for c in con.execute("PRAGMA table_info(books)")]:
            con.execute("ALTER TABLE books ADD COLUMN review_file TEXT")
        if "owned" not in [c["name"] for c in con.execute("PRAGMA table_info(books)")]:
            con.execute("ALTER TABLE books ADD COLUMN owned INTEGER NOT NULL DEFAULT 0")
        columns = [c["name"] for c in con.execute("PRAGMA table_info(books)")]
        for column, kind in (("date_read", "TEXT DEFAULT ''"), ("read_count", "INTEGER DEFAULT 0"),
                             ("goodreads_id", "TEXT"), ("lookup", "INTEGER")):
            if column not in columns:
                con.execute("ALTER TABLE books ADD COLUMN %s %s" % (column, kind))
        for name in STATUSES:
            add_status(con, name)


def add_status(con, name):
    """Create a core tag, upgrading older names and absorbing a same-named ordinary tag."""
    find = "SELECT id, kind FROM shelves WHERE name=?"
    core = None
    if name in RENAMED:
        core = con.execute(find + " AND kind='status'", (RENAMED[name],)).fetchone()
    same = con.execute(find, (name,)).fetchone()
    if same and same["kind"] != "status":
        if core is None:
            con.execute("UPDATE shelves SET kind='status', name=? WHERE id=?", (name, same["id"]))
            con.execute("DELETE FROM book_shelves WHERE shelf_id=? AND book_id IN (SELECT book_id FROM book_shelves "
                        "JOIN shelves ON id=shelf_id WHERE kind='status' AND id!=?)", (same["id"], same["id"]))
            return
        con.execute("INSERT OR IGNORE INTO book_shelves SELECT book_id, ? FROM book_shelves WHERE shelf_id=? "
                    "AND book_id NOT IN (SELECT book_id FROM book_shelves JOIN shelves ON id=shelf_id "
                    "WHERE kind='status')", (core["id"], same["id"]))
        con.execute("DELETE FROM shelves WHERE id=?", (same["id"],))
    if core:
        con.execute("UPDATE shelves SET name=? WHERE id=?", (name, core["id"]))
    else:
        con.execute("INSERT OR IGNORE INTO shelves(name,kind) VALUES(?, 'status')", (name,))
        con.execute("UPDATE shelves SET name=? WHERE name=?", (name, name))


def shelf_id(con, name, kind="custom"):
    name = " ".join(str(name).split())[:60]
    if not name:
        raise ValueError("Tag name is empty")
    if kind not in ("genre", "custom"):
        kind = "custom"
    con.execute("INSERT OR IGNORE INTO shelves(name,kind) VALUES(?,?)", (name, kind))
    return con.execute("SELECT id FROM shelves WHERE name=?", (name,)).fetchone()[0]


def set_shelves(con, book_id, ids):
    """Replace a book's shelves. A book has at most one reading status."""
    con.execute("DELETE FROM book_shelves WHERE book_id=?", (book_id,))
    have_status = False
    for sid in ids:
        row = con.execute("SELECT kind FROM shelves WHERE id=?", (int(sid),)).fetchone()
        if not row or (row["kind"] == "status" and have_status):
            continue
        have_status = have_status or row["kind"] == "status"
        con.execute("INSERT OR IGNORE INTO book_shelves VALUES(?,?)", (book_id, int(sid)))


def bulk_update_shelves(con, book_ids, add_ids, remove_ids):
    """Add and/or remove shelves across multiple books, preserving max one reading status per book."""
    clean_book_ids = [int(i) for i in book_ids]
    clean_add_ids = [int(i) for i in add_ids]
    clean_remove_ids = [int(i) for i in remove_ids]
    if not clean_book_ids:
        return

    shelf_kinds = {r["id"]: r["kind"] for r in con.execute("SELECT id, kind FROM shelves")}
    valid_add = [sid for sid in clean_add_ids if sid in shelf_kinds]
    valid_remove = [sid for sid in clean_remove_ids if sid in shelf_kinds]
    status_sids = [sid for sid, k in shelf_kinds.items() if k == "status"]

    # At most one status can be added in a bulk operation; last selected wins if multiple passed
    add_statuses = [sid for sid in valid_add if shelf_kinds[sid] == "status"]
    chosen_status = add_statuses[-1] if add_statuses else None
    non_status_adds = [sid for sid in valid_add if shelf_kinds[sid] != "status"]

    for book_id in clean_book_ids:
        if not con.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():
            continue
        for sid in valid_remove:
            con.execute("DELETE FROM book_shelves WHERE book_id=? AND shelf_id=?", (book_id, sid))
        if chosen_status is not None and status_sids:
            placeholders = ",".join("?" * len(status_sids))
            con.execute(f"DELETE FROM book_shelves WHERE book_id=? AND shelf_id IN ({placeholders})",
                        [book_id, *status_sids])
            con.execute("INSERT OR IGNORE INTO book_shelves VALUES(?,?)", (book_id, chosen_status))
        for sid in non_status_adds:
            con.execute("INSERT OR IGNORE INTO book_shelves VALUES(?,?)", (book_id, sid))


def save_cover(url, book_id):
    parts = urllib.parse.urlparse(url or "")
    if parts.scheme != "https" or parts.hostname not in books.COVER_HOSTS:
        return ""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": books.USER_AGENT})
        with urllib.request.urlopen(request, timeout=15, context=books._ssl_context()) as r:
            kind = r.headers.get_content_type()
            data = r.read(5_000_000)
    except OSError:
        return ""
    if not kind.startswith("image/") or len(data) < 1000:
        return ""
    name = "%d-%s.img" % (book_id, secrets.token_hex(4))
    (COVERS / name).write_bytes(data)
    return name


def add_book(payload):
    book = {k: payload.get(k) for k in FIELDS}
    book["title"] = (book["title"] or "").strip()
    if not book["title"]:
        raise ValueError("A title is required")
    book["isbn"] = books.clean_isbn(book["isbn"] or "")
    with db() as con:
        if book["isbn"]:
            old = con.execute("SELECT id FROM books WHERE isbn=?", (book["isbn"],)).fetchone()
            if old:
                return {"id": old[0], "duplicate": True}
        cur = con.execute("INSERT INTO books(%s) VALUES(%s)" % (",".join(FIELDS), ",".join("?" * len(FIELDS))),
                          [book[k] for k in FIELDS])
        book_id = cur.lastrowid
        con.execute("UPDATE books SET owned=? WHERE id=?", (int(bool(payload.get("owned"))), book_id))
        ids = [int(i) for i in payload.get("shelf_ids", [])]
        ids += [shelf_id(con, g, "genre") for g in payload.get("genres", [])]
        set_shelves(con, book_id, ids)
    cover = save_cover(payload.get("cover_url"), book_id)
    if cover:
        with db() as con:
            con.execute("UPDATE books SET cover=? WHERE id=?", (cover, book_id))
    return {"id": book_id, "duplicate": False}


def state():
    with db() as con:
        shelves = [dict(r) for r in con.execute(
            "SELECT s.*, COUNT(b.book_id) AS count FROM shelves s LEFT JOIN book_shelves b "
            "ON b.shelf_id=s.id GROUP BY s.id ORDER BY s.name COLLATE NOCASE")]
        shelves.sort(key=lambda s: STATUSES.index(s["name"]) if s["kind"] == "status" else len(STATUSES))
        links = {}
        for r in con.execute("SELECT * FROM book_shelves"):
            links.setdefault(r["book_id"], []).append(r["shelf_id"])
        rows = [dict(r, shelf_ids=links.get(r["id"], []))
                for r in con.execute("SELECT * FROM books ORDER BY substr(added,1,10) DESC, id DESC")]
        for row in rows:
            found_path = reviews.find(row)
            row["has_review"] = found_path is not None
            if found_path and row.get("review_file") != found_path.name:
                con.execute("UPDATE books SET review_file=? WHERE id=?", (found_path.name, row["id"]))
                row["review_file"] = found_path.name
    return {"shelves": shelves, "books": rows}


def get_book(book_id):
    with db() as con:
        row = con.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        return dict(row) if row else None


def decode_barcode(image_bytes):
    """Return the ISBN-13 found in a photo, or None."""
    import cv2
    import numpy as np
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError("That file isn't a readable photo")
    detector = cv2.barcode.BarcodeDetector()
    h, w = img.shape
    crops = [img, img[h // 4: 3 * h // 4, w // 6: 5 * w // 6]]
    for share in (0.2, 0.5, 1.0):
        x, y = int(w * share), int(h * share)
        crops.append(cv2.copyMakeBorder(img, y, y, x, x, cv2.BORDER_CONSTANT, value=200))
    for crop in crops:
        for width in (1200, 800, 1800, 500):
            scale = width / crop.shape[1]
            small = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            for candidate in (small, cv2.rotate(small, cv2.ROTATE_90_CLOCKWISE)):
                padded = cv2.copyMakeBorder(candidate, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
                result = detector.detectAndDecode(padded)
                texts = result[0] if isinstance(result[0], (list, tuple)) else [result[0]]
                for text in texts:
                    isbn = books.clean_isbn(text) if len(text) == 13 else None
                    if isbn:
                        return isbn
    return None


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def phone_key():
    path = DATA / "phone-key.txt"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(12))
        path.chmod(0o600)
    return path.read_text().strip()


def phone_url():
    ip = lan_ip()
    return "http://%s:%d/scan?key=%s" % (ip, PORT, phone_key()) if ip else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, kind="application/json", headers=()):
        if kind == "application/json":
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def allowed(self, query):
        host = self.headers.get("Host", "").rsplit(":", 1)[0].lower()
        if not (host == "localhost" or host.endswith(".local") or re.fullmatch(r"[\d.]+", host)):
            return False
        if self.is_local():
            return True
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        given = query.get("key", [None])[0] or (cookie["key"].value if "key" in cookie else "")
        return secrets.compare_digest(given.encode(), phone_key().encode())

    def handle_any(self, method):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        if not self.allowed(query):
            return self.send(403, {"error": "Scan the QR code on your Mac to connect this phone."})
        if method != "GET" and self.headers.get("X-Library") != "1":
            return self.send(403, {"error": "Missing app header"})
        try:
            self.route(method, url.path, query)
        except books.LookupFailed as e:
            self.send(502, {"error": "Book lookup failed: %s. Try again in a minute." % e})
        except (ValueError, TypeError, KeyError) as e:
            self.send(400, {"error": str(e)})
        except reviews.Conflict as e:
            self.send(409, {"error": str(e)})
        except OSError as e:
            self.send(500, {"error": "Couldn't read or write a file: %s" % e})
        except sqlite3.IntegrityError:
            self.send(400, {"error": "That name or ISBN is already in use"})

    def body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length > 15_000_000:
            raise ValueError("Upload is too large")
        return self.rfile.read(length)

    def route(self, method, path, query):
        item = re.fullmatch(r"/api/(books|shelves)/(\d+)", path)
        review = re.fullmatch(r"/api/books/(\d+)/review", path)
        if review:
            book = get_book(int(review[1]))
            if not book:
                return self.send(404, {"error": "Book not found"})
            if method == "GET":
                return self.send(200, reviews.read(book))
            if method == "POST":
                data = json.loads(self.body())
                name = reviews.save(book, str(data["text"]), str(data["version"]))
                with db() as con:
                    con.execute("UPDATE books SET review_file=? WHERE id=?", (name, book["id"]))
                return self.send(200, reviews.read(dict(book, review_file=name)))
        if method == "POST" and path == "/api/preview":
            return self.send(200, {"html": reviews.render(str(json.loads(self.body())["text"]))})
        if method == "GET" and path in ("/", "/scan"):
            page = "index.html" if path == "/" else "scan.html"
            headers = [("Cache-Control", "no-store")]
            if "key" in query:
                headers.append(("Set-Cookie", "key=%s; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict" % phone_key()))
            return self.send(200, (HERE / "static" / page).read_bytes(), "text/html; charset=utf-8", headers)
        if method == "GET" and path in ("/style.css", "/common.js", "/review.js"):
            kind = "text/css" if path.endswith("css") else "text/javascript"
            return self.send(200, (HERE / "static" / path[1:]).read_bytes(), kind)
        if method == "GET" and path.startswith("/covers/"):
            name = path.rsplit("/", 1)[1]
            if re.fullmatch(r"\d+-[0-9a-f]+\.img", name) and (COVERS / name).exists():
                return self.send(200, (COVERS / name).read_bytes(), "image/jpeg")
        if method == "GET" and path == "/api/state":
            return self.send(200, state())
        if method == "GET" and path == "/api/phone" and self.is_local():
            return self.send(200, {"url": phone_url()})
        if method == "GET" and path == "/qr.png" and self.is_local() and phone_url():
            import cv2
            code = cv2.QRCodeEncoder.create().encode(phone_url())
            code = cv2.copyMakeBorder(code, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
            code = cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
            return self.send(200, cv2.imencode(".png", code)[1].tobytes(), "image/png")
        if method == "POST" and path == "/api/lookup":
            return self.send(200, books.resolve(json.loads(self.body())["text"]))
        if method == "POST" and path == "/api/scan":
            isbn = decode_barcode(self.body())
            if not isbn:
                return self.send(200, {"matches": [], "note": "No ISBN barcode found. Fill the frame with the barcode, "
                                        "avoid glare, and try again, or type the number under the bars."})
            return self.send(200, books.resolve(isbn))
        if method == "POST" and path == "/api/books":
            return self.send(200, add_book(json.loads(self.body())))
        if method == "POST" and path == "/api/books/bulk-tags":
            data = json.loads(self.body())
            with db() as con:
                bulk_update_shelves(
                    con,
                    data.get("book_ids", []),
                    data.get("add_shelf_ids", []),
                    data.get("remove_shelf_ids", []),
                )
            return self.send(200, {"ok": True})
        if method == "POST" and path == "/api/shelves":
            data = json.loads(self.body())
            with db() as con:
                return self.send(200, {"id": shelf_id(con, data["name"], data.get("kind", "custom"))})
        if method == "PATCH" and item and item[1] == "shelves":
            data = json.loads(self.body())
            name = " ".join(str(data["name"]).split())[:60]
            if not name:
                raise ValueError("Tag name is empty")
            with db() as con:
                if "kind" in data and data["kind"] in ("genre", "custom"):
                    changed = con.execute("UPDATE shelves SET name=?, kind=? WHERE id=? AND kind!='status'",
                                          (name, data["kind"], item[2])).rowcount
                else:
                    changed = con.execute("UPDATE shelves SET name=? WHERE id=? AND kind!='status'",
                                          (name, item[2])).rowcount
            return self.send(200 if changed else 400, {"ok": True} if changed else {"error": "That tag can't be renamed"})
        if method == "PATCH" and item and item[1] == "books":
            data, book_id = json.loads(self.body()), int(item[2])
            with db() as con:
                if not con.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():
                    return self.send(404, {"error": "Book not found"})
                if "rating" in data:
                    con.execute("UPDATE books SET rating=? WHERE id=?", (max(0, min(5, round(float(data["rating"]) * 2) / 2)), book_id))
                if "owned" in data:
                    con.execute("UPDATE books SET owned=? WHERE id=?", (int(bool(data["owned"])), book_id))
                if "date_read" in data:
                    value = str(data["date_read"])
                    if value and not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
                        raise ValueError("Dates look like 2026-12-31")
                    con.execute("UPDATE books SET date_read=? WHERE id=?", (value, book_id))
                if "read_count" in data:
                    con.execute("UPDATE books SET read_count=? WHERE id=?", (max(0, int(data["read_count"] or 0)), book_id))
                if "notes" in data:
                    con.execute("UPDATE books SET notes=? WHERE id=?", (str(data["notes"]), book_id))
                if "shelf_ids" in data:
                    set_shelves(con, book_id, data["shelf_ids"])
            if "rating" in data:
                reviews.update_rating(get_book(book_id))
            return self.send(200, {"ok": True})
        if method == "DELETE" and item:
            with db() as con:
                if item[1] == "books":
                    row = con.execute("SELECT cover FROM books WHERE id=?", (item[2],)).fetchone()
                    if row and row["cover"]:
                        (COVERS / row["cover"]).unlink(missing_ok=True)
                    con.execute("DELETE FROM books WHERE id=?", (item[2],))
                else:
                    con.execute("DELETE FROM shelves WHERE id=? AND kind!='status'", (item[2],))
            return self.send(200, {"ok": True})
        self.send(404, {"error": "Not found"})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_PATCH(self):
        self.handle_any("PATCH")

    def do_DELETE(self):
        self.handle_any("DELETE")


def main():
    init()
    try:
        server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    except OSError:
        sys.exit("Port %d is busy. Is the library already running? Open http://localhost:%d" % (PORT, PORT))
    print("Library: http://localhost:%d\nData: %s\nReviews: %s\nPress Ctrl+C to stop." % (PORT, DATA, reviews.FOLDER))
    if not os.environ.get("LIBRARY_NO_BROWSER"):
        webbrowser.open("http://localhost:%d" % PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
