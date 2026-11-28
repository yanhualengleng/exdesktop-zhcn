"""Build the serialized Lang::Instance byte stream and the encrypted file.

Mirrors Lang::Instance::serialize():
    QString   "#new"                        (kSerializeVersionTag)
    qint32    1                             (kSerializeVersion)
    QString   _id                           "#custom"
    QString   _pluralId                     "zh_CN"
    QString   _name
    QString   _nativeName
    qint32    _version                      0
    QString   _customFilePathAbsolute
    QString   _customFilePathRelative
    QByteArray _customFileContent
    qint32    _nonDefaultValues.size()
    <key,value pairs as QByteArray each>
    QByteArray base                         (empty)
"""
import struct
import sys

sys.path.insert(0, r'E:\chat\idm\zh_src')


def qstring(text):
    """QDataStream(Qt_5_1) QString: BE32 byte length + UTF-16BE."""
    if text is None:
        return struct.pack('>I', 0xFFFFFFFF)
    raw = text.encode('utf-16-be')
    return struct.pack('>I', len(raw)) + raw


def qba(data):
    if data is None:
        return struct.pack('>I', 0xFFFFFFFF)
    return struct.pack('>I', len(data)) + data


def qi32(value):
    return struct.pack('>i', value)


def build_langpack(entries, absolute_path, relative_path, file_content,
                   language_id='#custom', plural_id='zh_CN',
                   name='', native_name='', version=0):
    """`entries` is an ordered list of (key_bytes, value_bytes)."""
    out = []
    out.append(qstring('#new'))
    out.append(qi32(1))
    out.append(qstring(language_id))
    out.append(qstring(plural_id))
    out.append(qstring(name))
    out.append(qstring(native_name))
    out.append(qi32(version))
    out.append(qstring(absolute_path))
    out.append(qstring(relative_path))
    out.append(qba(file_content))
    out.append(qi32(len(entries)))
    for key, value in entries:
        out.append(qba(key))
        out.append(qba(value))
    out.append(qba(b''))
    return b''.join(out)


def read_langpack(data):
    """Inverse of build_langpack, for verification."""
    off = 0

    def rstr():
        nonlocal off
        (length,) = struct.unpack_from('>I', data, off)
        off += 4
        if length == 0xFFFFFFFF:
            return None
        text = data[off:off + length].decode('utf-16-be')
        off += length
        return text

    def rba():
        nonlocal off
        (length,) = struct.unpack_from('>I', data, off)
        off += 4
        if length == 0xFFFFFFFF:
            return None
        blob = data[off:off + length]
        off += length
        return blob

    def ri32():
        nonlocal off
        (v,) = struct.unpack_from('>i', data, off)
        off += 4
        return v

    result = {}
    result['tag'] = rstr()
    result['serialize_version'] = ri32()
    result['id'] = rstr()
    result['plural_id'] = rstr()
    result['name'] = rstr()
    result['native_name'] = rstr()
    result['version'] = ri32()
    result['custom_absolute'] = rstr()
    result['custom_relative'] = rstr()
    result['custom_content'] = rba()
    count = ri32()
    result['count'] = count
    pairs = []
    for _ in range(count):
        pairs.append((rba(), rba()))
    result['pairs'] = pairs
    result['base'] = rba()
    result['consumed'] = off
    return result
