"""Safe, predictable YAML / JSON reading for reel packs (docs/PACK_V3_SPEC.md 2.6).

* Data only: a SafeLoader subclass; explicit tags other than the plain YAML types are refused.
* YAML 1.2 core-schema scalars: only true/false are booleans, only plain decimals are numbers. `yes`, `no`, `on`,
  `off`, `1:30`, `010`, `08`, dates stay text (PyYAML's YAML 1.1 rules would turn them into True, 90, 8, dates).
* Anchors and aliases are refused (billion-laughs expansion, recursive aliases).
* At most MAX_DEPTH levels of nesting and MAX_NODES nodes per file; files over MAX_FILE bytes are refused.
* Duplicate keys: the last value wins and each duplicate is reported (an AI that writes `cast:` twice loses the
  first one silently with plain PyYAML).
* Text that starts with { or [ is tried as JSON first (some JSON is not valid YAML).
* repair_quotes(): the deterministic fix for the most common AI YAML error, a one-line text value with unescaped
  inner quotes or colons.
"""
from __future__ import annotations

import bisect
import json
import re

import yaml

MAX_FILE = 512 * 1024
MAX_DEPTH = 20
MAX_NODES = 50_000

ALLOWED_TAGS = {None, "!", "tag:yaml.org,2002:str", "tag:yaml.org,2002:int", "tag:yaml.org,2002:float",
                "tag:yaml.org,2002:bool", "tag:yaml.org,2002:null", "tag:yaml.org,2002:seq",
                "tag:yaml.org,2002:map"}


class PackYamlError(ValueError):
    def __init__(self, msg: str, line: int | None = None, column: int | None = None):
        super().__init__(msg)
        self.msg = msg
        self.line = line          # 1-based
        self.column = column      # 1-based


class _Loader(yaml.SafeLoader):
    def __init__(self, stream):
        super().__init__(stream)
        self._depth = 0
        self._nodes = 0
        self.duplicates: list[tuple[str, int]] = []

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            ev = self.peek_event()
            raise PackYamlError("anchors and aliases (& and *) are not allowed in a reel pack",
                                ev.start_mark.line + 1, ev.start_mark.column + 1)
        ev = self.peek_event()
        if getattr(ev, "anchor", None):
            raise PackYamlError("anchors and aliases (& and *) are not allowed in a reel pack",
                                ev.start_mark.line + 1, ev.start_mark.column + 1)
        tag = getattr(ev, "tag", None)
        if tag not in ALLOWED_TAGS:
            raise PackYamlError(f"YAML tag {tag!r} is not allowed (plain values only)",
                                ev.start_mark.line + 1, ev.start_mark.column + 1)
        self._depth += 1
        self._nodes += 1
        try:
            if self._depth > MAX_DEPTH:
                raise PackYamlError(f"nested more than {MAX_DEPTH} levels deep",
                                    ev.start_mark.line + 1, ev.start_mark.column + 1)
            if self._nodes > MAX_NODES:
                raise PackYamlError(f"more than {MAX_NODES} values in one file")
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _v in node.value:
            k = key_node.value if isinstance(key_node, yaml.ScalarNode) else None
            if k is not None:
                if k in seen:
                    self.duplicates.append((str(k), key_node.start_mark.line + 1))
                seen.add(k)
        return super().construct_mapping(node, deep=deep)


# core-schema implicit scalars (replace PyYAML's YAML 1.1 table)
_Loader.yaml_implicit_resolvers = {}
_Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
                              list("tTfF"))
_Loader.add_implicit_resolver("tag:yaml.org,2002:int", re.compile(r"^[-+]?(?:0|[1-9][0-9]*)$"),
                              list("-+0123456789"))
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[-+]?(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?|[0-9]+[eE][-+]?[0-9]+)$"),
    list("-+0123456789."))
_Loader.add_implicit_resolver("tag:yaml.org,2002:null", re.compile(r"^(?:~|null|Null|NULL|)$"),
                              ["~", "n", "N", ""])


def _check_tree(data) -> None:
    """Depth / node caps for JSON (iterative: no recursion on hostile input)."""
    stack = [(data, 1)]
    n = 0
    while stack:
        x, d = stack.pop()
        n += 1
        if n > MAX_NODES:
            raise PackYamlError(f"more than {MAX_NODES} values in one file")
        if d > MAX_DEPTH:
            raise PackYamlError(f"nested more than {MAX_DEPTH} levels deep")
        if isinstance(x, dict):
            stack.extend((v, d + 1) for v in x.values())
        elif isinstance(x, list):
            stack.extend((v, d + 1) for v in x)


def load(text: str) -> tuple[object, list[tuple[str, int]]]:
    """-> (data, duplicates [(key, line)]). Raises PackYamlError (with 1-based line/column when known)."""
    if len(text.encode("utf-8")) > MAX_FILE:
        raise PackYamlError(f"file is larger than {MAX_FILE // 1024} KB")
    s = text.lstrip()
    if s[:1] in ("{", "["):
        try:
            data = json.loads(s)
        except RecursionError:
            raise PackYamlError(f"nested more than {MAX_DEPTH} levels deep")
        except ValueError:
            data = None
        else:
            _check_tree(data)
            return data, []
    loader = _Loader(text)
    try:
        data = loader.get_single_data()
    except PackYamlError:
        raise
    except RecursionError:
        raise PackYamlError(f"nested more than {MAX_DEPTH} levels deep")
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
        problem = getattr(e, "problem", None) or str(e).splitlines()[0]
        raise PackYamlError(str(problem), (mark.line + 1) if mark else None, (mark.column + 1) if mark else None)
    finally:
        loader.dispose()
    return data, loader.duplicates


# ------------------------------------------------------------------ repairs (only tried after a parse error)
CURLY = {"“": '"', "”": '"', "„": '"', "″": '"', "‘": "'", "’": "'", "′": "'"}
TEXT_KEYS = ("text", "dialogue", "caption", "title", "direction", "say", "logline", "hook", "prompt",
             "personality", "name", "role", "negative", "notes", "ref_note", "summary")
_TEXT_LINE = re.compile(r"^(\s*(?:-\s+)?)(" + "|".join(TEXT_KEYS) + r"|hindi|english|hinglish)(\s*:\s+)(.+?)\s*$")


def fix_curly(text: str) -> str:
    return "".join(CURLY.get(ch, ch) for ch in text)


def _needs_quote_fix(val: str) -> bool:
    if val[:1] in ("|", ">", "{", "[", "&", "*", "!"):
        return False
    if val[:1] == '"':
        body = val[1:-1] if val.endswith('"') and len(val) > 1 else val[1:]
        return bool(re.search(r'(?<!\\)"', body)) or not val.endswith('"') or len(val) == 1
    if val[:1] == "'":
        body = val[1:-1] if val.endswith("'") and len(val) > 1 else val[1:]
        return bool(re.search(r"(?<!')'(?!')", body)) or not val.endswith("'") or len(val) == 1
    return ": " in val or " #" in val or val.endswith(":")


def _intended(val: str) -> str:
    if val[:1] == '"':
        body = val[1:-1] if val.endswith('"') and len(val) > 1 else val[1:]
        return body.replace('\\"', '"')
    if val[:1] == "'":
        body = val[1:-1] if val.endswith("'") and len(val) > 1 else val[1:]
        return body.replace("''", "'")
    return val


def repair_quotes(text: str) -> tuple[str, list[int]]:
    """Re-quote one-line text values (text:, dialogue:, caption:, title:, direction:, say:, ...) whose quotes or
    colons break YAML, as one safe double-quoted string. -> (text, 1-based lines changed)."""
    out, changed = [], []
    for n, line in enumerate(text.split("\n"), 1):
        m = _TEXT_LINE.match(line)
        if m and _needs_quote_fix(m.group(4)):
            fixed = json.dumps(_intended(m.group(4)), ensure_ascii=False)
            out.append(f"{m.group(1)}{m.group(2)}{m.group(3)}{fixed}")
            changed.append(n)
        else:
            out.append(line)
    return "\n".join(out), changed


# curly quotes that a chat UI or a word processor put where YAML / JSON quotes belong (R20a)
DQ_OPEN = "\u201c\u201d\u201e\u201f\u2033"        # “ ” „ ‟ ″ (some autocorrect flips the direction)
DQ_CLOSE = "\u201d\u201c\u2033\u201f"
SQ_OPEN = "\u2018\u201b"                         # ‘ ‛
SQ_CLOSE = "\u2019"                               # ’ (also the apostrophe: only a delimiter in a closing position)
_OPEN_BEFORE = re.compile(r"(?:^\s*(?:-\s+)*|:\s+|[\[{,]\s*|(?:^|\s)-\s+)$")
_CLOSE_AFTER = re.compile(r"(?:\s*(?:$|[,\]}]|:(?:\s|$))|\s+#)")
_BLOCK_START = re.compile(r"(?:^|:\s+|-\s+)[|>][+-]?[0-9]?\s*(?:#.*)?$")


def _straight_end(line: str, i: int) -> int:
    """Index after the straight-quoted YAML string that starts at line[i] (or len(line) when it is not closed)."""
    q = line[i]
    j = i + 1
    while j < len(line):
        if q == '"' and line[j] == "\\":
            j += 2
            continue
        if line[j] == q:
            if q == "'" and j + 1 < len(line) and line[j + 1] == "'":
                j += 2
                continue
            return j + 1
        j += 1
    return len(line)


_OPEN_TAIL = re.compile(r"(?::\s+|[\[{,]\s*|\s-\s+)$")
_INDENT_ONLY = re.compile(r"^\s*(?:-\s+)*$")


def _fix_line(line: str) -> tuple[str, int]:
    """Linear in the line length (a hostile 512 KB line must not take minutes): closing positions are found once and
    looked up with bisect; the opening context is read from a short tail of what was written so far."""
    if not any(c in line for c in DQ_OPEN + SQ_OPEN):
        return line, 0
    closers = {}
    for kind, chars in (("d", DQ_CLOSE), ("s", SQ_CLOSE)):
        closers[kind] = [k for k, c in enumerate(line) if c in chars and _CLOSE_AFTER.match(line, k + 1)]
    out: list[str] = []
    n, i, blank = 0, 0, True                  # blank: only indentation / list dashes written so far

    def opening_context() -> bool:
        if blank:
            return bool(_INDENT_ONLY.match("".join(out)))
        return bool(_OPEN_TAIL.search("".join(out[-40:])[-40:]))
    while i < len(line):
        ch = line[i]
        if ch in "\"'" and opening_context():
            j = _straight_end(line, i)                  # a straight-quoted string: copied as it is
            out.append(line[i:j])
            blank = False
            i = j
            continue
        if ch == "#" and (i == 0 or line[i - 1] in " \t"):
            out.append(line[i:])                         # a comment
            break
        kind = "d" if ch in DQ_OPEN else "s" if ch in SQ_OPEN else None
        if kind and opening_context():
            lst = closers[kind]
            pos = bisect.bisect_right(lst, i)
            if pos < len(lst):
                j = lst[pos]
                out.append(json.dumps(line[i + 1:j], ensure_ascii=False))
                n += 1
                blank = False
                i = j + 1
                continue
        out.append(ch)
        if blank and ch not in " \t-":
            blank = False
        i += 1
    return "".join(out), n


def fix_curly_delims(text: str) -> tuple[str, int]:
    """Curly quotes used AS YAML / JSON quotes (`title: “Metro”`, `[“a, b”, “c”]`, `{color: “1b1214”}`,
    `{“reelpack”: 3}`) -> straight double-quoted strings. Curly quotes inside a text (`“He said “hi” loudly”`),
    apostrophes, straight-quoted strings, comments and block scalars (`direction: |`) are left alone.
    -> (text, number of quoted values replaced). Always run before parsing: curly-quoted YAML usually PARSES (as
    text with literal quote marks) and would otherwise lose colours, times, beep words and list items silently."""
    if not any(c in text for c in DQ_OPEN + SQ_OPEN):
        return text, 0
    out, total = [], 0
    block = None                                         # indent of the key line of an open block scalar
    for line in text.split("\n"):
        ind = len(line) - len(line.lstrip(" "))
        if block is not None:
            if not line.strip() or ind > block:
                out.append(line)
                continue
            block = None
        fixed, n = _fix_line(line)
        total += n
        out.append(fixed)
        if _BLOCK_START.search(fixed.rstrip()):
            block = ind
    return "\n".join(out), total


def _unwrap_curly(data) -> tuple[object, int]:
    """A whole text value still wrapped in curly quotes (“Riya”) -> Riya. -> (data, count)."""
    n = 0

    def un(x):
        nonlocal n
        if isinstance(x, str) and len(x) >= 2 and ((x[0] in DQ_OPEN and x[-1] in DQ_CLOSE)
                                                   or (x[0] in SQ_OPEN and x[-1] in SQ_CLOSE)):
            inner = x[1:-1]
            if not any(c in inner for c in DQ_OPEN):     # `“a” and “b”` is a text with quotes, not a wrapped one
                n += 1
                return inner.strip()
        if isinstance(x, dict):
            return {un(k): un(v) for k, v in x.items()}
        if isinstance(x, list):
            return [un(v) for v in x]
        return x
    return un(data), n


def load_lenient(text: str) -> tuple[object, list[tuple[str, int]], list[str]]:
    """Curly-quote delimiters fixed, load(), then the full curly-quote retry, then the quote repair.
    -> (data, duplicates, fixes applied). Raises the ORIGINAL PackYamlError when nothing helps."""
    text, n_curly = fix_curly_delims(text)
    pre = [f"curly quotes used as YAML quotes were replaced with straight quotes ({n_curly} value"
           f"{'s' if n_curly != 1 else ''})"] if n_curly else []

    def done(d, dups, fixes):
        d, m = _unwrap_curly(d)
        if m:
            fixes = fixes + [f"curly quotes around {m} text value{'s' if m != 1 else ''} removed"]
        return d, dups, fixes
    try:
        d, dups = load(text)
        return done(d, dups, pre)
    except PackYamlError as first:
        if "not allowed" in first.msg or "larger than" in first.msg or "nested" in first.msg \
                or "more than" in first.msg:
            raise
        err = first
    attempts = []
    t1 = fix_curly(text)
    if t1 != text:
        attempts.append((t1, ["curly quotes replaced"]))
    t2, lines = repair_quotes(t1)
    if lines:
        attempts.append((t2, (["curly quotes replaced"] if t1 != text else [])
                         + [f"quotes repaired on line{'s' if len(lines) > 1 else ''} "
                            + ", ".join(map(str, lines[:8]))]))
    for t, fixes in attempts:
        try:
            d, dups = load(t)
            return done(d, dups, pre + fixes)
        except PackYamlError:
            continue
    raise err


def dump(data) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)
