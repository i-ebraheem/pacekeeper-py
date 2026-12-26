"""Builds index.html from the code, the notes, the chapters and the shell. README.md explains how.

python docs/onboarding/build.py            stops when explained code changed, otherwise builds
python docs/onboarding/build.py --accept   records that the notes match the code again, then builds
python docs/onboarding/build.py --check    checks everything and writes nothing
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
MAX_BLOCK = 45  # lines that are not blank; longer blocks are not explained, only shown
Json = dict[str, Any]
errors: list[str] = []


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()[:10]


def stop(title: str, lines: list[str]) -> NoReturn:
    sys.exit("\n".join([title, *(f"  {line}" for line in lines)]))


def block(first: int, last: int, title: str, text: list[str]) -> Json:
    return {"from": first, "to": last, "title": title, "text": text, "remarks": []}


def test_blocks(code: list[str]) -> list[Json]:
    """One block per test. The test names are the explanations."""
    starts: list[tuple[int, str]] = []
    for i, line in enumerate(code):
        if match := re.match(r"(?:async )?def test_(\w+)", line):
            first = i
            while first > 0 and code[first - 1].strip():  # include the decorators
                first -= 1
            starts.append((first, match[1].replace("_", " ").capitalize()))
    ends = [first for first, _ in starts[1:]] + [len(code)]
    blocks = [
        block(first + 1, end, name, []) for (first, name), end in zip(starts, ends, strict=True)
    ]
    if starts and starts[0][0] > 0:
        text = ["Imports and helpers the tests below share."]
        blocks.insert(0, block(1, starts[0][0], "Setup", text))
    return blocks


def parse_notes(path: Path) -> dict[str, Json]:
    out: dict[str, Json] = {}
    for part in re.split(r"^=== ", read(path), flags=re.M)[1:]:
        name, *lines = part.rstrip().split("\n")
        file: Json = {"title": "", "summary": "", "tests": False, "blocks": [], "quiz": []}
        out[name.strip()] = file
        for line in lines:
            tag = re.match(r"(title|summary|why|watch|learn|because): (.+)", line)
            current = file["blocks"][-1] if file["blocks"] else None
            quiz = file["quiz"][-1] if file["quiz"] else None
            if line == "tests: auto":
                file["tests"] = True
            elif line.startswith("@ "):
                file["blocks"].append({"anchor": line[2:], "title": "", "text": [], "remarks": []})
            elif line.startswith("? "):
                file["quiz"].append({"q": line[2:], "options": [], "because": ""})
            elif quiz and line[:2] in ("* ", "- "):
                quiz["options"].append({"text": line[2:], "right": line[0] == "*"})
            elif tag and tag[1] == "because" and quiz:
                quiz["because"] = tag[2]
            elif tag and tag[1] in ("title", "summary"):
                file[tag[1]] = tag[2]
            elif current is None:
                if line.strip():
                    errors.append(f"{path.name}: {name}: stray line {line!r}")
            elif tag:
                current[tag[1]] = tag[2]
            elif line.startswith("# "):
                current["title"] = line[2:]
            elif line.startswith("> "):
                current["remarks"].append(line[2:].partition(" :: ")[::2])
            elif line.strip():
                current["text"].append(line)
    return out


def place(path: str, note: Json) -> Json:
    """Tie the notes of one file to its lines."""
    code = read(ROOT / path).rstrip().split("\n")

    def fail(message: str) -> None:
        errors.append(f"{path}: {message}")

    if not note["title"] or not note["summary"]:
        fail("needs a title and a summary")
    for question in note["quiz"]:
        if sum(o["right"] for o in question["options"]) != 1 or not question["because"]:
            fail(f"question {question['q']!r} needs one right answer and a reason")
    if note["tests"]:
        blocks = test_blocks(code)
        return {**note, "blocks": blocks, "code": code, "hashes": [digest("\n".join(code))]}

    blocks = note["blocks"]
    at = 0
    for b in blocks:
        anchor = b.pop("anchor")
        lines = range(at, len(code))
        found = next((i for i in lines if code[i].strip().startswith(anchor)), None)
        if found is None:
            fail(f"no line starts with {anchor!r} after line {at}")
            return {**note, "code": code, "hashes": []}
        b["from"] = at = found + 1
        if not b["title"] or not (b["text"] or b["remarks"]):
            fail(f"block {anchor!r} needs a title and a text")
    if not blocks or blocks[0]["from"] != 1:
        fail("the first block must start at line 1")
    ends = [b["from"] - 1 for b in blocks[1:]] + [len(code)]
    hashes = []
    for b, end in zip(blocks, ends, strict=True):
        b["to"] = end
        body = code[b["from"] - 1 : end]
        hashes.append(digest("\n".join(body)))
        if sum(bool(line.strip()) for line in body) > MAX_BLOCK:
            fail(f"block at line {b['from']} is longer than {MAX_BLOCK} lines")
        remarks = []
        for part, text in b["remarks"]:
            line_at = next((i for i, line in enumerate(body) if part in line), None)
            if line_at is None or not text:
                fail(f"block at line {b['from']} has no {part!r}")
            else:
                remarks.append({"line": b["from"] + line_at, "text": text})
        b["remarks"] = remarks
    return {**note, "code": code, "hashes": hashes}


def load_route() -> tuple[Json, list[str], dict[str, Json]]:
    """The route, the notes and the project must list the same files."""
    route = json.loads(read(HERE / "route.json"))
    files = [f for course in route["courses"] for f in course["files"]]
    listing = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\n")
    skip = {"", *route["skip"]}
    tracked = {f for f in listing if f not in skip and not f.startswith("docs/")}
    tracked = {f for f in tracked if (ROOT / f).exists()}
    notes: dict[str, Json] = {}
    for path in sorted((HERE / "notes").glob("*.md")):
        notes.update(parse_notes(path))
    errors.extend(f"{f}: not in route.json" for f in sorted(tracked - set(files)))
    errors.extend(f"{f}: in route.json but not in the project" for f in files if f not in tracked)
    errors.extend(f"{f}: has no notes" for f in files if f not in notes)
    errors.extend(f"{f}: has notes but is not in route.json" for f in notes if f not in files)
    if errors:
        stop("The route or the notes are out of date:", errors)
    return route, files, notes


def load_chapters(files: list[str]) -> list[Json]:
    pattern = (
        r'<section id="([\w-]+)" data-title="([^"]+)" data-about="([^"]*)">([\s\S]*?)\n</section>'
    )
    chapters = []
    for id_, title, about, html in re.findall(pattern, read(HERE / "chapters.html")):
        chapters.append({"id": id_, "title": title, "about": about.split(), "html": html})
        for f in [*re.findall(r'#/f/([^"@]+)', html), *about.split()]:
            if f not in files:
                errors.append(f"chapter {id_}: no such file {f}")
    return chapters


def check_stale(placed: dict[str, Json], chapters: list[Json]) -> Json:
    """Code that changed since its explanation was accepted must be reread first."""
    now: Json = {
        "files": {f: p["hashes"] for f, p in placed.items()},
        "chapters": {
            c["id"]: digest("\n".join(read(ROOT / f) for f in c["about"])) for c in chapters
        },
    }
    accepted = HERE / "accepted.json"
    old: Json = json.loads(read(accepted)) if accepted.exists() else {"files": {}, "chapters": {}}
    stale = []
    for f, p in placed.items():
        for b, h in zip(p["blocks"], p["hashes"], strict=False):
            if h not in old["files"].get(f, []):
                where = f'{f}:{b["from"]}-{b["to"]} "{b["title"]}"'
                stale.append(f"{f}: reread its summary" if p["tests"] else where)
    for c in chapters:
        if old["chapters"].get(c["id"]) != now["chapters"][c["id"]]:
            stale.append(f'chapter "{c["title"]}", because of {", ".join(c["about"])}')
    if stale and "--accept" not in sys.argv:
        help_text = "Reread and correct the notes, then build again with --accept."
        title = "This code changed since its explanation was last read:"
        stop(title, [*stale, "", help_text])
    return now


def imports(path: str, files: list[str]) -> list[str]:
    folder = path.rpartition("/")[0]
    text = read(ROOT / path)
    found = [f"{folder}/{m}.py" for m in re.findall(r"^from \.?(\w+) import", text, re.M)]
    if not path.startswith("src/") and "from pacekeeper import" in text:
        found.append("src/pacekeeper/__init__.py")
    found += [f"src/pacekeeper/{m}.py" for m in re.findall(r"^from pacekeeper\.(\w+)", text, re.M)]
    return [f for f in dict.fromkeys(found) if f in files]


def main() -> None:
    route, files, notes = load_route()
    placed = {f: place(f, notes[f]) for f in files}
    chapters = load_chapters(files)
    if errors:
        stop("The guide has mistakes:", errors)
    now = check_stale(placed, chapters)

    used = {f: imports(f, files) for f in files}
    data = {
        "id": route["id"],
        "name": route["name"],
        "courses": route["courses"],
        "chapters": [{k: c[k] for k in ("id", "title")} for c in chapters if c["id"] != "home"],
        "files": {
            f: {
                **{k: p[k] for k in ("title", "summary", "blocks", "quiz")},
                "code": "\n".join(p["code"]),
                "uses": used[f],
                "usedBy": [x for x in files if f in used[x]],
            }
            for f, p in placed.items()
        },
    }
    totals = {
        "FILES": str(len(files)),
        "LINES": f"{sum(len(p['code']) for p in placed.values()):,}",
        "NOTES": str(sum(len(p["blocks"]) for p in placed.values() if not p["tests"])),
        "TESTS": str(sum(len(p["blocks"]) for p in placed.values() if p["tests"])),
    }

    def fill(text: str, values: dict[str, str]) -> str:
        return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], text)

    def font(match: re.Match[str]) -> str:
        raw = (HERE / "shell" / match[1]).read_bytes()
        return f"url(data:font/woff2;base64,{base64.b64encode(raw).decode()})"

    parts = {
        "TITLE": route["name"],
        "BIB": route["bib"],
        "STYLE": re.sub(r"url\((fonts/[\w-]+\.woff2)\)", font, read(HERE / "shell" / "style.css")),
        "CHAPTERS": "\n".join(
            f'<template id="chapter-{c["id"]}">{fill(c["html"], totals)}</template>'
            for c in chapters
        ),
        "DATA": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "SCRIPT": read(HERE / "shell" / "app.js"),
    }
    page = fill(read(HERE / "shell" / "page.html"), parts)
    out = HERE / "index.html"
    if "--check" in sys.argv:
        if not out.exists() or read(out) != page:
            stop("index.html is out of date.", ["Build it again."])
    else:
        if "--accept" in sys.argv:
            accepted = json.dumps(now, indent=1) + "\n"
            (HERE / "accepted.json").write_text(accepted, encoding="utf-8")
        out.write_text(page, encoding="utf-8")
    print(
        f"Guide OK: {totals['FILES']} files, {totals['LINES']} lines, {totals['NOTES']} notes, "
        f"{totals['TESTS']} tests, {len(page) // 1024} KB."
    )


if __name__ == "__main__":
    main()
