# SPDX-License-Identifier: GPL-3.0-or-later
"""115 直连接口 RSA/XOR 加解密工具（与 p115client / p115cipher 协议兼容）。

仅实现 ``files/download`` 等接口所需的 RSA PKCS#1 v1.5 + 115 私有 XOR 包装，
全部在内存中完成，不访问网络、不持久化任何凭据。
"""
from __future__ import annotations

import base64
from typing import Union

RSA_N = int(
    "8686980c0f5a24c4b9d43020cd2c22703ff3f450756529058b1cf88f09b86021"
    "36477198a6e2683149659bd122c33592fdb5ad47944ad1ea4d36c6b172aad6338c"
    "3bb6ac6227502d010993ac967d1aef00f0c8e038de2e4d3bc2ec368af2e9f10a"
    "6f1eda4f7262f136420c07c331b871bf139f74f3010e3c4fe57df3afb71683",
    16,
)
RSA_E = 0x10001
G_KTS = bytes([
    0xf0, 0xe5, 0x69, 0xae, 0xbf, 0xdc, 0xbf, 0x8a, 0x1a, 0x45, 0xe8, 0xbe, 0x7d, 0xa6, 0x73, 0xb8,
    0xde, 0x8f, 0xe7, 0xc4, 0x45, 0xda, 0x86, 0xc4, 0x9b, 0x64, 0x8b, 0x14, 0x6a, 0xb4, 0xf1, 0xaa,
    0x38, 0x01, 0x35, 0x9e, 0x26, 0x69, 0x2c, 0x86, 0x00, 0x6b, 0x4f, 0xa5, 0x36, 0x34, 0x62, 0xa6,
    0x2a, 0x96, 0x68, 0x18, 0xf2, 0x4a, 0xfd, 0xbd, 0x6b, 0x97, 0x8f, 0x4d, 0x8f, 0x89, 0x13, 0xb7,
    0x6c, 0x8e, 0x93, 0xed, 0x0e, 0x0d, 0x48, 0x3e, 0xd7, 0x2f, 0x88, 0xd8, 0xfe, 0xfe, 0x7e, 0x86,
    0x50, 0x95, 0x4f, 0xd1, 0xeb, 0x83, 0x26, 0x34, 0xdb, 0x66, 0x7b, 0x9c, 0x7e, 0x9d, 0x7a, 0x81,
    0x32, 0xea, 0xb6, 0x33, 0xde, 0x3a, 0xa9, 0x59, 0x34, 0x66, 0x3b, 0xaa, 0xba, 0x81, 0x60, 0x48,
    0xb9, 0xd5, 0x81, 0x9c, 0xf8, 0x6c, 0x84, 0x77, 0xff, 0x54, 0x78, 0x26, 0x5f, 0xbe, 0xe8, 0x1e,
    0x36, 0x9f, 0x34, 0x80, 0x5c, 0x45, 0x2c, 0x9b, 0x76, 0xd5, 0x1b, 0x8f, 0xcc, 0xc3, 0xb8, 0xf5,
])
G_KEY_L = b"x\x06\xadL3\x86]\x18L\x01?F"
RSA_KEY = b"\x8d\xa5\xa5\x8d"


def _acc_step(start: int, stop: int, step: int):
    for i in range(start + step, stop, step):
        yield start, i, step
        start = i
    if start != stop:
        yield start, stop, stop - start


def _bytes_xor(v1: bytes, v2: bytes, size: int = 0, byteorder: str = "big") -> bytes:
    if size:
        v1, v2 = v1[:size], v2[:size]
    else:
        size = len(v1)
    return (int.from_bytes(v1, byteorder) ^ int.from_bytes(v2, byteorder)).to_bytes(size, byteorder)


def _xor(src: bytes, key: bytes, byteorder: str = "big") -> bytes:
    secret = bytearray()
    i = len(src) & 3
    if i:
        secret += _bytes_xor(src, key, i, byteorder)
    for a, b, s in _acc_step(i, len(src), len(key)):
        secret += _bytes_xor(src[a:b], key[:s], byteorder=byteorder)
    return bytes(secret)


def _rsa_gen_key(rand_key: bytes, sk_len: int = 4) -> bytes:
    out = bytearray(sk_len)
    length = sk_len * (sk_len - 1)
    index = 0
    for i in range(sk_len):
        x = (rand_key[i] + G_KTS[index]) & 0xFF
        out[i] = G_KTS[length] ^ x
        length -= sk_len
        index += sk_len
    return bytes(out)


def rsa_encrypt(data: Union[bytes, bytearray, str]) -> bytes:
    """按 115 协议加密请求体，返回 base64 字节串。"""
    if isinstance(data, str):
        data = data.encode("utf-8")
    raw = bytes(data)
    tmp = _xor(raw, RSA_KEY)[::-1]
    xd = b"\x00" * 16 + _xor(tmp, G_KEY_L)
    out = bytearray()
    for offset in range(0, len(xd), 117):
        block = xd[offset:offset + 117]
        padded = b"\x00" + b"\x02" * (128 - 2 - len(block)) + b"\x00" + block
        out += pow(int.from_bytes(padded, "big"), RSA_E, RSA_N).to_bytes(128, "big")
    return base64.b64encode(bytes(out))


def rsa_decrypt(cipher_b64: Union[str, bytes, bytearray]) -> bytes:
    """解密 115 响应中的 base64 密文，返回明文字节串。"""
    if isinstance(cipher_b64, str):
        cipher_b64 = cipher_b64.encode("ascii")
    raw = base64.b64decode(bytes(cipher_b64))
    data = bytearray()
    for offset in range(0, len(raw), 128):
        chunk = raw[offset:offset + 128]
        if not chunk:
            continue
        p = pow(int.from_bytes(chunk, "big"), RSA_E, RSA_N)
        b = p.to_bytes((p.bit_length() + 7) >> 3 or 1, "big")
        zero = b.find(0)
        if zero < 0:
            raise ValueError("115 密文块缺少填充终止符")
        data += b[zero + 1:]
    if len(data) < 16:
        raise ValueError("115 密文数据长度非法")
    randkey = bytes(data[:16])
    key_l = _rsa_gen_key(randkey, 12)
    tmp = _xor(bytes(data[16:]), key_l)[::-1]
    return bytes(_xor(tmp, RSA_KEY))


__all__ = ["rsa_encrypt", "rsa_decrypt"]
