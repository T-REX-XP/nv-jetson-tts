"""Read chapter text from local, administrator-uploaded book files."""

import argparse
import json
import posixpath
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

MAX_EXPANDED = 64 * 1024 * 1024
MAX_TEXT = 2_000_000
HEADING = re.compile(r"^(?:#{1,3}\s+.+|(?:Chapter|Розділ|Частина)\s+.+)$", re.I)


def local(tag):
    return tag.rsplit("}", 1)[-1]


def child_text(node, name):
    found = next((el for el in node.iter() if local(el.tag) == name), None)
    return " ".join(found.itertext()).strip() if found is not None else ""


def plain(text):
    chapters = []
    title = "Chapter 1"
    lines = []
    for line in text.splitlines():
        if HEADING.fullmatch(line.strip()):
            if "\n".join(lines).strip():
                chapters.append({"title": title, "text": "\n".join(lines).strip()})
            title, lines = line.strip().lstrip("#").strip(), []
        else:
            lines.append(line)
    if "\n".join(lines).strip():
        chapters.append({"title": title, "text": "\n".join(lines).strip()})
    return chapters


class BookHTML(HTMLParser):
    blocks = {"p", "div", "section", "blockquote", "li", "h1", "h2", "h3", "br"}
    skip = {"script", "style", "head", "nav", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignored = []
        self.parts = []
        self.heading = []
        self.in_heading = False

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.ignored.append(tag)
        if self.ignored:
            return
        if tag in self.blocks:
            self.parts.append("\n")
        if tag in {"h1", "h2"} and not self.heading:
            self.in_heading = True

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
            return
        if tag in self.blocks:
            self.parts.append("\n")
        if self.in_heading and tag in {"h1", "h2"}:
            self.in_heading = False

    def handle_data(self, data):
        if self.ignored:
            return
        normalized = re.sub(r"\s+", " ", data)
        self.parts.append(normalized)
        if self.in_heading:
            self.heading.append(normalized)

    def text(self):
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


def epub(path):
    with zipfile.ZipFile(path) as book:
        files = book.infolist()
        if len(files) > 4000 or sum(f.file_size for f in files) > MAX_EXPANDED:
            raise ValueError("EPUB exceeds decompressed file limits")
        container = ET.fromstring(book.read("META-INF/container.xml"))
        opf_name = next(e.attrib["full-path"] for e in container.iter() if local(e.tag) == "rootfile")
        opf = ET.fromstring(book.read(opf_name))
        meta = next(e for e in opf.iter() if local(e.tag) == "metadata")
        items = {e.attrib["id"]: e.attrib["href"] for e in opf.iter()
                 if local(e.tag) == "item" and e.attrib.get("media-type") in
                 {"application/xhtml+xml", "text/html"}}
        chapters = []
        for ref in opf.iter():
            if local(ref.tag) != "itemref" or ref.attrib.get("linear") == "no":
                continue
            href = items.get(ref.attrib.get("idref"))
            if not href:
                continue
            name = posixpath.normpath(posixpath.join(posixpath.dirname(opf_name),
                                                       unquote(href.split("#", 1)[0])))
            reader = BookHTML()
            reader.feed(book.read(name).decode("utf-8-sig"))
            if reader.text():
                chapters.append({"title": "".join(reader.heading).strip() or
                                 f"Chapter {len(chapters) + 1}", "text": reader.text()})
        return child_text(meta, "title"), child_text(meta, "creator"), chapters


def fb2(path):
    root = ET.parse(path).getroot()
    info = next((e for e in root.iter() if local(e.tag) == "title-info"), root)
    author = next((e for e in info if local(e.tag) == "author"), None)
    name = " ".join(filter(None, (child_text(author, part) for part in
                                  ("first-name", "middle-name", "last-name")))) if author is not None else ""
    chapters = []
    for body in root:
        if local(body.tag) != "body" or body.attrib.get("name") == "notes":
            continue
        sections = [el for el in body if local(el.tag) == "section"] or [body]
        for section in sections:
            lines = ["".join(el.itertext()).strip() for el in section.iter()
                     if local(el.tag) in {"p", "v", "subtitle"}]
            title = next((el for el in section if local(el.tag) == "title"), None)
            if any(lines):
                chapters.append({"title": " ".join(title.itertext()).strip() if title is not None
                                 else f"Chapter {len(chapters) + 1}", "text": "\n".join(lines)})
    return child_text(info, "book-title"), name, chapters


def read_book(path, filename):
    suffix = Path(filename).suffix.lower()
    if suffix == ".epub":
        title, author, chapters = epub(path)
    elif suffix == ".fb2":
        title, author, chapters = fb2(path)
    elif suffix in {".txt", ".md"}:
        title, author, chapters = "", "", plain(path.read_text(encoding="utf-8-sig"))
    else:
        raise ValueError("Supported formats: EPUB, FB2, TXT, MD")
    if not chapters or sum(len(c["text"]) for c in chapters) > MAX_TEXT:
        raise ValueError("Book must contain 1 to 2,000,000 characters of text")
    if len(chapters) > 1000:
        raise ValueError("Book exceeds 1,000 chapters")
    return {"title": title or Path(filename).stem, "author": author, "chapters": chapters}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("filename")
    args = parser.parse_args()
    print(json.dumps(read_book(args.path, args.filename), ensure_ascii=False))
