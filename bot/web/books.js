"use strict";
const $ = (id) => document.getElementById(id);
const element = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const number = (n) => Number(n || 0).toLocaleString();
let books = [],
  catalogItems = [],
  catalogPage = 1,
  catalogNext = false,
  catalogLoaded = false,
  catalogBusy = false;
let tab = "library",
  current = null,
  headings = [],
  readingPage = 1,
  readerGeneration = 0,
  busy = false,
  anchorBlock = null;
let librarySignature = "",
  editorId = null;

async function api(path, data, method) {
  const verb = method || (data === undefined ? "GET" : "POST");
  const options = { method: verb };
  if (data !== undefined || (verb !== "GET" && verb !== "HEAD"))
    options.headers = { "X-TTS-Admin": "1" };
  if (data !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const payload = await response
    .json()
    .catch(() => ({ error: "Unexpected server response" }));
  if (!response.ok) throw new Error(payload.error || "HTTP " + response.status);
  return payload;
}
function notice(message, error = false) {
  AppUI.notify(message, error);
}
function link(text, href, cls = "outline action-link", glyph) {
  const a = element("a", undefined, cls);
  if (glyph) a.append(AppUI.icon(glyph));
  a.append(document.createTextNode(text));
  a.href = href;
  return a;
}
function button(text, action, cls = "outline", disabled = false, glyph) {
  const b = element("button", undefined, cls);
  if (glyph) b.append(AppUI.icon(glyph));
  b.append(document.createTextNode(text));
  b.type = "button";
  b.disabled = disabled;
  b.addEventListener("click", action);
  return b;
}
function savedPage(id) {
  try {
    return Math.max(1, Number(localStorage.getItem("library-page-" + id)) || 1);
  } catch {
    return 1;
  }
}
function savePage(id, page) {
  try {
    localStorage.setItem("library-page-" + id, page);
  } catch {}
}
function setTab(next) {
  editorId = null;
  tab = next;
  $("collection").hidden = next === "catalog";
  $("catalog").hidden = next !== "catalog";
  for (const name of ["library", "catalog", "archived"]) {
    $(name + "-tab").classList.toggle("active", name === next);
    $(name + "-tab").setAttribute("aria-pressed", String(name === next));
  }
  $("search").value = "";
  if (next === "catalog") {
    if (!catalogLoaded) loadCatalog(1);
    else renderCatalog();
  } else renderLibrary();
}
function matchesSearch(item) {
  const q = $("search").value.toLocaleLowerCase().trim();
  return (
    !q ||
    [item.title, item.author, item.genre]
      .filter(Boolean)
      .join(" ")
      .toLocaleLowerCase()
      .includes(q)
  );
}
function createBookCard(book) {
  const card = element("article", undefined, "book-card panel");
  const title = book.title || "Book " + book.id;
  if (book.has_cover) {
    const cover = element("img", undefined, "book-cover");
    cover.src = "/api/books/" + book.id + "/cover";
    cover.alt = "";
    cover.loading = "lazy";
    card.append(cover);
  } else card.append(element("div", title, "book-cover placeholder"));
  const content = element("div", undefined, "book-card-main");
  const statusText = {
    ready: "Ready to read",
    queued: "Queued for download",
    crawling: "Downloading",
    paused: "Download paused",
    failed: "Download failed",
  };
  content.append(
    AppUI.statusBadge(
      book.archived ? "Archived" : statusText[book.state] || book.state,
      book.archived ? "archived" : book.state,
    ),
  );
  content.append(
    element("h2", title, "book-card-title"),
    element("p", book.author || "UABooks", "book-author"),
  );
  const info = [
    book.year,
    book.genre,
    book.translator ? "Translation: " + book.translator : "",
  ]
    .filter(Boolean)
    .join(" · ");
  if (info) content.append(element("p", info, "book-meta"));
  if (book.description)
    content.append(element("p", book.description, "book-description"));
  const meter = element("div", undefined, "crawl-meter");
  const progress = element("progress");
  progress.max = book.total_pages || 1;
  progress.value = book.pages_done;
  const count = book.total_pages
    ? number(book.pages_done) + " / " + number(book.total_pages) + " pages"
    : "Preparing reader pages";
  meter.append(
    progress,
    element(
      "span",
      count + (book.chars ? " · " + number(book.chars) + " characters" : ""),
    ),
  );
  content.append(meter);
  if (book.error) content.append(element("p", book.error, "book-error"));
  const actions = element("div", undefined, "book-actions");
  const page = Math.min(savedPage(book.id), book.pages_done || 1);
  if (book.pages_done)
    actions.append(
      link(
        page > 1 ? "Continue reading" : "Read book",
        "/books?book=" + book.id + "&page=" + page,
        "outline action-link",
        "book",
      ),
    );
  if (!book.archived && (book.state === "crawling" || book.state === "queued"))
    actions.append(
      button(
        "Pause",
        (e) => changeCrawl(book.id, "pause", e.currentTarget),
        "outline",
        false,
        "pause",
      ),
    );
  if (!book.archived && (book.state === "paused" || book.state === "failed"))
    actions.append(
      button(
        "Resume",
        (e) => changeCrawl(book.id, "resume", e.currentTarget),
        "outline",
        false,
        "play",
      ),
    );
  if (book.project_id)
    actions.append(
      link(
        "Open Studio",
        "/studio?project=" + book.project_id,
        "primary action-link",
        "headphones",
      ),
    );
  else if (book.state === "ready" && !book.archived)
    actions.append(
      button(
        "Create audiobook",
        (e) => createProject(book.id, e.currentTarget),
        "primary",
        false,
        "plus",
      ),
    );
  const tools = element("div", undefined, "book-row-tools");
  if (book.archived)
    tools.append(
      button(
        "Restore",
        (e) => archiveBook(book, e.currentTarget),
        "ghost",
        false,
        "archive",
      ),
    );
  else {
    if (!["queued", "crawling"].includes(book.state))
      tools.append(
        button(
          "Edit details",
          () => editBook(book, content),
          "ghost",
          false,
          "edit",
        ),
      );
    tools.append(
      button(
        "Archive",
        (e) => archiveBook(book, e.currentTarget),
        "ghost",
        false,
        "archive",
      ),
    );
  }
  tools.append(
    button(
      "Remove",
      (e) => removeBook(book, e.currentTarget),
      "ghost danger",
      false,
      "x",
    ),
  );
  const source = link(
    "Source",
    book.source_url,
    "ghost action-link",
    "external",
  );
  source.target = "_blank";
  source.rel = "noopener noreferrer";
  tools.append(source);
  content.append(actions, tools);
  card.append(content);
  return card;
}
function editBook(book, content) {
  if (editorId !== null) return;
  editorId = book.id;
  const form = element("form", undefined, "book-edit");
  const title = element("input"),
    author = element("input");
  title.value = book.title;
  title.required = true;
  title.maxLength = 300;
  author.value = book.author;
  author.maxLength = 300;
  const nameLabel = element("label", "Title");
  nameLabel.append(title);
  const authorLabel = element("label", "Author");
  authorLabel.append(author);
  const actions = element("div", undefined, "row-actions"),
    save = element("button", "Save details", "primary");
  save.type = "submit";
  actions.append(
    save,
    button("Cancel", () => {
      editorId = null;
      renderLibrary();
    }),
  );
  form.append(nameLabel, authorLabel, actions);
  content.append(form);
  title.focus();
  form.onsubmit = async (event) => {
    event.preventDefault();
    save.disabled = true;
    try {
      await api("/api/books/" + book.id + "/metadata", {
        title: title.value,
        author: author.value,
      });
      editorId = null;
      await refreshLibrary(true);
      notice("Book details saved.");
    } catch (error) {
      notice(error.message, true);
      save.disabled = false;
    }
  };
}
async function archiveBook(book, control) {
  control.disabled = true;
  try {
    await api("/api/books/" + book.id + "/archive", {
      archived: !book.archived,
    });
    editorId = null;
    await refreshLibrary(true);
    notice(book.archived ? "Book restored." : "Book archived.");
  } catch (error) {
    notice(error.message, true);
    control.disabled = false;
  }
}
async function removeBook(book, control) {
  if (
    !confirm(
      'Remove "' +
        (book.title || "Book " + book.id) +
        '" and all its downloaded pages? This cannot be undone.',
    )
  )
    return;
  control.disabled = true;
  try {
    await api("/api/books/" + book.id, undefined, "DELETE");
    editorId = null;
    catalogLoaded = false;
    await refreshLibrary(true);
    notice("Book removed.");
  } catch (error) {
    notice(error.message, true);
    control.disabled = false;
  }
}
function renderLibrary() {
  const active = books.filter((book) => !book.archived);
  $("book-count").textContent = active.length ? number(active.length) : "";
  const filtered = books
    .filter((book) => Boolean(book.archived) === (tab === "archived"))
    .filter(matchesSearch);
  $("collection").replaceChildren(...filtered.map(createBookCard));
  if (!filtered.length)
    $("collection").append(
      element(
        "div",
        tab === "archived"
          ? "No archived books."
          : active.length
            ? "No books match your search."
            : "Your library is empty. Add a book from UABooks to begin.",
        "library-empty",
      ),
    );
}
async function refreshLibrary(force = false) {
  const state = await api("/api/books");
  const signature = JSON.stringify(state.books);
  books = state.books;
  if (
    (force || signature !== librarySignature) &&
    tab !== "catalog" &&
    !current &&
    editorId === null
  )
    renderLibrary();
  librarySignature = signature;
}
async function addBook(url, control) {
  control.disabled = true;
  notice("");
  try {
    const { book } = await api("/api/books", { url });
    $("source-url").value = "";
    toggleImport(false);
    setTab(book.archived ? "archived" : "library");
    await refreshLibrary(true);
    catalogLoaded = false;
    notice(
      book.archived
        ? "This book is archived. Restore it to your collection."
        : book.state === "ready"
          ? "This book is already in your library."
          : ["paused", "failed"].includes(book.state)
            ? "This book is already in your library. Resume the download to continue."
            : "Book download queued.",
    );
  } catch (error) {
    notice(error.message, true);
  } finally {
    control.disabled = false;
  }
}
async function changeCrawl(id, action, control) {
  control.disabled = true;
  try {
    await api("/api/books/" + id + "/" + action, {});
    await refreshLibrary(true);
    notice(
      action === "pause"
        ? "Download paused. Saved pages remain available."
        : "Download queued.",
    );
  } catch (error) {
    notice(error.message, true);
    control.disabled = false;
  }
}
async function createProject(id, control) {
  control.disabled = true;
  const previous = control.textContent;
  control.textContent = "Creating project…";
  try {
    const result = await api("/api/books/" + id + "/studio", {});
    window.location.href = "/studio?project=" + encodeURIComponent(result.id);
  } catch (error) {
    notice(error.message, true);
    control.disabled = false;
    control.textContent = previous;
  }
}
function catalogPosterPlaceholder(item) {
  const placeholder = element("div", undefined, "catalog-poster placeholder");
  placeholder.title = item.title;
  placeholder.append(AppUI.icon("book"));
  return placeholder;
}
function catalogPoster(item) {
  if (!item.poster) return catalogPosterPlaceholder(item);
  const img = element("img", undefined, "catalog-poster");
  img.src = item.poster;
  img.alt = "";
  img.loading = "lazy";
  img.addEventListener(
    "error",
    () => img.replaceWith(catalogPosterPlaceholder(item)),
    { once: true },
  );
  return img;
}
function renderCatalog() {
  const list = $("catalog-list");
  list.replaceChildren();
  for (const item of catalogItems.filter(matchesSearch)) {
    const row = element("div", undefined, "catalog-row"),
      details = element("div", undefined, "catalog-row-main");
    row.append(catalogPoster(item));
    details.append(
      element("strong", item.title),
      element("small", item.author || "UABooks"),
    );
    const imported = books.find((book) => book.id === item.id);
    if (imported)
      row.append(
        details,
        button(imported.archived ? "Archived" : "In library", () => {
          setTab(imported.archived ? "archived" : "library");
          $("search").value = item.title;
          renderLibrary();
        }),
      );
    else
      row.append(
        details,
        button(
          "Download book",
          (e) => addBook(item.url, e.currentTarget),
          "primary",
        ),
      );
    list.append(row);
  }
  if (!list.children.length)
    list.append(
      element(
        "div",
        "No books match your search on this catalog page.",
        "library-empty",
      ),
    );
  $("catalog-page").textContent = "Catalog page " + catalogPage;
  $("catalog-prev").disabled = catalogBusy || catalogPage <= 1;
  $("catalog-next").disabled = catalogBusy || !catalogNext;
}
async function loadCatalog(page) {
  if (catalogBusy) return;
  catalogBusy = true;
  $("catalog-prev").disabled = true;
  $("catalog-next").disabled = true;
  $("catalog-list").replaceChildren(
    element("div", "Loading catalog…", "library-empty"),
  );
  try {
    const response = await api("/api/books/catalog?page=" + page);
    catalogItems = response.items;
    catalogPage = response.page;
    catalogNext = response.has_next;
    catalogLoaded = true;
    notice("");
  } catch (error) {
    notice(error.message, true);
    catalogItems = [];
    catalogLoaded = false;
  } finally {
    catalogBusy = false;
    renderCatalog();
  }
}
function renderContents() {
  const contents = $("chapters");
  contents.replaceChildren();
  const active = headings
    .filter(
      (chapter) =>
        chapter.page < readingPage ||
        (chapter.page === readingPage &&
          anchorBlock !== null &&
          chapter.block <= anchorBlock),
    )
    .at(-1);
  const start = button("Beginning", () => readPage(1, 0), "chapter-link");
  start.replaceChildren(element("span", "Beginning"), element("span", "1"));
  if (!active) {
    start.classList.add("active");
    start.setAttribute("aria-current", "location");
  }
  contents.append(start);
  for (const chapter of headings) {
    const title = /^\d+$/.test(chapter.title)
      ? "Розділ " + chapter.title
      : chapter.title;
    const row = button(
      title,
      () => readPage(chapter.page, chapter.block),
      "chapter-link",
    );
    row.replaceChildren(
      element("span", title),
      element("span", String(chapter.page)),
    );
    if (chapter === active) {
      row.classList.add("active");
      row.setAttribute("aria-current", "location");
    }
    contents.append(row);
  }
}
function readerHeader() {
  $("reader-title").textContent = current.title || "Book " + current.id;
  $("reader-author").textContent = [
    current.author,
    current.year,
    current.translator ? "Translation: " + current.translator : "",
  ]
    .filter(Boolean)
    .join(" · ");
  $("reader-source").href = current.source_url;
  $("reader-downloaded").textContent =
    number(current.pages_done) +
    " of " +
    number(current.total_pages) +
    " pages downloaded";
  $("reader-studio").textContent = current.project_id
    ? "Open Studio"
    : "Create audiobook";
  $("reader-studio").disabled =
    (current.archived || current.state !== "ready") && !current.project_id;
  document.title = current.title + " — Book library";
}
function readerControls() {
  const max = current.pages_done || 1;
  $("page-number").max = max;
  $("page-number").value = readingPage;
  $("page-total").textContent = "/ " + (current.total_pages || max);
  $("previous-page").disabled = $("bottom-prev").disabled = readingPage <= 1;
  $("next-page").disabled = $("bottom-next").disabled = readingPage >= max;
  $("reader-progress").max = current.total_pages || max;
  $("reader-progress").value = readingPage;
  $("reader-page-label").textContent =
    readingPage + " / " + (current.total_pages || max);
  $("read-percentage").textContent =
    Math.round((readingPage / (current.total_pages || max)) * 100) + "%";
  renderContents();
}
async function readPage(page, block, initial = false) {
  if (
    !current ||
    !Number.isInteger(page) ||
    page < 1 ||
    page > current.pages_done
  )
    return;
  const sequence = ++readerGeneration,
    id = current.id;
  busy = true;
  try {
    const result = await api("/api/books/" + id + "/pages/" + page);
    if (sequence !== readerGeneration || !current || current.id !== id) return;
    readingPage = page;
    anchorBlock = block ?? null;
    current.total_pages = result.total_pages;
    current.pages_done = result.pages_done;
    const nodes = result.blocks.map((part, index) => {
      const tag =
        part.kind === "heading"
          ? "h2"
          : part.kind === "subheading"
            ? "h3"
            : "p";
      const node = element(tag, part.text);
      node.id = "paragraph-" + index;
      return node;
    });
    $("page-text").replaceChildren(...nodes);
    readerControls();
    savePage(id, page);
    if (!initial)
      history.pushState(null, "", "/books?book=" + id + "&page=" + page);
    if (block !== undefined)
      document
        .getElementById("paragraph-" + block)
        ?.scrollIntoView({ block: "start" });
    else if (!initial)
      window.scrollTo({
        top:
          $("reader-paper").getBoundingClientRect().top + window.scrollY - 65,
        behavior: "instant",
      });
    notice("");
  } catch (error) {
    if (sequence === readerGeneration) notice(error.message, true);
  } finally {
    if (sequence === readerGeneration) busy = false;
  }
}
async function openReader(id, page) {
  const sequence = ++readerGeneration;
  $("library-view").hidden = true;
  $("reader-view").hidden = false;
  $("page-text").replaceChildren(
    element("p", "Loading book…", "page-placeholder"),
  );
  try {
    const result = await api("/api/books/" + id);
    if (sequence !== readerGeneration) return;
    current = result.book;
    headings = result.headings;
    readerHeader();
    const first = Math.max(
      1,
      Math.min(page || savedPage(id), current.pages_done || 1),
    );
    if (!current.pages_done) {
      readingPage = 1;
      readerControls();
      $("page-text").replaceChildren(
        element("p", "The first page is being downloaded.", "page-placeholder"),
      );
      return;
    }
    await readPage(first, undefined, true);
  } catch (error) {
    notice(error.message, true);
  }
}
function shiftPage(delta) {
  if (current && !busy) readPage(readingPage + delta);
}
const fontSizes = ["small", "normal", "large", "largest"];
let fontSize = 1,
  theme = "paper";
try {
  fontSize = Math.min(
    3,
    Math.max(0, Number(localStorage.getItem("book-font") ?? 1)),
  );
  theme = localStorage.getItem("book-theme") || "paper";
} catch {}
if (!Number.isInteger(fontSize)) fontSize = 1;
if (!["paper", "white", "night"].includes(theme)) theme = "paper";
function displaySettings() {
  const paper = $("reader-paper");
  paper.className =
    "reader-paper theme-" + theme + " type-" + fontSizes[fontSize];
  $("font-smaller").disabled = fontSize === 0;
  $("font-larger").disabled = fontSize === 3;
  $("reader-theme").value = theme;
  try {
    localStorage.setItem("book-font", fontSize);
    localStorage.setItem("book-theme", theme);
  } catch {}
}
function route() {
  const params = new URLSearchParams(location.search);
  const id = Number(params.get("book")),
    page = Number(params.get("page"));
  if (Number.isInteger(id) && id > 0) {
    openReader(id, Number.isInteger(page) && page > 0 ? page : undefined);
  } else {
    ++readerGeneration;
    current = null;
    $("reader-view").hidden = true;
    $("library-view").hidden = false;
    document.body.classList.remove("reader-focus");
    refreshLibrary(true).catch((error) => notice(error.message, true));
  }
}
function toggleImport(show) {
  $("book-import").hidden = !show;
  $("add-book").setAttribute("aria-expanded", String(show));
  if (show) $("source-url").focus();
}
$("add-book").onclick = () => toggleImport($("book-import").hidden);
$("close-import").onclick = () => toggleImport(false);
$("import-form").addEventListener("submit", (event) => {
  event.preventDefault();
  addBook($("source-url").value, $("import-button"));
});
$("library-tab").addEventListener("click", () => setTab("library"));
$("catalog-tab").addEventListener("click", () => setTab("catalog"));
$("archived-tab").addEventListener("click", () => setTab("archived"));
$("search").addEventListener("input", () => {
  if (editorId !== null) return;
  tab === "catalog" ? renderCatalog() : renderLibrary();
});
$("catalog-prev").addEventListener("click", () => loadCatalog(catalogPage - 1));
$("catalog-next").addEventListener("click", () => loadCatalog(catalogPage + 1));
$("previous-page").addEventListener("click", () => shiftPage(-1));
$("next-page").addEventListener("click", () => shiftPage(1));
$("bottom-prev").addEventListener("click", () => shiftPage(-1));
$("bottom-next").addEventListener("click", () => shiftPage(1));
$("page-form").addEventListener("submit", (event) => {
  event.preventDefault();
  readPage(Number($("page-number").value));
});
$("reader-studio").addEventListener("click", (event) => {
  if (!current) return;
  if (current.project_id)
    location.href = "/studio?project=" + current.project_id;
  else createProject(current.id, event.currentTarget);
});
$("font-smaller").addEventListener("click", () => {
  fontSize = Math.max(0, fontSize - 1);
  displaySettings();
});
$("font-larger").addEventListener("click", () => {
  fontSize = Math.min(3, fontSize + 1);
  displaySettings();
});
$("reader-theme").addEventListener("change", () => {
  theme = $("reader-theme").value;
  displaySettings();
});
$("focus-mode").addEventListener("click", () => {
  const focused = document.body.classList.toggle("reader-focus");
  $("focus-mode").setAttribute("aria-pressed", String(focused));
  $("focus-mode").textContent = focused ? "Exit focus" : "Focus";
});
document.addEventListener("keydown", (event) => {
  if (
    !current ||
    event.defaultPrevented ||
    event.ctrlKey ||
    event.metaKey ||
    event.altKey ||
    ["INPUT", "SELECT", "TEXTAREA", "BUTTON", "A"].includes(
      event.target.tagName,
    )
  )
    return;
  if (event.key === "ArrowLeft") shiftPage(-1);
  if (event.key === "ArrowRight") shiftPage(1);
});
window.addEventListener("popstate", route);
displaySettings();
route();
setInterval(async () => {
  try {
    if (current && current.state !== "ready") {
      const id = current.id,
        result = await api("/api/books/" + id);
      if (!current || current.id !== id) return;
      const hadPages = current.pages_done;
      current = result.book;
      headings = result.headings;
      readerHeader();
      readerControls();
      if (!hadPages && current.pages_done) readPage(1, undefined, true);
    } else if (!current && tab !== "catalog") await refreshLibrary();
  } catch {
    /* Leave the existing page usable if background polling fails. */
  }
}, 3000);
