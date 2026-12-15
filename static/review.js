// The review section of a book, and the Markdown editor window.
function markdownView(html) {
  // The server renders with raw HTML switched off, so this markup is safe to insert.
  const view = el("div", { className: "md", innerHTML: html });
  view.querySelectorAll("a").forEach(a => { a.target = "_blank"; a.rel = "noreferrer"; });
  return view;
}

function reviewSection(book, onChange) {
  const box = el("div", {}, el("p", { className: "mute" }, "Loading review…"));
  const load = async () => {
    try {
      const review = await api(`/api/books/${book.id}/review`);
      const button = el("button", { type: "button" }, review.text ? "Edit review" : "Write review");
      button.onclick = () => openEditor(book, review, () => { load(); onChange(); });
      box.replaceChildren(el("h3", {}, "Review"), review.text ? markdownView(review.html) : "",
        el("p", {}, button), review.path ? el("p", { className: "mute" }, "Saved at " + review.path) : "");
    } catch (e) { box.replaceChildren(el("p", {}, e.message)); }
  };
  load();
  return box;
}

function openEditor(book, review, onSaved) {
  const dialog = document.getElementById("editor");
  const area = el("textarea", { value: review.text, placeholder: "What did you think?", ariaLabel: "Review text" });
  const preview = el("div", { className: "md" });
  const status = el("span", { className: "mute" });
  let saved = area.value, version = review.version, timer, latest = 0;
  const dirty = () => area.value !== saved;

  const draw = async () => {
    const turn = ++latest;
    try {
      const { html } = await api("/api/preview", "POST", { text: area.value });
      if (turn === latest) preview.replaceChildren(markdownView(html));
    } catch (e) { status.textContent = e.message; }
  };
  area.oninput = () => {
    status.textContent = dirty() ? "Unsaved changes" : "";
    clearTimeout(timer); timer = setTimeout(draw, 250);
  };

  // insertText keeps Cmd+Z working.
  const insert = (text, from, to) => {
    area.focus();
    document.execCommand("insertText", false, text);
    const start = area.selectionStart - text.length;
    area.setSelectionRange(start + from, start + to);
  };
  const wrap = (before, after, sample) => () => {
    const chosen = area.value.slice(area.selectionStart, area.selectionEnd) || sample;
    insert(before + chosen + after, before.length, before.length + chosen.length);
  };
  const lines = (prefix, sample) => () => {
    const start = area.value.lastIndexOf("\n", area.selectionStart - 1) + 1;
    let end = area.value.indexOf("\n", area.selectionEnd);
    if (end < 0) end = area.value.length;
    area.setSelectionRange(start, end);
    const text = (area.value.slice(start, end) || sample).split("\n")
      .map((line, i) => (typeof prefix === "function" ? prefix(i) : prefix) + line).join("\n");
    insert(text, 0, text.length);
  };
  const block = text => () => insert("\n\n" + text + "\n\n", 2, 2 + text.length);

  const tools = [
    ["H1", lines("# ", "Heading")], ["H2", lines("## ", "Heading")], ["H3", lines("### ", "Heading")],
    ["Bold", wrap("**", "**", "bold text")], ["Italic", wrap("*", "*", "italic text")],
    ["Strike", wrap("~~", "~~", "text")], ["Quote", lines("> ", "Quote")],
    ["• List", lines("- ", "Item")], ["1. List", lines(i => i + 1 + ". ", "Item")],
    ["Checklist", lines("- [ ] ", "Task")], ["Link", wrap("[", "](https://)", "link text")],
    ["Image", wrap("![", "](https://)", "description")], ["Code", wrap("`", "`", "code")],
    ["Code block", wrap("\n```\n", "\n```\n", "code")],
    ["Table", block("| Column | Column |\n| --- | --- |\n| Cell | Cell |")], ["Divider", block("---")]
  ];
  const toolbar = el("div", { className: "toolbar" }, ...tools.map(([label, run]) => {
    const button = el("button", { type: "button" }, label);
    button.onclick = run;
    return button;
  }));

  const save = el("button", { type: "button", className: "primary" }, "Save review");
  const close = el("button", { type: "button" }, "Close");
  const doSave = async () => {
    const text = area.value;
    save.disabled = true;
    try {
      const result = await api(`/api/books/${book.id}/review`, "POST", { text, version });
      version = result.version; saved = text;
      status.textContent = dirty() ? "Unsaved changes" : "Saved to " + result.path;
      onSaved();
    } catch (e) { status.textContent = e.message; }
    save.disabled = false;
  };
  const mayClose = () => !dirty() || confirm("Discard unsaved changes to this review?");
  save.onclick = doSave;
  close.onclick = () => { if (mayClose()) dialog.close(); };
  dialog.oncancel = e => { if (!mayClose()) e.preventDefault(); };
  dialog.onclose = () => { window.onbeforeunload = null; };
  window.onbeforeunload = e => { if (dirty()) e.preventDefault(); };
  dialog.onkeydown = e => {
    if (!(e.metaKey || e.ctrlKey)) return;
    const k = e.key.toLowerCase();
    const hit = { s: doSave, b: tools[3][1], i: tools[4][1], k: tools[10][1] }[k];
    if (hit) { e.preventDefault(); hit(); }
  };
  dialog.replaceChildren(el("h2", {}, "Review: " + book.title), toolbar,
    el("div", { className: "panes" }, area, preview), el("p", {}, save, " ", close, " ", status));
  dialog.showModal();
  draw();
  area.focus();
}
