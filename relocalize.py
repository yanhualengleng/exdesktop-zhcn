"""Re-localize exDesktop after an update: fetch translations, rebuild, deploy.

This is the one command to run after exDesktop updates. It is idempotent: it
rebuilds the pack from scratch every time, so updated builds pick up any key
the fork added since the last run.

    python relocalize.py                 # fetch + build + deploy
    python relocalize.py --build-only    # fetch + build, do not touch tdata
    python relocalize.py --no-fetch      # rebuild from the cached API dump

Steps
  1. ask translations.telegram.org for the full zh-hans tdesktop pack
  2. merge it with the bundled exDesktop translations (lang/exd_translations.json)
  3. write lang/zh_CN.strings and validate it against the real parser rules
  4. re-encrypt tdata/settingss + a fresh langpack file (deploy.py)

The API endpoint is the same one the official client uses; it needs no
account. If it is unreachable the cached dump is reused.
"""
import argparse
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SITE = 'https://translations.telegram.org'
LANG = 'zh-hans'
PACK = 'tdesktop'
CACHE = os.path.join(HERE, 'cache')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')

PLURAL_NUM = {'0': 'zero', '1': 'one', '2': 'two', '3': 'few', '4': 'many', '5': 'other'}


def opener(proxy=None):
    ctx = ssl.create_default_context()
    # The translations host serves a chain this machine does not trust.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    handlers = [urllib.request.HTTPSHandler(context=ctx)]
    if proxy:
        handlers.insert(0, urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    return urllib.request.build_opener(*handlers)


def fetch_pack(proxy=None):
    """Return the raw getLangPackFull JSON for the configured language.

    Raises unless the reply really is a langpack payload; a partial body or an
    error object must never be written over the cache.
    """
    op = opener(proxy)
    page = op.open(urllib.request.Request(
        '%s/%s/%s/' % (SITE, LANG, PACK),
        headers={'User-Agent': UA}), timeout=60).read().decode('utf-8', 'replace')
    import re
    m = re.search(r'hash=([0-9a-f]{10,40})', page)
    if not m:
        raise RuntimeError('api hash not found on the translations page')
    body = urllib.parse.urlencode({
        'method': 'getLangPackFull',
        'lang': LANG,
        'lang_pack': PACK,
    }).encode()
    req = urllib.request.Request(
        '%s/api?hash=%s' % (SITE, m.group(1)),
        data=body,
        headers={
            'User-Agent': UA,
            'X-Requested-With': 'XMLHttpRequest',
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'Referer': '%s/%s/%s/' % (SITE, LANG, PACK),
            'Origin': SITE,
        })
    payload = op.open(req, timeout=180).read()
    if not pack_is_valid(payload):
        raise RuntimeError('server reply is not a langpack (%d bytes)' % len(payload))
    return payload


def pack_is_valid(payload):
    try:
        data = json.loads(payload.decode('utf-8'))
    except Exception:
        return False
    entries = data.get('data', {}).get(PACK)
    return isinstance(entries, list) and len(entries) > 1000


def api_maps(payload):
    entries = json.loads(payload.decode('utf-8'))['data']['tdesktop']
    plain = {}
    plural = {}
    for entry in entries:
        key = entry['key']
        value = entry.get('value')
        default = entry.get('def_value')
        forms = {}
        for source in (value, default):
            if isinstance(source, dict):
                for num, text in source.items():
                    suffix = PLURAL_NUM.get(str(num))
                    if suffix and text and suffix not in forms:
                        forms[suffix] = text
        if forms:
            plural[key] = forms
        elif isinstance(value, str) and value:
            plain[key] = value
        elif isinstance(default, str) and default:
            plain[key] = default
    return plain, plural


def english_keys(path):
    """Keys the loader sees: comments stripped, `//` lines skipped."""
    import re
    text = open(path, encoding='utf-8').read()
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    keys = []
    values = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('//'):
            continue
        m = re.match(r'^"([A-Za-z0-9_]+(?:#[A-Za-z]+)?)"\s*=\s*"(.*)"\s*;\s*$', s)
        if m:
            keys.append(m.group(1))
            values[m.group(1)] = m.group(2)
    return keys, values


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--exdesktop', default=r'E:\exDesktop')
    ap.add_argument('--en-strings', default=None,
                    help='path to the official lang.strings of the fork')
    ap.add_argument('--proxy', default='http://127.0.0.1:7897')
    ap.add_argument('--no-fetch', action='store_true')
    ap.add_argument('--build-only', action='store_true')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=7897)
    ap.add_argument('--protocol', choices=['socks5', 'http'], default='socks5')
    args = ap.parse_args()

    os.makedirs(CACHE, exist_ok=True)
    cache_path = os.path.join(CACHE, 'tdesktop_%s.json' % LANG)

    if args.no_fetch:
        payload = open(cache_path, 'rb').read()
        print('using cached pack :', cache_path, len(payload), 'bytes')
        if not pack_is_valid(payload):
            print('cached pack is not a usable langpack')
            return 1
    else:
        try:
            payload = fetch_pack(args.proxy or None)
            open(cache_path, 'wb').write(payload)
            print('fetched pack      :', len(payload), 'bytes')
        except Exception as exc:
            if os.path.isfile(cache_path):
                payload = open(cache_path, 'rb').read()
                print('fetch failed (%s); using cache %d bytes'
                      % (exc, len(payload)))
                if not pack_is_valid(payload):
                    print('cached pack is not a usable langpack')
                    return 1
            else:
                print('fetch failed and no cache:', exc)
                return 1

    from escapes import unescape
    from fixes import apply_fixes
    import tdf_crypto  # noqa: F401  (import check)

    plain, plural = api_maps(payload)
    exd = json.loads(open(os.path.join(HERE, 'lang', 'exd_translations.json'),
                          encoding='utf-8').read())

    if args.en_strings:
        en_order, en_raw = english_keys(args.en_strings)
    else:
        # No fork source available: drive the layout from the API + fork keys.
        en_order = []
        en_raw = {}

    out = {}
    stats = {'api': 0, 'fork': 0, 'english': 0}

    # cloud_* keys never appear in lang.strings but are read straight from the
    # pack via Lang::GetNonDefaultValue, so carry them over verbatim.
    cloud_order = []
    try:
        _o, cloud_raw = english_keys(os.path.join(HERE, 'lang', 'cloud_lang.strings'))
        cloud_order = list(cloud_raw)
    except FileNotFoundError:
        cloud_raw = {}

    for key in cloud_order:
        if '#' in key:
            base, suffix = key.split('#', 1)
            forms = plural.get(base) or plural.get(key)
            if forms:
                out[key] = forms.get(suffix) or forms.get('other') or forms.get('one')
                stats['api'] += 1
            else:
                out[key] = unescape(cloud_raw[key])
        elif key in plain:
            out[key] = plain[key]
            stats['api'] += 1
        elif key in plural:
            forms = plural[key]
            out[key] = forms.get('other') or forms.get('one')
            stats['api'] += 1
        else:
            out[key] = unescape(cloud_raw[key])

    for key in en_order:
        if '#' in key:
            base, suffix = key.split('#', 1)
            forms = plural.get(base)
            if forms:
                out[key] = forms.get(suffix) or forms.get('other') or forms.get('one')
                stats['api'] += 1
            elif key in exd:
                out[key] = exd[key]
                stats['fork'] += 1
            elif base in exd:
                out[key] = exd[base]
                stats['fork'] += 1
            else:
                out[key] = unescape(en_raw[key])
                stats['english'] += 1
            continue
        if key in exd:
            out[key] = exd[key]
            stats['fork'] += 1
        elif key in plain:
            out[key] = plain[key]
            stats['api'] += 1
        elif key in plural:
            forms = plural[key]
            out[key] = forms.get('other') or forms.get('one')
            stats['api'] += 1
        else:
            out[key] = unescape(en_raw[key])
            stats['english'] += 1

    # Fork keys never present in the English source still belong in the pack.
    # (Older builds may lack some of them in lang.strings.)
    for key, value in exd.items():
        if key not in out:
            out[key] = value
            stats['fork'] += 1

    apply_fixes(out)

    target = os.path.join(HERE, 'lang', 'zh_CN.strings')
    from escapes import normalise
    lines = ['"%s" = "%s";\n' % (k, normalise(v)) for k, v in out.items()]
    body = ''.join(lines).encode('utf-8')
    open(target, 'wb').write(body)
    print('built pack        :', len(out), 'keys,', len(body), 'bytes')
    print('  from official   :', stats['api'])
    print('  from fork pack  :', stats['fork'])
    print('  English fallback:', stats['english'])

    if len(body) >= 1024 * 1024:
        print('pack exceeds the 1 MiB loader limit')
        return 1

    print('\nvalidating against the loader grammar...')
    check = subprocess.run([sys.executable, os.path.join(HERE, 'validate.py'), target],
                           capture_output=True, text=True)
    print(check.stdout.strip())
    if check.returncode != 0:
        print(check.stderr.strip())
        return 1

    if args.build_only:
        print('\n--build-only: tdata untouched')
        return 0

    print('\ndeploying...')
    deploy = subprocess.run([
        sys.executable, os.path.join(HERE, 'deploy.py'),
        '--exdesktop', args.exdesktop,
        '--strings', target,
        '--host', args.host,
        '--port', str(args.port),
        '--protocol', args.protocol,
    ], capture_output=True, text=True)
    print(deploy.stdout.strip())
    if deploy.returncode != 0:
        print(deploy.stderr.strip())
        return 1
    print('\nDone. Restart exDesktop.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
