"""Escape handling for the tdesktop .strings format.

Lang::FileParser decodes exactly three sequences inside a value:
    \\" -> "        \\\\ -> \\        \\n -> newline
A real newline inside a value is a hard parse error.

The official lang.strings stores its escapes at the *file* level, so values
read with a lazy regex still carry the two-character sequences. The online
translation API hands back JSON, where "\\n" is already a real newline. The
translation chunks are a mix of both conventions.

Therefore every value is normalised to real characters on the way in
(unescape) and encoded exactly once on the way out (escape).
"""


def unescape(value):
    """Decode file-level escapes into real characters."""
    out = []
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        if ch == '\\' and i + 1 < n:
            nxt = value[i + 1]
            if nxt == '"':
                out.append('"')
                i += 2
                continue
            if nxt == '\\':
                out.append('\\')
                i += 2
                continue
            if nxt == 'n':
                out.append('\n')
                i += 2
                continue
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def escape(value):
    """Encode real characters into file-level escapes (single pass)."""
    out = []
    for ch in value:
        if ch == '\\':
            out.append('\\\\')
        elif ch == '"':
            out.append('\\"')
        elif ch == '\n':
            out.append('\\n')
        elif ch == '\r':
            continue
        else:
            out.append(ch)
    return ''.join(out)


def normalise(value):
    """Decode then re-encode, giving a canonical file-level representation."""
    return escape(unescape(value))
