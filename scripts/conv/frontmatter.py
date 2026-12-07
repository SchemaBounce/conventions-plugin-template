"""Minimal YAML-subset frontmatter parser (standard library only).

Supported: `key: value`, `key: [a, b]`, and one level of `metadata:` map.
Anything else raises FrontmatterError naming the line. Text that real YAML
readers reject (an unquoted ': ' or ' #', anchors, tags, unterminated quotes)
is refused too, so what passes here also loads in a YAML-based tool.
"""
import re

NESTED_KEYS = {"metadata"}
BOOL_KEYS = {"always"}
BAD_START = set("&*!%@`|>{")
DQ_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/"}


class FrontmatterError(ValueError):
    pass


def _quoted(s, n):
    """Parse a quoted scalar at the start of s. Return (value, rest)."""
    q = s[0]
    out = []
    i = 1
    while i < len(s):
        c = s[i]
        if q == '"' and c == "\\":
            if i + 1 >= len(s) or s[i + 1] not in DQ_ESCAPES:
                raise FrontmatterError(f"line {n}: unsupported escape in double-quoted value")
            out.append(DQ_ESCAPES[s[i + 1]])
            i += 2
            continue
        if q == "'" and c == "'":
            if s[i + 1:i + 2] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), s[i + 1:]
        if q == '"' and c == '"':
            return "".join(out), s[i + 1:]
        out.append(c)
        i += 1
    raise FrontmatterError(f"line {n}: unterminated quote")


def _after_quote(rest, n):
    rest = rest.strip()
    if rest and not rest.startswith("#"):
        raise FrontmatterError(f"line {n}: unexpected text after the closing quote")


def _plain(s, n, in_list=False):
    s = s.strip()
    if not s:
        raise FrontmatterError(f"line {n}: empty value")
    if s[0] in BAD_START:
        raise FrontmatterError(f"line {n}: a value cannot start with '{s[0]}' unless it is quoted")
    if ": " in s or s.endswith(":"):
        raise FrontmatterError(f"line {n}: unquoted value contains ':'; put it in quotes")
    if " #" in s:
        raise FrontmatterError(f"line {n}: unquoted value contains ' #'; put it in quotes")
    if in_list and any(c in s for c in "[]{}"):
        raise FrontmatterError(f"line {n}: brackets inside a list item must be quoted")
    return s


def _scalar(v, n, key=None):
    v = v.strip()
    if v[0] in "\"'":
        val, rest = _quoted(v, n)
        _after_quote(rest, n)
        return val
    s = _plain(v, n)
    if key in BOOL_KEYS and s in ("true", "false"):
        return s == "true"
    return s


def _inline_list(v, n):
    """Parse '[a, "b,c"]' with a quote-aware scanner."""
    v = v.strip()
    if not v.endswith("]"):
        raise FrontmatterError(f"line {n}: unterminated list")
    s = v[1:-1].strip()
    items = []
    while s:
        if s[0] in "\"'":
            val, rest = _quoted(s, n)
            rest = rest.strip()
            if rest and not rest.startswith(","):
                raise FrontmatterError(f"line {n}: expected ',' after a quoted list item")
        else:
            idx = s.find(",")
            raw, rest = (s, "") if idx < 0 else (s[:idx], s[idx:])
            val = _plain(raw, n, in_list=True)
        items.append(val)
        rest = rest.strip()
        if rest.startswith(","):
            s = rest[1:].strip()
            if not s:
                raise FrontmatterError(f"line {n}: empty list item")
        else:
            s = rest
    return items


def parse_frontmatter(text):
    """Return (dict, body). No frontmatter returns ({}, text)."""
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}, text
    lines = text.split("\n")
    end = None
    for i in range(1, len(lines)):
        if lines[i] == "---":
            end = i
            break
    if end is None:
        raise FrontmatterError("line 1: frontmatter is not closed with ---")
    data = {}
    current_map = None
    for idx in range(1, end):
        n = idx + 1
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t":
            if current_map is None:
                raise FrontmatterError(f"line {n}: unexpected indentation")
            m = re.match(r"^[ \t]+([A-Za-z0-9_.-]+):[ \t]*(.*)$", line)
            if not m or not m.group(2).strip() or m.group(2).strip()[0] in "[{":
                raise FrontmatterError(f"line {n}: only 'key: value' is allowed inside metadata")
            data[current_map][m.group(1)] = _scalar(m.group(2), n)
            continue
        current_map = None
        m = re.match(r"^([A-Za-z0-9_-]+):[ \t]*(.*)$", line)
        if not m:
            raise FrontmatterError(f"line {n}: cannot parse '{line}'")
        key, val = m.group(1), m.group(2).strip()
        if key in data:
            raise FrontmatterError(f"line {n}: duplicate key '{key}'")
        if val == "":
            if key in NESTED_KEYS:
                data[key] = {}
                current_map = key
                continue
            raise FrontmatterError(f"line {n}: nested map or block list under '{key}' is only allowed for metadata")
        if val[0] == "[":
            data[key] = _inline_list(val, n)
        else:
            data[key] = _scalar(val, n, key)
    return data, "\n".join(lines[end + 1:])
