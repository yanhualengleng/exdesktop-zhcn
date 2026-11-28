"""Deploy the Chinese language pack and the Clash proxy into exDesktop.

Everything is written through the application's own encrypted storage format,
so the app picks the changes up on next start with no dialogs.

Language
  * builds the serialized Lang::Instance blob with id "#custom"
  * stores the .strings text inline as _customFileContent, so the pack keeps
    working even if the .strings file is later moved or deleted
  * registers a langpack file under a fresh key and links it from settings

Proxy
  * rewrites the SettingsProxy frame inside dbiApplicationSettings to a
    SOCKS5 entry pointing at the configured host:port, mode = Enabled
  * Socks5 is the right type for Clash's mixed port
"""
import argparse
import os
import shutil
import struct
import sys
import time

sys.path.insert(0, r'E:\chat\idm\zh_src')
import tdf_crypto as tc
import langpack as lp
from escapes import unescape

PROXY_TYPE_SOCKS5 = 1
PROXY_TYPE_HTTP = 2
SETTINGS_MODE_ENABLED = 1
SETTINGS_MODE_SYSTEM = 0

TDF_APP_VERSION_ADDRESS = 4

# Backups go where this session definitely has write access.
BACKUP_ROOT = r'E:\chat\idm\exdesktop-backups'


# --------------------------------------------------------------------------
# QDataStream helpers
# --------------------------------------------------------------------------

def read_qba(data, off):
    (length,) = struct.unpack_from('>I', data, off)
    off += 4
    if length == 0xFFFFFFFF:
        return None, off
    return data[off:off + length], off + length


def write_qba(value):
    if value is None:
        return struct.pack('>I', 0xFFFFFFFF)
    return struct.pack('>I', len(value)) + value


def read_qstr(data, off):
    (length,) = struct.unpack_from('>I', data, off)
    off += 4
    if length == 0xFFFFFFFF:
        return None, off
    return data[off:off + length].decode('utf-16-be'), off + length


def write_qstr(value):
    if value is None:
        return struct.pack('>I', 0xFFFFFFFF)
    raw = value.encode('utf-16-be')
    return struct.pack('>I', len(raw)) + raw


def write_i32(value):
    return struct.pack('>i', value)


# --------------------------------------------------------------------------
# Settings walk
# --------------------------------------------------------------------------

def parse_settings(inner):
    """Split the decrypted settings payload into (block_id, value) records.

    Field widths mirror Local::writeSettings() exactly. Getting one width
    wrong desynchronises everything after it, so the sizes are spelled out:

        dbiThemeKey        quint64 day, quint64 night, quint32 nightMode
        dbiBackgroundKey   quint64 day, quint64 night          <-- two, not one
        dbiTileBackground  qint32 day, qint32 night
    """
    blocks = []
    pos = 0
    n = len(inner)
    while pos + 4 <= n:
        (bid,) = struct.unpack_from('>I', inner, pos)
        pos += 4
        if bid in (0x60, 0x5E):
            value, pos = read_qba(inner, pos)
            blocks.append((bid, value, 'qba'))
        elif bid == 0x23:
            value, pos = read_qstr(inner, pos)
            blocks.append((bid, value, 'qstr'))
        elif bid in (0x4E, 0x5A):
            (value,) = struct.unpack_from('>Q', inner, pos)
            pos += 8
            blocks.append((bid, value, 'u64'))
        elif bid == 0x61:
            value = struct.unpack_from('>QQ', inner, pos)   # two quint64
            pos += 16
            blocks.append((bid, value, 'u64x2'))
        elif bid == 0x54:
            value = struct.unpack_from('>QQI', inner, pos)  # 20 bytes
            pos += 20
            blocks.append((bid, value, 'theme'))
        elif bid == 0x55:
            value = struct.unpack_from('>ii', inner, pos)   # 8 bytes
            pos += 8
            blocks.append((bid, value, 'tile'))
        else:
            (value,) = struct.unpack_from('>i', inner, pos)
            pos += 4
            blocks.append((bid, value, 'i32'))
    return blocks


def serialize_settings(blocks):
    out = []
    for bid, value, kind in blocks:
        out.append(struct.pack('>I', bid))
        if kind == 'qba':
            out.append(write_qba(value))
        elif kind == 'qstr':
            out.append(write_qstr(value))
        elif kind == 'u64':
            out.append(struct.pack('>Q', value))
        elif kind == 'u64x2':
            out.append(struct.pack('>QQ', *value))
        elif kind == 'theme':
            out.append(struct.pack('>QQI', *value))
        elif kind == 'tile':
            out.append(struct.pack('>ii', *value))
        else:
            out.append(write_i32(value))
    return b''.join(out)


# --------------------------------------------------------------------------
# Proxy frame
# --------------------------------------------------------------------------

def build_proxy_entry(ptype, host, port, user='', password=''):
    return (write_i32(ptype) + write_qstr(host) + write_i32(port)
            + write_qstr(user) + write_qstr(password))


def build_proxy_frame(entries, mode, selected_index, try_ipv6=0,
                      use_for_calls=0, check_ip_warning=0,
                      rotation_enabled=0, rotation_timeout=10, prefs=()):
    out = [write_i32(1 if try_ipv6 else 0),
           write_i32(1 if use_for_calls else 0),
           write_i32(mode)]
    if selected_index is not None and 0 <= selected_index < len(entries):
        out.append(write_qba(build_proxy_entry(*entries[selected_index])))
    else:
        out.append(write_qba(None))
    out.append(write_i32(len(entries)))
    for entry in entries:
        out.append(write_qba(build_proxy_entry(*entry)))
    out.append(write_i32(1 if check_ip_warning else 0))
    out.append(write_i32(1 if rotation_enabled else 0))
    out.append(write_i32(rotation_timeout))
    out.append(write_i32(len(prefs)))
    for index in prefs:
        out.append(write_i32(index))
    return b''.join(out)


def replace_proxy_in_app_settings(app_settings, entries, mode, selected_index):
    """Find the proxy QByteArray and swap it for a new frame."""
    new_frame = build_proxy_frame(entries, mode, selected_index)
    for off in range(0, len(app_settings) - 4):
        (length,) = struct.unpack_from('>I', app_settings, off)
        if length == 0xFFFFFFFF or not (20 <= length <= 1024):
            continue
        if off + 4 + length > len(app_settings):
            continue
        candidate = app_settings[off + 4:off + 4 + length]
        if is_proxy_frame(candidate):
            return (app_settings[:off] + write_qba(new_frame)
                    + app_settings[off + 4 + length:]), True
    return app_settings, False


def is_proxy_frame(blob):
    try:
        off = 0
        (try_ipv6,) = struct.unpack_from('>i', blob, off); off += 4
        (use_for_calls,) = struct.unpack_from('>i', blob, off); off += 4
        (settings,) = struct.unpack_from('>i', blob, off); off += 4
        if try_ipv6 not in (0, 1) or use_for_calls not in (0, 1) or settings not in (0, 1, 2):
            return False
        (sel_len,) = struct.unpack_from('>I', blob, off); off += 4
        if sel_len == 0xFFFFFFFF:
            pass
        else:
            if sel_len > 512:
                return False
            off += sel_len
        (count,) = struct.unpack_from('>i', blob, off); off += 4
        if not (0 <= count <= 64):
            return False
        for _ in range(count):
            (elen,) = struct.unpack_from('>I', blob, off); off += 4
            if elen == 0xFFFFFFFF or elen > 1024:
                return False
            off += elen
        off += 12
        (pref_count,) = struct.unpack_from('>i', blob, off); off += 4
        if not (0 <= pref_count <= 64):
            return False
        off += 4 * pref_count
        return off == len(blob)
    except Exception:
        return False


# --------------------------------------------------------------------------
# Langpack file key
# --------------------------------------------------------------------------

def to_file_part(key):
    """FileKey -> 16 lowercase hex characters (same digits as ToFilePart)."""
    chars = []
    for _ in range(16):
        v = key & 0x0F
        chars.append(chr(ord('0') + v) if v < 10 else chr(ord('A') + v - 10))
        key >>= 4
    return ''.join(chars)


def pick_file_key(base_path):
    """Choose a random FileKey whose files do not collide on disk."""
    import random
    while True:
        key = random.getrandbits(64)
        if not key:
            continue
        name = to_file_part(key)
        if not any(os.path.exists(os.path.join(base_path, name + suffix))
                   for suffix in ('s', '0', '1')):
            return key


def remove_stale_langpacks(base_path, keep_name, key):
    """Delete only langpack files this tool created previously.

    Account data, caches and proxies also live in tdata under names that look
    like `<16 hex>s`, so a filename pattern is NOT a safe way to identify an
    old language pack. Instead a candidate must
      * be a TDF file,
      * decrypt with the current SettingsKey, and
      * parse as a Lang::Instance blob whose id is "#custom".
    Only then is it ours to delete.
    """
    import glob
    import re
    removed = []
    for path in glob.glob(os.path.join(base_path, '*')):
        name = os.path.basename(path)
        if name == keep_name:
            continue
        if not re.fullmatch(r'[0-9A-F]{16}s?', name):
            continue
        if not os.path.isfile(path):
            continue
        try:
            blob = open(path, 'rb').read()
            body, _version = tc.unwrap_tdf(blob)
            encrypted, _off = read_qba(body, 0)
            serialized, _off = read_qba(tc.decrypt_blob(encrypted, key), 0)
            parsed = lp.read_langpack(serialized)
            if parsed.get('id') == '#custom':
                os.remove(path)
                removed.append(name)
        except Exception:
            # Not ours, or not a langpack: leave it alone.
            continue
    return removed


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--exdesktop', default=r'E:\exDesktop')
    ap.add_argument('--strings', default=r'E:\chat\idm\zh_src\out\zh_CN.strings')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=7897)
    ap.add_argument('--protocol', choices=['socks5', 'http'], default='socks5')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    data_dir = os.path.join(args.exdesktop, 'tdata')
    settings_path = os.path.join(data_dir, 'settingss')
    if not os.path.isfile(settings_path):
        print('settings file not found:', settings_path)
        return 1

    strings_bytes = open(args.strings, 'rb').read()
    strings_text = strings_bytes.decode('utf-8')
    print('language pack      :', args.strings, len(strings_bytes), 'bytes')

    raw = open(settings_path, 'rb').read()
    body, app_version = tc.unwrap_tdf(raw)
    salt, off = read_qba(body, 0)
    enc, off = read_qba(body, off)
    key = tc.derive_key(salt)
    inner = tc.decrypt_blob(enc, key)
    print('settings decrypted :', len(inner), 'bytes, app version', app_version)

    blocks = parse_settings(inner)
    print('settings blocks    :', len(blocks))

    # The walk must consume the payload exactly. A wrong field width silently
    # shifts every later block and corrupts unrelated settings, so refuse to
    # continue unless the whole buffer was accounted for.
    consumed = len(serialize_settings(blocks))
    if consumed != len(inner):
        print('SETTINGS LAYOUT MISMATCH: walked %d of %d bytes'
              % (consumed, len(inner)))
        return 1
    if parse_settings(serialize_settings(blocks)) != blocks:
        print('SETTINGS ROUND-TRIP MISMATCH')
        return 1
    print('settings layout    : verified (%d bytes, %d blocks)'
          % (consumed, len(blocks)))

    # ---- language pack file -------------------------------------------------
    langpack_entries = []
    for line in strings_text.splitlines():
        s = line.strip()
        if not s or s.startswith('//') or s.startswith('*') or s.startswith('/*'):
            continue
        import re
        m = re.match(r'^"([A-Za-z0-9_]+(?:#[A-Za-z]+)?)"\s*=\s*"(.*)"\s*;\s*$', s)
        if not m:
            continue
        langpack_entries.append((m.group(1).encode('utf-8'),
                                 unescape(m.group(2)).encode('utf-8')))
    print('langpack entries   :', len(langpack_entries))

    absolute = os.path.abspath(args.strings)
    relative = os.path.relpath(absolute, os.getcwd())
    serialized = lp.build_langpack(
        langpack_entries, absolute, relative, strings_bytes)
    check = lp.read_langpack(serialized)
    assert check['count'] == len(langpack_entries), 'langpack roundtrip failed'
    assert check['consumed'] == len(serialized), 'langpack trailing bytes'
    print('langpack serialized:', len(serialized), 'bytes, verified')

    # Local::writeLangPack does `EncryptedDescriptor data(...); data.stream
    # << langpack;` so the encrypted plaintext is a QDataStream holding one
    # QByteArray, i.e. BE32(len) || serialized.
    langpack_blob = tc.encrypt_blob(write_qba(serialized), key)
    langpack_key = pick_file_key(data_dir)
    langpack_name = to_file_part(langpack_key)
    print('langpack file key  :', langpack_name)

    # ---- proxy --------------------------------------------------------------
    entry_type = PROXY_TYPE_SOCKS5 if args.protocol == 'socks5' else PROXY_TYPE_HTTP
    entries = [(entry_type, args.host, args.port, '', '')]
    new_app = None
    for bid, value, kind in blocks:
        if bid == 0x5E:
            replaced, ok = replace_proxy_in_app_settings(
                value, entries, SETTINGS_MODE_ENABLED, 0)
            if not ok:
                print('could not locate the proxy frame in dbiApplicationSettings')
                return 1
            new_app = replaced
            print('proxy frame        : replaced, %d -> %d bytes'
                  % (len(value), len(replaced)))
            break
    if new_app is None:
        print('dbiApplicationSettings block not found')
        return 1

    # ---- rewrite settings ---------------------------------------------------
    out_blocks = []
    have_lang_key = False
    for bid, value, kind in blocks:
        if bid == 0x5E:
            out_blocks.append((bid, new_app, 'qba'))
        elif bid == 0x4E:
            out_blocks.append((bid, langpack_key, 'u64'))
        else:
            out_blocks.append((bid, value, kind))
    if not any(bid == 0x4E for bid, _, _ in out_blocks):
        out_blocks.append((0x4E, langpack_key, 'u64'))
        have_lang_key = True

    new_inner = serialize_settings(out_blocks)
    # Sanity: the block list must round-trip before we touch the file.
    reparsed = parse_settings(new_inner)
    assert len(reparsed) == len(out_blocks), 'settings round-trip mismatch'
    print('settings rebuilt   :', len(inner), '->', len(new_inner), 'bytes'
          + (' (added dbiLangPackKey)' if have_lang_key else ''))

    new_enc = tc.encrypt_blob(new_inner, key)
    new_file = tc.wrap_tdf([salt, new_enc], app_version)

    # verify the new file before writing
    body2, ver2 = tc.unwrap_tdf(new_file)
    s2, o2 = read_qba(body2, 0)
    e2, o2 = read_qba(body2, o2)
    inner2 = tc.decrypt_blob(e2, tc.derive_key(s2))
    assert inner2 == new_inner, 'new settings do not decrypt back'
    print('new settings file  :', len(new_file), 'bytes, verified')

    if args.dry_run:
        print('\n[dry run] nothing written')
        return 0

    # Verify the langpack file we are about to write can be read back the way
    # Local::readLangPack does: TDF -> decrypt -> QDataStream >> QByteArray ->
    # fillFromSerialized.
    verify_file = tc.wrap_tdf([langpack_blob], app_version)
    vbody, _ = tc.unwrap_tdf(verify_file)
    venc, _ = read_qba(vbody, 0)
    vserialized, _ = read_qba(tc.decrypt_blob(venc, key), 0)
    assert vserialized == serialized, 'langpack file does not read back'
    vcheck = lp.read_langpack(vserialized)
    assert vcheck['id'] == '#custom', 'unexpected language id'
    assert vcheck['count'] == len(langpack_entries), 'langpack entry count changed'
    print('langpack file      :', len(verify_file), 'bytes, verified end-to-end')

    stamp = time.strftime('%Y%m%d-%H%M%S')
    backup_dir = os.path.join(BACKUP_ROOT, 'exdesktop-tdata-' + stamp)
    os.makedirs(backup_dir, exist_ok=True)
    shutil.copy2(settings_path, os.path.join(backup_dir, 'settingss'))
    print('backup             :', backup_dir)

    langpack_path = os.path.join(data_dir, langpack_name + 's')
    open(langpack_path, 'wb').write(
        tc.wrap_tdf([langpack_blob], app_version))
    print('langpack written   :', langpack_path)

    open(settings_path, 'wb').write(new_file)
    print('settings written   :', settings_path)

    stale = remove_stale_langpacks(data_dir, langpack_name + 's', key)
    if stale:
        print('stale langpacks    : removed', ', '.join(stale))
    else:
        print('stale langpacks    : none')

    print('\nDone. Start exDesktop; the UI should be Chinese and the proxy on.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
