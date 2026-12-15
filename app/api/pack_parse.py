"""Reel pack v3: from a pasted chat answer or a zip to {canonical path: text} (docs/PACK_V3_SPEC.md 2).

Nothing outside the bundle markers (or the labelled code blocks) is ever read as data, nothing is executed.
"""
from __future__ import annotations

import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import config, pack_yaml
from .safety import UnsafeError, check_zip, extract_zip

MAX_SECTIONS = 200
MAX_TEXT = config.MAX_TEXT_UPLOAD
DATA_EXT = (".yaml", ".yml", ".json")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
AUDIO_EXT = (".wav", ".m4a", ".mp3")
MEDIA_AUDIO_EXT = tuple(sorted(config.PACK_AUDIO_EXTS))
STEM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
BIDI = dict.fromkeys(map(ord, "‪‫‬‭‮⁦⁧⁨⁩‎‏"), None)


def item(level: str, code: str, msg: str, where: str = "", **kw) -> dict:
    d = {"level": level, "code": code, "where": where, "msg": msg}
    d.update({k: v for k, v in kw.items() if v is not None})
    return d


# ------------------------------------------------------------------ text normalisation
def normalise_text(text: str) -> tuple[str, bool]:
    """BOM, CR/CRLF, NBSP, zero-width spaces, fullwidth %, leading tabs, bidi controls, NFC.
    ZWNJ / ZWJ are kept (Devanagari needs them). -> (text, changed other than line ends)."""
    t0 = text.replace("\r\n", "\n").replace("\r", "\n")
    t = t0.lstrip("﻿")
    t = t.replace(" ", " ").replace(" ", " ").replace("​", "").replace("⁠", "")
    t = t.replace("﻿", "").replace("％", "%").translate(BIDI)
    t = "\n".join(re.sub(r"^\t+", lambda m: "  " * len(m.group(0)), ln) for ln in t.split("\n"))
    t = unicodedata.normalize("NFC", t)
    return t, t != t0


def clean_inline(s: str) -> str:
    """Ids, names, titles: no bidi controls, NFC, no C0 controls except tab/newline."""
    s = unicodedata.normalize("NFC", str(s)).translate(BIDI)
    return "".join(ch for ch in s if ch in "\n\t" or unicodedata.category(ch) != "Cc")


# ------------------------------------------------------------------ markers
BEGIN_RE = re.compile(r"^%%\s*reel\s*-?\s*pack\s+(?:begin|start)\b(.*?)%%$", re.I)
END_RE = re.compile(r"^%%\s*reel\s*-?\s*pack\s+(?:end|stop|finish)\b.*?%%$", re.I)
FILE_RE = re.compile(r"^%%\s*file\s*:?\s*(.+?)\s*%%$", re.I)
FENCE_RE = re.compile(r"^\s*(```|~~~)")
LABEL_RE = re.compile(r"^(?:(?:file(?:name)?|path)\s*[:\-]\s*)?([A-Za-z0-9_\-./\\ ]{1,80}\.(?:ya?ml|json|md))\s*:?$",
                      re.I)
COMMENT_LABEL_RE = re.compile(
    r"^\s*(?:#|//)\s*(?:(?:file(?:name)?|path)\s*[:\-]\s*)?([A-Za-z0-9_\-./\\ ]{1,80}\.(?:ya?ml|json|md))\s*$", re.I)


def probe(line: str) -> str:
    s = line.strip()
    while s.startswith(">"):
        s = s[1:].lstrip()
    s = re.sub(r"^(?:#{1,6}|[-*+]|\d+[.)])\s+", "", s)
    for _ in range(3):
        for a in ("**", "__", "`", "*", "_"):
            if len(s) > 2 * len(a) and s.startswith(a) and s.endswith(a):
                s = s[len(a):-len(a)].strip()
    return s.strip()


def clean_path(raw: str) -> str:
    """A path as an AI wrote it -> canonical lowercase posix path with a slug stem."""
    p = raw.strip().strip("`'\"*_\u201c\u201d\u2018\u2019").strip().replace("\\", "/")
    p = re.sub(r"/+", "/", p).lstrip("./").lstrip("/")
    parts = [x for x in p.split("/") if x and x not in (".", "..")]
    if not parts:
        return ""
    name = parts[-1]
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem = re.sub(r"[^a-z0-9_-]+", "_", stem.lower()).strip("_-") or "file"
    dirs = [re.sub(r"[^a-z0-9_-]+", "_", d.lower()).strip("_-") or "x" for d in parts[:-1]]
    return "/".join(dirs + [stem + ("." + ext.lower() if ext else "")])


def marker(line: str):
    s = probe(line)
    if not s.startswith("%"):
        return None
    if (m := BEGIN_RE.match(s)):
        rest = m.group(1).lower()
        vm = re.search(r"v?\s*(\d+)(?:\.\d+)?", rest)
        return ("begin", int(vm.group(1)) if vm else None, "patch" in rest)
    if END_RE.match(s):
        return ("end",)
    if (m := FILE_RE.match(s)):
        return ("file", clean_path(m.group(1)))
    return None


# ------------------------------------------------------------------ allowed paths (2.3)
def path_kind(path: str) -> str | None:
    """pack | reel | character | location | prop | design | notes | bundle | image | audio | music | sfx | None."""
    pp = PurePosixPath(path)
    parts = pp.parts
    ext = pp.suffix.lower()
    stem_ok = bool(STEM_RE.match(pp.stem))
    if len(parts) == 1:
        if pp.stem == "pack" and ext in DATA_EXT:
            return "pack"
        if pp.name == "bundle.txt":
            return "bundle"
        return None
    top = parts[0]
    if len(parts) == 2 and stem_ok:
        if top in ("reels", "characters", "locations", "props") and ext in DATA_EXT:
            return {"reels": "reel", "characters": "character", "locations": "location", "props": "prop"}[top]
        if top == "characters" and ext == ".md":
            return "design"
        if top == "reels" and ext == ".md":
            return "notes"
        if top == "characters" and ext in IMAGE_EXT:
            return "ref_image"
        if top in ("music", "sfx") and ext in MEDIA_AUDIO_EXT:
            return top
    if top == "images" and len(parts) == 3 and ext in IMAGE_EXT and STEM_RE.match(parts[1]):
        return "image"
    if top == "audio" and len(parts) == 3 and ext in AUDIO_EXT and STEM_RE.match(parts[1]):
        return "audio"
    return None


# ------------------------------------------------------------------ result
@dataclass
class Parsed:
    files: dict[str, str] = field(default_factory=dict)        # canonical path -> text (data + markdown)
    items: list[dict] = field(default_factory=list)            # P/X codes
    patch: bool = False                                        # no pack.yaml: merges into a pending pack
    mode: str = "none"                                         # bundle | labels | inline | none
    truncated: str | None = None                               # path of the file cut off (dropped)
    partial: str | None = None                                 # its text so far (continuation)
    head: str = ""                                             # text before the first marker (continuation)
    begin_version: int | None = None


def _fence_state(lines: list[str]) -> tuple[list[bool], list[bool]]:
    inside, fence = [], []
    state = False
    for ln in lines:
        if FENCE_RE.match(ln):
            fence.append(True)
            inside.append(False)
            state = not state
        else:
            fence.append(False)
            inside.append(state)
    return inside, fence


def _dedent(block: list[str], indent: int) -> str:
    out = []
    for ln in block:
        k = len(ln) - len(ln.lstrip(" "))
        out.append(ln[min(k, indent):])
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


def _pack_id_of(text: str):
    try:
        d, _d, _f = pack_yaml.load_lenient(text)
        return d.get("pack_id") if isinstance(d, dict) else None
    except pack_yaml.PackYamlError:
        return None


def _span_files(lines, marks, fence, inside, s, e, out: Parsed, truncated: bool):
    """Files of one BEGIN..END span (lines s+1 .. e-1)."""
    rng = range(s + 1, e)
    use_fence = any(fence[i] for i in rng)
    files: dict[str, str] = {}
    order: list[str] = []
    cur = None
    cur_ind = 0
    buf: list[str] = []
    head: list[str] = []
    closed_after_last = False

    def flush():
        if cur is None:
            return
        txt = _dedent(buf, cur_ind)
        if not txt.strip():
            out.items.append(item("W", "P09", f"{cur} is empty (ignored)", cur))
            return
        if cur in files:
            out.items.append(item("W", "P05", f"{cur} appears twice: the last one is used", cur))
        files[cur] = txt
        order.append(cur)

    has_file = any(marks[i] and marks[i][0] == "file" for i in rng)
    if not has_file:
        lab = _labelled_blocks(lines[s + 1:e], out)
        return lab, False
    for i in rng:
        mk = marks[i]
        if mk and mk[0] == "file":
            flush()
            cur, buf = mk[1], []
            cur_ind = len(lines[i]) - len(lines[i].lstrip(" "))
            closed_after_last = False
            continue
        if fence[i]:
            if cur is not None:
                closed_after_last = True
            continue
        if use_fence and not inside[i]:
            continue        # prose between code blocks
        if mk:
            continue
        if cur is None:
            head.append(lines[i])
        else:
            buf.append(lines[i])
    if truncated and cur is not None:
        if closed_after_last:
            out.items.append(item("W", "P02w", "The END marker is missing, but the code block was closed: "
                                               "the last file was kept", cur))
            truncated = False
        else:
            out.truncated = cur
            out.partial = "\n".join(buf)
            cur = None
    flush()
    out.head = "\n".join(head).strip("\n")
    return files, truncated


def _labelled_blocks(lines: list[str], out: Parsed) -> dict[str, str]:
    """Markerless multi-file answers: a heading / bold / label line naming an allowed pack path right before a
    fenced block, or a first-line comment `# file: pack.yaml` inside it, makes that block a file (F P01e)."""
    inside, fence = _fence_state(lines)
    files: dict[str, str] = {}
    i, n = 0, len(lines)
    while i < n:
        if fence[i]:
            j = i + 1
            while j < n and not fence[j]:
                j += 1
            body = lines[i + 1:j]
            label = None
            k = i - 1
            while k >= 0 and not lines[k].strip():
                k -= 1
            if k >= 0 and not inside[k] and not fence[k]:
                m = LABEL_RE.match(probe(lines[k]))
                if m:
                    label = clean_path(m.group(1))
            if body:
                m = COMMENT_LABEL_RE.match(body[0])
                if m:
                    label = label or clean_path(m.group(1))
                    body = body[1:]
            if label:
                txt = _dedent(body, min((len(b) - len(b.lstrip(" ")) for b in body if b.strip()), default=0))
                if label in files:
                    out.items.append(item("W", "P05", f"{label} appears twice: the last one is used", label))
                if txt.strip():
                    files[label] = txt
            i = j + 1
        else:
            i += 1
    if files:
        out.items.append(item("F", "P01e", "No %% markers: the labelled code blocks were read as files",
                              to=", ".join(files)))
    return files


def _fenced_or_all(lines: list[str]) -> str:
    inside, fence = _fence_state(lines)
    if any(fence):
        return "\n".join(ln for ln, ins in zip(lines, inside) if ins)
    return "\n".join(lines)


def parse_bundle(text: str) -> Parsed:
    """The whole pasted chat answer -> Parsed (files, P items, patch / truncated info)."""
    out = Parsed()
    if not isinstance(text, str):
        out.items.append(item("E", "P01", "Nothing to import"))
        return out
    if len(text.encode("utf-8", "replace")) > MAX_TEXT:
        out.items.append(item("E", "X02", f"The pasted text is larger than {MAX_TEXT // config.MB} MB"))
        return out
    if "\x00" in text:
        out.items.append(item("E", "X04", "The pasted text contains NUL bytes"))
        return out
    text, changed = normalise_text(text)
    if changed:
        out.items.append(item("F", "P07", "Text normalised (line ends, invisible spaces, tabs)"))
    lines = text.split("\n")
    marks = [marker(ln) for ln in lines]
    inside, fence = _fence_state(lines)
    nfile = sum(1 for m in marks if m and m[0] == "file")
    if nfile > MAX_SECTIONS:
        out.items.append(item("E", "X02", f"More than {MAX_SECTIONS} FILE sections in one paste"))
        return out
    begins = [i for i, m in enumerate(marks) if m and m[0] == "begin"]
    if not begins and not nfile:
        # markerless: labelled blocks, else one inline YAML / JSON document
        files = _labelled_blocks(lines, out)
        if files:
            out.mode = "labels"
            out.files = files
            out.patch = not any(path_kind(p) == "pack" for p in files)
            return out
        out.mode = "inline"
        out.head = _fenced_or_all(lines)
        return out
    if not begins:
        out.items.append(item("F", "P01b", "FILE markers without a BEGIN line: read as a patch"))
        out.mode = "bundle"
        out.patch = True
        files, _t = _span_files(lines, marks, fence, inside, -1, len(lines), out, truncated=False)
        out.files = files
        return out
    # spans
    spans = []
    for b in begins:
        e = next((j for j in range(b + 1, len(lines)) if marks[j] and marks[j][0] in ("end", "begin")), None)
        if e is not None and marks[e][0] == "end":
            spans.append((b, e, False))
        else:
            spans.append((b, e if e is not None else len(lines), True))
    out.mode = "bundle"
    out.begin_version = marks[spans[-1][0]][1]
    merged: dict[str, str] = {}
    have_pack = False
    pid = None
    for k, (s, e, trunc) in enumerate(spans):
        sub = Parsed()
        files, still_trunc = _span_files(lines, marks, fence, inside, s, e, sub, trunc and k == len(spans) - 1)
        out.items += sub.items
        if sub.truncated:
            out.truncated, out.partial = sub.truncated, sub.partial
        if k == 0:
            out.head = sub.head
        if "pack.yaml" in files or any(path_kind(p) == "pack" for p in files):
            pfile = next(p for p in files if path_kind(p) == "pack")
            this_id = _pack_id_of(files[pfile])
            if not have_pack:
                merged.update(files)
                have_pack, pid = True, this_id
            elif this_id == pid and not (set(files) & set(merged)):
                merged.update(files)
                out.items.append(item("F", "P06m", "Two bundles of one pack were merged (Part 1 / Part 2)"))
            else:
                merged = dict(files)
                pid = this_id
                out.items.append(item("W", "P06", "Several complete packs in one paste: the last one is used"))
        else:
            if merged:
                out.items.append(item("F", "P06m", "A later bundle without pack.yaml was merged as a patch"))
            merged.update(files)
        if marks[s][2]:
            out.patch = True
    out.files = merged
    if not any(path_kind(p) == "pack" for p in merged):
        out.patch = True
    if out.truncated:
        out.items.append(item("E", "P02", f"The answer was cut off inside {out.truncated}: that file was not "
                                          "read. Ask the AI to continue.", out.truncated))
    return out


def append_continuation(partial: str, cont: str) -> str:
    """A raw continuation pasted after a cut-off answer: glue it to the open file (Claude resumes mid-line)."""
    lines = cont.split("\n")
    for k, ln in enumerate(lines):          # nothing after an END marker; marker lines never join a file
        mk = marker(ln)
        if mk and mk[0] == "end":
            lines = lines[:k]
            break
    lines = [ln for ln in lines if not marker(ln)]
    inside, fence = _fence_state(lines)
    body = "\n".join(ln for ln, ins, f in zip(lines, inside, fence) if not f and (ins or not any(fence)))
    if not partial.endswith("\n") and body[:1] not in ("\n", " "):
        return partial + body
    return partial + ("" if partial.endswith("\n") else "\n") + body


# ------------------------------------------------------------------ zip
ZIP_ALLOWED = set(DATA_EXT) | set(IMAGE_EXT) | set(config.PACK_AUDIO_EXTS) | {".md", ".txt"}


def zip_files(zpath: Path, work: Path) -> tuple[dict[str, str], dict[str, Path], list[dict]]:
    """A v3 zip -> (data texts by canonical path, media files by canonical path, items). Unknown files are ignored
    (W X03); traversal, symlinks, bombs and case/normalisation collisions refuse the zip (UnsafeError)."""
    items: list[dict] = []
    infos = check_zip(zpath, ZIP_ALLOWED, ignore_unknown=True, unique_names=True)
    names = [i.filename for i in infos]
    all_names = []
    with zipfile.ZipFile(zpath) as zf:
        all_names = [i.filename for i in zf.infolist() if not i.is_dir()]
    ignored = [n for n in all_names if n not in names and not any(
        p in ("__MACOSX", ".DS_Store") or p.startswith("._") for p in PurePosixPath(n).parts)]
    for n in ignored[:20]:
        items.append(item("W", "X03", f"{n}: file type not used in a reel pack (ignored)", n))
    files = extract_zip(zpath, work, ZIP_ALLOWED, ignore_unknown=True, unique_names=True)
    rels = [PurePosixPath(f.relative_to(work).as_posix()) for f in files]
    tops = {r.parts[0] for r in rels if len(r.parts) > 1} | {"" for r in rels if len(r.parts) == 1}
    prefix = None
    known_tops = {"reels", "characters", "locations", "props", "images", "audio", "music", "sfx"}
    if len(tops) == 1 and "" not in tops and next(iter(tops)) not in known_tops:
        prefix = next(iter(tops))
    texts: dict[str, str] = {}
    media: dict[str, Path] = {}
    for f, r in zip(files, rels):
        if prefix:
            r = PurePosixPath(*r.parts[1:])
        if not r.parts:
            continue
        canon = clean_path(r.as_posix())
        kind = path_kind(canon)
        ext = r.suffix.lower()
        if kind in ("image", "audio", "music", "sfx", "ref_image"):
            media[canon] = f
            continue
        if ext in DATA_EXT or kind in ("design", "notes", "bundle") or (ext == ".md" and len(r.parts) == 1):
            if f.stat().st_size > pack_yaml.MAX_FILE:
                items.append(item("E", "X02", f"{r}: larger than {pack_yaml.MAX_FILE // 1024} KB", str(r)))
                continue
            try:
                t = f.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                items.append(item("E", "X04", f"{r}: not UTF-8 text", str(r)))
                continue
            if "\x00" in t:
                items.append(item("E", "X04", f"{r}: contains NUL bytes", str(r)))
                continue
            t, _c = normalise_text(t)
            if canon == "direction.md":
                canon = "reels/_direction.md"
            texts[canon] = t
            continue
        if ext in (".md", ".txt"):
            continue
        items.append(item("W", "X03", f"{r}: not a place for this file in a reel pack (ignored)", str(r)))
    return texts, media, items


def is_v3_zip(zpath: Path) -> bool:
    """pack.yaml with a reelpack key, or bundle.txt (top level or inside one wrapping folder)."""
    try:
        with zipfile.ZipFile(zpath) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            for i in infos:
                parts = PurePosixPath(i.filename).parts
                if not parts or len(parts) > 2:
                    continue
                name = parts[-1].lower()
                if name == "bundle.txt":
                    return True
                if name in ("pack.yaml", "pack.yml", "pack.json") and i.file_size <= pack_yaml.MAX_FILE:
                    with zf.open(i) as fh:
                        head = fh.read(pack_yaml.MAX_FILE).decode("utf-8", "replace")
                    if re.search(r"(^|[\s{,\"'])reelpack\s*[\"']?\s*:", head, re.M):
                        return True
    except (zipfile.BadZipFile, OSError):
        return False
    return False


__all__ = ["Parsed", "parse_bundle", "append_continuation", "zip_files", "is_v3_zip", "path_kind", "clean_path",
           "normalise_text", "clean_inline", "item", "UnsafeError"]
