"""Validate a .strings pack against the exact rules exDesktop's loader applies.

Mirrors Lang::FileParser::readKeyValue and ValueParser::readTag. Exits 0 when
the pack would load cleanly, 1 otherwise.

    python validate.py lang/zh_CN.strings
"""
import re
import sys

KEY_CHARS = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_#')
TAG_CHARS = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_')
LIMIT = 1024 * 1024


def strip_comments(text):
    return re.sub(r'/\*.*?\*/', '', text, flags=re.S)


def parse(text):
    errors = []
    pairs = []
    text = strip_comments(text)
    n = len(text)
    i = 0

    def skip_ws(i):
        while i < n and text[i] in ' \t\r\n':
            i += 1
        return i

    while True:
        i = skip_ws(i)
        if i >= n:
            break
        if text[i] != '"':
            errors.append('expected quote before key at %d' % i)
            break
        i += 1
        start = i
        while i < n and text[i] in KEY_CHARS:
            i += 1
        key = text[start:i]
        if i >= n or text[i] != '"':
            errors.append("expected quote after key name '%s'" % key)
            break
        i += 1
        i = skip_ws(i)
        if i >= n or text[i] != '=':
            errors.append("'=' expected in key '%s'" % key)
            break
        i = skip_ws(i + 1)
        if i >= n or text[i] != '"':
            errors.append("expected string after '=' in key '%s'" % key)
            break
        i += 1
        buf = []
        while i < n and text[i] != '"':
            ch = text[i]
            if ch == '\n':
                errors.append("unexpected end of string in key '%s'" % key)
                return pairs, errors
            if ch == '\\':
                if i + 1 >= n:
                    errors.append("unexpected end of file in key '%s'" % key)
                    return pairs, errors
                nxt = text[i + 1]
                if nxt in ('"', '\\'):
                    buf.append(nxt)
                    i += 2
                    continue
                if nxt == 'n':
                    buf.append('\n')
                    i += 2
                    continue
                buf.append(ch)
                i += 1
                continue
            buf.append(ch)
            i += 1
        if i >= n:
            errors.append("unexpected end of file in key '%s'" % key)
            break
        value = ''.join(buf)
        i = skip_ws(i + 1)
        if i >= n or text[i] != ';':
            errors.append("';' expected after value in key '%s'" % key)
            break
        i += 1
        pairs.append((key, value))
    return pairs, errors


def tag_problems(value):
    problems = []
    seen = set()
    idx = 0
    while True:
        pos = value.find('{', idx)
        if pos < 0:
            break
        end = value.find('}', pos + 1)
        if end < 0:
            problems.append('unterminated tag')
            break
        tag = value[pos + 1:end]
        if not tag:
            problems.append('empty tag')
        elif any(c not in TAG_CHARS for c in tag):
            problems.append('bad tag %r' % tag)
        if tag in seen:
            problems.append('repeated tag %r' % tag)
        seen.add(tag)
        idx = end + 1
    return problems


def main(path):
    raw = open(path, 'rb').read()
    problems = []
    if len(raw) >= LIMIT:
        problems.append('file is %d bytes, loader limit is %d' % (len(raw), LIMIT))
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        print('not valid UTF-8:', exc)
        return 1
    pairs, errors = parse(text)
    problems.extend(errors)

    counts = {}
    for key, _ in pairs:
        counts[key] = counts.get(key, 0) + 1
    dupes = [k for k, c in counts.items() if c > 1]
    if dupes:
        problems.append('%d duplicate keys, e.g. %s' % (len(dupes), dupes[:3]))

    bad_tags = 0
    for key, value in pairs:
        if tag_problems(value):
            bad_tags += 1
    if bad_tags:
        problems.append('%d values with invalid placeholders' % bad_tags)

    cjk = sum(1 for _, v in pairs if any('\u4e00' <= c <= '\u9fff' for c in v))
    print('file            :', path)
    print('bytes           :', len(raw), '(limit %d)' % LIMIT)
    print('entries         :', len(pairs))
    print('parse errors    :', len(errors))
    print('duplicate keys  :', len(dupes))
    print('invalid tags    :', bad_tags)
    print('values with CJK :', cjk, '/', len(pairs))

    if problems:
        print('\nPROBLEMS:')
        for p in problems[:20]:
            print('  -', p)
        print('\nRESULT: FAIL')
        return 1
    print('\nRESULT: PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'lang/zh_CN.strings'))
