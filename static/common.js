// Shared by the Mac page and the phone page. All text goes in via textContent, never innerHTML.
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c !== null && c !== undefined && c !== false));
  return node;
}

async function api(path, method = "GET", body) {
  const options = { method, headers: { "X-Library": "1" } };
  if (body !== undefined) options.body = body instanceof Blob ? body : JSON.stringify(body);
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("Can't reach the library. Is it still running on your Mac?"); }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Something went wrong");
  return data;
}

const coverFor = (title, src) => src
  ? el("img", { className: "cover", loading: "lazy", src, alt: title, referrerPolicy: "no-referrer" })
  : el("div", { className: "cover" }, title);

// Tags are shared by every picker on the page, so a new one shows up everywhere.
const TAGS = [];
async function loadState() {
  const state = await api("/api/state");
  TAGS.splice(0, TAGS.length, ...state.shelves);
  return state;
}
const isStatus = tag => tag.kind === "status";
const isGenre = tag => tag.kind === "genre";
const isOtherTag = tag => !isStatus(tag) && !isGenre(tag);

// Choose among tags: one reading status at most, any number of genres and other tags.
// picked holds tag ids. suggested holds genre names that don't exist as tags yet.
function tagPicker(tags, picked, suggested = new Set()) {
  const box = el("div");
  const chip = (label, on, click) => {
    const button = el("button", { type: "button", className: "chip" + (on ? " on" : ""), ariaPressed: String(on) }, label);
    button.onclick = click;
    return button;
  };
  const choose = tag => {
    const had = picked.has(tag.id);
    if (isStatus(tag)) tags.filter(isStatus).forEach(t => picked.delete(t.id));
    had ? picked.delete(tag.id) : picked.add(tag.id);
    draw();
  };
  const newTag = async (kind) => {
    const label = kind === "genre" ? "Name of the new genre" : "Name of the new tag";
    const name = (prompt(label) || "").trim();
    if (!name) return;
    try {
      const { id } = await api("/api/shelves", "POST", { name, kind });
      let tag = tags.find(t => t.id === id);
      if (!tag) tags.push(tag = { id, name, kind, count: 0 });
      if (!picked.has(id)) choose(tag);
      document.dispatchEvent(new Event("tags-changed"));
    } catch (e) { alert(e.message); }
  };
  const draw = () => {
    const names = new Set(tags.map(t => t.name.toLowerCase()));
    box.replaceChildren(
      el("div", { className: "label" }, "Reading status (one)"),
      el("div", { className: "chips status" }, ...tags.filter(isStatus).map(t => chip(t.name, picked.has(t.id), () => choose(t)))),
      el("div", { className: "label" }, "Genres"),
      el("div", { className: "chips" },
        ...tags.filter(isGenre).map(t => chip(t.name, picked.has(t.id), () => choose(t))),
        ...[...suggested].filter(n => !names.has(n.toLowerCase()))
          .map(n => chip(n, true, () => { suggested.delete(n); draw(); })),
        chip("+ New genre", false, () => newTag("genre"))),
      el("div", { className: "label" }, "Other tags"),
      el("div", { className: "chips" },
        ...tags.filter(isOtherTag).map(t => chip(t.name, picked.has(t.id), () => choose(t))),
        chip("+ New tag", false, () => newTag("custom"))));
  };
  const redraw = () => box.isConnected ? draw() : document.removeEventListener("tags-changed", redraw);
  document.addEventListener("tags-changed", redraw);
  draw();
  return box;
}

const starText = rating => "★".repeat(Math.floor(rating || 0)) + (rating % 1 ? "½" : "");

// The "I own this book" switch. Read .firstChild.checked for its value.
function ownToggle(checked) {
  const input = el("input", { type: "checkbox", role: "switch", checked: !!checked });
  return el("label", { className: "switch" }, input, el("span", {}, "I own this book"));
}

// Show lookup results with tag choices and an Add button. Returns the cards.
async function showMatches(target, result, onAdded) {
  const { books } = await loadState();
  const inLibrary = new Set(books.map(b => b.isbn).filter(Boolean));
  const cards = result.matches.map(book => matchCard(book, onAdded, inLibrary.has(book.isbn)));
  target.replaceChildren();
  if (result.note) target.append(el("p", { className: "mute" }, result.note));
  target.append(...cards, manualForm(result.isbn, target, onAdded));
  return cards;
}

function matchCard(book, onAdded, inLibrary) {
  const picked = new Set([TAGS.find(t => t.name === "Want to Read").id]);
  const suggested = new Set(book.genres || []);
  for (const tag of TAGS) if ([...suggested].some(n => n.toLowerCase() === tag.name.toLowerCase())) picked.add(tag.id);
  const existing = new Set(TAGS.map(t => t.name.toLowerCase()));
  for (const name of suggested) if (existing.has(name.toLowerCase())) suggested.delete(name);

  const add = el("button", { type: "button", className: "primary" }, "Add to library");
  const status = el("span", { className: "mute" });
  const own = ownToggle(false);
  const detail = [book.published, book.pages && book.pages + " pages", book.isbn && "ISBN " + book.isbn, book.source]
    .filter(Boolean).join(" · ");
  const card = el("div", { className: "match" }, coverFor(book.title, book.cover_url),
    el("div", { className: "grow" }, el("h3", {}, book.title), el("div", {}, book.authors || "Unknown author"),
      el("div", { className: "mute" }, detail), tagPicker(TAGS, picked, suggested), own, add, status));
  card.isbn = book.isbn;
  card.pending = !inLibrary;
  card.setOwned = value => { own.firstChild.checked = value; };
  card.skip = label => { card.pending = false; add.disabled = true; add.textContent = label; };
  card.setStatus = id => {
    TAGS.filter(isStatus).forEach(t => picked.delete(t.id));
    picked.add(id);
    document.dispatchEvent(new Event("tags-changed"));
  };
  card.add = async () => {
    if (!card.pending) return;
    card.pending = false;
    add.disabled = true;
    status.textContent = "";
    try {
      const saved = await api("/api/books", "POST", { ...book, genres: [...suggested], shelf_ids: [...picked], owned: own.firstChild.checked });
      add.textContent = saved.duplicate ? "Already in your library" : "Added ✓";
      onAdded && onAdded();
    } catch (e) { card.pending = true; add.disabled = false; status.textContent = " " + e.message; }
  };
  add.onclick = card.add;
  if (inLibrary) card.skip("Already in your library");
  return card;
}

function manualForm(isbn, target, onAdded) {
  const title = el("input", { placeholder: "Title" }), author = el("input", { placeholder: "Author" });
  const go = el("button", {}, "Continue");
  go.onclick = () => {
    if (!title.value.trim()) return title.focus();
    target.replaceChildren(matchCard({ title: title.value, authors: author.value, isbn: isbn || "", genres: [] }, onAdded));
  };
  return el("details", { style: "margin-top:14px" }, el("summary", { className: "mute" }, "Not listed? Add by hand"),
    el("p", {}, title), el("p", {}, author), go);
}
