"""exDesktop local-storage crypto, faithfully re-implemented.

Mirrors Telegram/SourceFiles/storage/details/storage_file_utilities.cpp and
Telegram/SourceFiles/mtproto/mtproto_auth_key.cpp.

  key      : PKCS5_PBKDF2_HMAC_SHA1(passcode="", salt, iter=4, dkLen=256)
             -> MTP::AuthKey::Data is std::array<gsl::byte, 256>
  file     : b"TDF$" + qint32(AppVersion) + <QDataStream body>
             + md5(body || LE32(len(body)) || LE32(version) || magic)[:16]
  body     : one or more QDataStream QByteArray records, each BE32(len)+bytes
  blob     : 16-byte SHA1 + AES-256-IGE ciphertext
  IGE keys : prepareAES_oldmtp(key128 = SHA1(plain)[:16], send=False)

The inner plaintext of an encrypted blob is a QDataStream payload whose first
four bytes are a little-endian length prefix (PrepareEncrypted overwrites the
reserved prefix with the total buffer size).
"""
import ctypes
import hashlib
import os
import struct

LIBCRYPTO_CANDIDATES = [
    r'E:\exDesktop\python\libcrypto-3.dll',
    r'C:\Program Files\Git\ucrt64\bin\libcrypto-3-x64.dll',
    r'C:\Windows\System32\libcrypto.dll',
]

NO_PWD_ITERATIONS = 4
WITH_PWD_ITERATIONS = 4000
SALT_SIZE = 32
AUTH_KEY_SIZE = 256
TDF_MAGIC = b'TDF$'


def _load_libcrypto():
    for path in LIBCRYPTO_CANDIDATES:
        if os.path.isfile(path):
            try:
                return ctypes.CDLL(path), path
            except OSError:
                continue
    raise RuntimeError('libcrypto not found')


_lib, _lib_path = _load_libcrypto()

_lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
_lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
_lib.EVP_aes_256_ecb.restype = ctypes.c_void_p
_lib.EVP_CipherInit_ex.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
_lib.EVP_CipherInit_ex.restype = ctypes.c_int
_lib.EVP_CIPHER_CTX_set_padding.argtypes = [ctypes.c_void_p, ctypes.c_int]
_lib.EVP_CIPHER_CTX_set_padding.restype = ctypes.c_int
_lib.EVP_CipherUpdate.argtypes = [
    ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int),
    ctypes.c_char_p, ctypes.c_int]
_lib.EVP_CipherUpdate.restype = ctypes.c_int


def _aes_ecb(key, encrypt):
    ctx = _lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise RuntimeError('EVP_CIPHER_CTX_new failed')
    cipher = _lib.EVP_aes_256_ecb()
    if not cipher:
        raise RuntimeError('EVP_aes_256_ecb unavailable')
    if not _lib.EVP_CipherInit_ex(ctx, cipher, None, key, None, 1 if encrypt else 0):
        raise RuntimeError('EVP_CipherInit_ex failed')
    _lib.EVP_CIPHER_CTX_set_padding(ctx, 0)
    return ctx


def _aes_block(ctx, block):
    out = ctypes.create_string_buffer(32)
    outlen = ctypes.c_int(0)
    if not _lib.EVP_CipherUpdate(ctx, out, ctypes.byref(outlen), block, 16):
        raise RuntimeError('EVP_CipherUpdate failed')
    return out.raw[:16]


def aes_ige_encrypt(key, iv, data):
    """AES-256-IGE encryption.

    IGE (Infinite Garble Extension):
        C_i = E(P_i XOR C_{i-1}) XOR P_{i-1}
    with C_0 = iv[0:16] and P_0 = iv[16:32].
    """
    assert len(key) == 32 and len(iv) == 32
    assert len(data) % 16 == 0
    ctx = _aes_ecb(key, True)
    try:
        c_prev, p_prev = iv[:16], iv[16:32]
        out = bytearray()
        for off in range(0, len(data), 16):
            p_i = data[off:off + 16]
            c_i = bytes(a ^ b for a, b in zip(_aes_block(ctx, bytes(
                x ^ y for x, y in zip(p_i, c_prev))), p_prev))
            out += c_i
            c_prev, p_prev = c_i, p_i
        return bytes(out)
    finally:
        _lib.EVP_CIPHER_CTX_free(ctx)


def aes_ige_decrypt(key, iv, data):
    """AES-256-IGE decryption.

        P_i = D(C_i XOR P_{i-1}) XOR C_{i-1}
    """
    assert len(key) == 32 and len(iv) == 32
    assert len(data) % 16 == 0
    ctx = _aes_ecb(key, False)
    try:
        c_prev, p_prev = iv[:16], iv[16:32]
        out = bytearray()
        for off in range(0, len(data), 16):
            c_i = data[off:off + 16]
            p_i = bytes(a ^ b for a, b in zip(_aes_block(ctx, bytes(
                x ^ y for x, y in zip(c_i, p_prev))), c_prev))
            out += p_i
            c_prev, p_prev = c_i, p_i
        return bytes(out)
    finally:
        _lib.EVP_CIPHER_CTX_free(ctx)


def derive_key(salt, passcode=b''):
    """CreateLegacyLocalKey: PBKDF2-HMAC-SHA1, 256-byte output."""
    assert len(salt) == SALT_SIZE
    iterations = NO_PWD_ITERATIONS if not passcode else WITH_PWD_ITERATIONS
    return hashlib.pbkdf2_hmac('sha1', passcode, salt, iterations, AUTH_KEY_SIZE)


def prepare_aes_oldmtp(local_key, msg_key):
    """AuthKey::prepareAES_oldmtp(msgKey, aesKey, aesIV, send=False) -> x = 8."""
    assert len(local_key) == AUTH_KEY_SIZE
    assert len(msg_key) == 16
    x = 8
    sha1_a = hashlib.sha1(msg_key + local_key[x:x + 32]).digest()
    sha1_b = hashlib.sha1(
        local_key[32 + x:48 + x] + msg_key + local_key[48 + x:64 + x]).digest()
    sha1_c = hashlib.sha1(local_key[64 + x:96 + x] + msg_key).digest()
    sha1_d = hashlib.sha1(msg_key + local_key[96 + x:128 + x]).digest()
    aes_key = sha1_a[0:8] + sha1_b[8:20] + sha1_c[4:16]
    aes_iv = sha1_a[8:20] + sha1_b[0:8] + sha1_c[16:20] + sha1_d[0:8]
    return aes_key, aes_iv


def qba(data):
    """QDataStream(Qt_5_1) QByteArray: BE32 length (0xFFFFFFFF = null) + bytes."""
    if data is None:
        return struct.pack('>I', 0xFFFFFFFF)
    return struct.pack('>I', len(data)) + data


def read_qba(data, offset=0):
    """Read one QDataStream QByteArray from `data`; returns (value, new_offset)."""
    (length,) = struct.unpack_from('>I', data, offset)
    offset += 4
    if length == 0xFFFFFFFF:
        return None, offset
    return data[offset:offset + length], offset + length


def encrypt_blob(content, auth_key):
    """PrepareEncrypted + aesEncryptLocal.

    `content` is the QDataStream body of the inner payload (for a single
    QByteArray that is BE32(len) + bytes).

    PrepareEncrypted works on the EncryptedDescriptor buffer, whose first
    four bytes are reserved for a length prefix, so the encrypted plaintext
    is:  LE32(total) || content || random padding
    where total = 4 + len(content) and the buffer is padded to a multiple
    of 16 with random bytes.

    Returns sha1(16) || ciphertext.
    """
    total = 4 + len(content)
    full = total
    if full & 0x0F:
        full += 0x10 - (full & 0x0F)
    buf = bytearray(struct.pack('<I', total) + content)
    buf.extend(os.urandom(full - total))
    to_encrypt = bytes(buf)
    key128 = hashlib.sha1(to_encrypt).digest()[:16]
    aes_key, aes_iv = prepare_aes_oldmtp(auth_key, key128)
    return key128 + aes_ige_encrypt(aes_key, aes_iv, to_encrypt)


def decrypt_blob(blob, auth_key):
    """Mirror DecryptLocal -> the inner content bytes."""
    if len(blob) <= 16 or len(blob) % 16:
        raise ValueError('bad encrypted part size: %d' % len(blob))
    key128 = blob[:16]
    cipher = blob[16:]
    aes_key, aes_iv = prepare_aes_oldmtp(auth_key, key128)
    plain = aes_ige_decrypt(aes_key, aes_iv, cipher)
    if hashlib.sha1(plain).digest()[:16] != key128:
        raise ValueError('bad decrypt key / checksum mismatch')
    data_len = struct.unpack_from('<I', plain, 0)[0]
    if data_len > len(plain) or data_len < 4:
        raise ValueError('bad decrypted length %d' % data_len)
    return plain[4:data_len]


def wrap_tdf(records, app_version):
    """Build a TDF file from a list of QByteArray records."""
    body = b''.join(qba(r) for r in records)
    md5 = hashlib.md5()
    md5.update(body)
    md5.update(struct.pack('<i', len(body)))
    md5.update(struct.pack('<i', app_version))
    md5.update(TDF_MAGIC)
    return TDF_MAGIC + struct.pack('<i', app_version) + body + md5.digest()[:16]


def unwrap_tdf(blob):
    """Mirror ReadFile: verify magic/version/md5, return (body, version)."""
    if blob[:4] != TDF_MAGIC:
        raise ValueError('bad TDF magic')
    version = struct.unpack_from('<i', blob, 4)[0]
    rest = blob[8:]
    data_size = len(rest) - 16
    if data_size < 0:
        raise ValueError('file too short')
    body = rest[:data_size]
    signature = rest[data_size:]
    md5 = hashlib.md5()
    md5.update(body)
    md5.update(struct.pack('<i', data_size))
    md5.update(struct.pack('<i', version))
    md5.update(TDF_MAGIC)
    if md5.digest()[:16] != signature[:16]:
        raise ValueError('signature mismatch')
    return body, version
