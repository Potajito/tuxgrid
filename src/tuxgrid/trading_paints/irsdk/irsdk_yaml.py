"""
iRacing session-info YAML parser (vendored subset)

iRacing's session info string is a YAML-like document with quirks: cp1252
encoding (current builds) or UTF-8 (older builds), numbers with trailing units,
empty values, values containing commas/quotes/unbalanced brackets, plus blank
lines and YAML document markers ('---', '...') inside the string.

This module reproduces the preprocessing used by kutu/pyirsdk (which relies on
PyYAML) while replacing the PyYAML dependency with a small block-YAML subset
parser, so that no extra dependency is required.

Preprocessing is a faithful port of pyirsdk's `_parse_yaml`; scalar semantics
mirror PyYAML 1.1 SafeLoader behavior (PyYAML 6 resolver set), with the
timestamp implicit resolver removed (pyirsdk CustomYamlSafeLoader), so
date-like values stay strings.

Supported structure (what iRacing emits):

* block mappings ('key: value'), indentation by spaces
* block sequences ('- item') at the same or deeper indent as their parent key
* double/single-quoted scalars; plain scalars resolved as
  null / bool / int / float / string (see _parse_scalar)
"""

from __future__ import annotations

import re

__all__ = [
    "parse_session_info",
    "preprocess",
    "is_utf8_encoded",
]

# Preprocessing (port of pyirsdk _parse_yaml)

# cp1252 has 5 bytes with no Unicode mapping; PyYAML-safe substitute is a space
YAML_TRANSLATER = bytes.maketrans(b"\x81\x8D\x8F\x90\x9D", b"     ")

# From PyYAML yaml.reader.Reader.NON_PRINTABLE
NON_PRINTABLE = re.compile("[^\t\n\r\x20-\x7E\x85\xA0-\uD7FF\uE000-\uFFFD\u10000-\U0010ffff]")

# pyirsdk is_session_info_utf8 signature (older builds emit this exact prefix;
# current builds emit 'Encoding: ISO_8859_1' instead)
UTF8_SIGN = b"---\nWeekendInfo:\n Encoding: UTF8"

DRIVER_NAME_KEYS = "DriverSetupName|UserName|TeamName|AbbrevName|Initials"

_RE_QUOTED_VALUE = re.compile(r'(?P<key>^\s*\w+: )"(?P<value>.*)"$', re.M)
_RE_DRIVER_NAME_UTF8 = re.compile(r"(?P<key>(?:DriverSetupName): )(?P<value>.+)")
_RE_DRIVER_NAME = re.compile(rf"(?P<key>(?:{DRIVER_NAME_KEYS}): )(?P<value>.+)")
_RE_LEADING_COMMA = re.compile(r"(?P<key>\w+: )(?P<value>,.*)")


def is_utf8_encoded(raw: bytes) -> bool:
    """Whether session info string is UTF-8 encoded (old builds) or cp1252"""
    return raw.startswith(UTF8_SIGN)


def _escape_value(match: re.Match) -> str:
    """Replace 'key: value' with 'key: "value"', escaping quotes & backslashes"""
    return match.group("key") + '"%s"' % re.sub(r'(["\\])', r"\\\1", match.group("value"))


def preprocess(raw: bytes) -> str:
    """Convert raw session info bytes into parseable YAML text (pyirsdk-style)"""
    is_utf8 = is_utf8_encoded(raw)

    # Decode: translate unmappable cp1252 bytes, strip trailing nulls, remove
    # non-printable characters; fall back to cp1252 on decode failure
    try:
        yaml_src = NON_PRINTABLE.sub(
            "",
            raw.translate(None if is_utf8 else YAML_TRANSLATER)
            .rstrip(b"\x00")
            .decode("utf-8" if is_utf8 else "cp1252"),
        )
    except UnicodeDecodeError:
        yaml_src = NON_PRINTABLE.sub(
            "", raw.translate(YAML_TRANSLATER).rstrip(b"\x00").decode("cp1252")
        )

    # pyirsdk value quoting: escape double quotes & backslashes inside already
    # quoted values (utf-8 mode only), quote driver name values (unquoted names
    # may contain YAML-breaking characters), and quote values starting with a
    # comma (flow-sequence ambiguity)
    if is_utf8:
        yaml_src = _RE_QUOTED_VALUE.sub(_escape_value, yaml_src)
        yaml_src = _RE_DRIVER_NAME_UTF8.sub(_escape_value, yaml_src)
    else:
        yaml_src = _RE_DRIVER_NAME.sub(_escape_value, yaml_src)
    yaml_src = _RE_LEADING_COMMA.sub(_escape_value, yaml_src)

    return yaml_src


# YAML subset parser


class YAMLParseError(Exception):
    """Raised when the document does not conform to the supported subset"""


_BOOL_VALUES = {
    "true": True, "True": True, "TRUE": True,
    "false": False, "False": False, "FALSE": False,
    "yes": True, "Yes": True, "YES": True,
    "no": False, "No": False, "NO": False,
    "on": True, "On": True, "ON": True,
    "off": False, "Off": False, "OFF": False,
}

_NULL_VALUES = {"", "~", "null", "Null", "NULL"}

_RE_INT_DECIMAL = re.compile(r"^[-+]?[0-9][0-9_]*$")
_RE_INT_HEX = re.compile(r"^[-+]?0x[0-9a-fA-F_]+$")
_RE_INT_BIN = re.compile(r"^[-+]?0b[0-1_]+$")
_RE_INT_OCT_PREFIX = re.compile(r"^[-+]?0o[0-7_]+$")
_RE_INT_OCT_LEGACY = re.compile(r"^[-+]?0[0-7_]+$")  # YAML 1.1 legacy octal
_RE_FLOAT = re.compile(
    r"^[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?$"  # 81.48, 1., 1.5e-3
    r"|^[-+]?\.[0-9][0-9_]*(?:[eE][-+]?[0-9]+)?$"  # .5, .5e3
    r"|^[-+]?\.(?:inf|Inf|INF)$"
    r"|^\.(?:nan|NaN|NAN)$"
)

# PyYAML double-quoted scalar escapes
_ESCAPES = {
    "0": "\x00", "a": "\x07", "b": "\x08", "t": "\t", "\t": "\t",
    "n": "\n", "v": "\x0b", "f": "\x0c", "r": "\r", "e": "\x1b",
    " ": " ", '"': '"', "/": "/", "\\": "\\",
    "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}


def _decode_double_quoted(text: str) -> str:
    """Decode a double-quoted scalar starting with '"'; return raw text if unbalanced"""
    if len(text) < 2 or not text.endswith('"'):
        return text  # unbalanced; keep as-is
    out = []
    i = 1
    end = len(text) - 1
    while i < end:
        char = text[i]
        if char == "\\":
            i += 1
            esc = text[i]
            if esc == "x":
                out.append(chr(int(text[i + 1 : i + 3], 16)))
                i += 3
            elif esc == "u":
                out.append(chr(int(text[i + 1 : i + 5], 16)))
                i += 5
            elif esc == "U":
                out.append(chr(int(text[i + 1 : i + 9], 16)))
                i += 9
            else:
                out.append(_ESCAPES.get(esc, esc))
                i += 1
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _decode_single_quoted(text: str) -> str:
    """Decode a single-quoted scalar starting with "'"; '' -> "'"; raw text if unbalanced"""
    if len(text) < 2 or not text.endswith("'"):
        return text
    return text[1:-1].replace("''", "'")


def _parse_scalar(text: str):
    """Resolve a plain/quoted scalar value (PyYAML SafeLoader-like semantics)"""
    text = text.strip()
    if text.startswith("#"):  # whole value is a comment
        return None
    if len(text) >= 2 and text[0] == '"':
        return _decode_double_quoted(text)
    if len(text) >= 2 and text[0] == "'":
        return _decode_single_quoted(text)
    # Plain scalar: a ' #' sequence starts an inline comment
    comment_pos = text.find(" #")
    if comment_pos != -1:
        text = text[:comment_pos].rstrip()
    if text in _NULL_VALUES:
        return None
    if text in _BOOL_VALUES:
        return _BOOL_VALUES[text]
    if _RE_INT_DECIMAL.match(text):
        return int(text.replace("_", ""))
    if _RE_INT_HEX.match(text):
        return int(text.replace("_", ""), 16)
    if _RE_INT_BIN.match(text):
        return int(text.replace("_", ""), 2)
    if _RE_INT_OCT_PREFIX.match(text) or _RE_INT_OCT_LEGACY.match(text):
        return int(text.replace("_", ""), 8)
    if _RE_FLOAT.match(text):
        if text.lstrip("-+") in (".inf", ".Inf", ".INF"):
            return float("-inf" if text.startswith("-") else "inf")
        if text in (".nan", ".NaN", ".NAN"):
            return float("nan")
        return float(text.replace("_", ""))
    return text


def _parse_lines(yaml_src: str) -> list[tuple[int, str]]:
    """Split into (indent, content) pairs, skipping blank lines & document markers"""
    entries = []
    for line in yaml_src.splitlines():
        content = line.strip()
        if not content or content in ("---", "..."):
            continue
        entries.append((len(line) - len(line.lstrip(" ")), content))
    return entries


def _is_seq_line(content: str) -> bool:
    return content == "-" or content.startswith("- ")


class _Parser:
    """Recursive-descent parser for the block-YAML subset emitted by iRacing"""

    def __init__(self, entries: list[tuple[int, str]]):
        self._entries = entries
        self._index = 0

    def parse_document(self) -> dict | None:
        if not self._entries:
            return None
        indent, content = self._entries[0]
        if _is_seq_line(content):
            return self._parse_seq(indent)
        return self._parse_map(indent)

    def _parse_map(self, indent: int) -> dict:
        result = {}
        while self._index < len(self._entries):
            line_indent, content = self._entries[self._index]
            if line_indent < indent or _is_seq_line(content):
                break  # shallower line, or a sequence belonging to caller lookahead
            if line_indent > indent:
                raise YAMLParseError(f"unexpected indent: {content!r}")
            key, sep, rest = content.partition(":")
            if not sep:
                raise YAMLParseError(f"expected 'key: value', got {content!r}")
            key = key.strip()
            self._index += 1
            if rest.strip():
                result[key] = _parse_scalar(rest)
            else:
                result[key] = self._parse_empty_value(indent)
        return result

    def _parse_empty_value(self, indent: int):
        """Resolve the value of 'key:' by inspecting the next non-blank line.

        A deeper-indented line starts a nested block (map or sequence); a
        sequence at the same indent as the key is its value (YAML allows this);
        anything else means the key has no value (null).
        """
        if self._index >= len(self._entries):
            return None
        line_indent, content = self._entries[self._index]
        if line_indent > indent:
            if _is_seq_line(content):
                return self._parse_seq(line_indent)
            return self._parse_map(line_indent)
        if line_indent == indent and _is_seq_line(content):
            return self._parse_seq(indent)
        return None

    def _parse_seq(self, indent: int) -> list:
        items = []
        while self._index < len(self._entries):
            line_indent, content = self._entries[self._index]
            if line_indent != indent or not _is_seq_line(content):
                break
            item = content[2:] if content.startswith("- ") else ""
            self._index += 1
            if item.strip():
                if ":" in item:
                    # Mapping item starting on the dash line; continuation keys
                    # align with the first key column (dash indent + 2)
                    key, _, rest = item.partition(":")
                    key = key.strip()
                    item_indent = indent + 2
                    if rest.strip():
                        items.append({key: _parse_scalar(rest)})
                    else:
                        items.append({key: self._parse_empty_value(item_indent)})
                    items[-1].update(self._parse_map(item_indent))
                else:
                    items.append(_parse_scalar(item))
            else:
                # Bare dash: nested block (or null) follows on deeper lines
                if self._index < len(self._entries):
                    next_indent, next_content = self._entries[self._index]
                    if next_indent > indent:
                        if _is_seq_line(next_content):
                            items.append(self._parse_seq(next_indent))
                        else:
                            items.append(self._parse_map(next_indent))
                        continue
                items.append(None)
        return items


def parse_session_info(raw: bytes) -> dict | None:
    """Parse raw session info bytes into a dict; None on unsupported content"""
    try:
        parser = _Parser(_parse_lines(preprocess(raw)))
        return parser.parse_document()
    except (YAMLParseError, ValueError, IndexError):
        return None
