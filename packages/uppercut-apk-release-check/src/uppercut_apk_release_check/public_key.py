"""Checks one RSA or elliptic curve signature with Python's own integers.

Python's standard library reads hashes and not signatures, and a release check that needs a
compiled package would not run on every machine that builds. Only checking is here: it uses public
values, so nothing about its speed can leak a secret. Never sign with this code.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

HashName: TypeAlias = Literal["sha256", "sha512"]
Point: TypeAlias = tuple[int, int]

RSA_KEY: Final[bytes] = bytes.fromhex("2a864886f70d010101")
ELLIPTIC_CURVE_KEY: Final[bytes] = bytes.fromhex("2a8648ce3d0201")

# The start of a PKCS #1 v1.5 signature's plain text, up to the hash itself (RFC 8017, 9.2).
HASH_PREFIX: Final[dict[HashName, bytes]] = {
    "sha256": bytes.fromhex("3031300d060960864801650304020105000420"),
    "sha512": bytes.fromhex("3051300d060960864801650304020305000440"),
}

SEQUENCE: Final[int] = 0x30
INTEGER: Final[int] = 0x02
BIT_STRING: Final[int] = 0x03
OBJECT_IDENTIFIER: Final[int] = 0x06
EXPLICIT_VERSION: Final[int] = 0xA0


class KeyUnreadable(Exception):
    """A certificate, key or signature is not in a form this module knows."""


@dataclass(frozen=True)
class Curve:
    """A NIST curve y^2 = x^3 - 3x + b over the integers modulo `prime` (FIPS 186-4)."""

    prime: int
    b: int
    order: int
    base: Point


CURVES: Final[dict[bytes, Curve]] = {
    # P-256
    bytes.fromhex("2a8648ce3d030107"): Curve(
        prime=2**256 - 2**224 + 2**192 + 2**96 - 1,
        b=0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B,
        order=0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551,
        base=(
            0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
            0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
        ),
    ),
    # P-384
    bytes.fromhex("2b81040022"): Curve(
        prime=2**384 - 2**128 - 2**96 + 2**32 - 1,
        b=int(
            "b3312fa7e23ee7e4988e056be3f82d19181d9c6efe814112"
            "0314088f5013875ac656398d8a2ed19d2a85c8edd3ec2aef",
            16,
        ),
        order=int(
            "ffffffffffffffffffffffffffffffffffffffffffffffff"
            "c7634d81f4372ddf581a0db248b0a77aecec196accc52973",
            16,
        ),
        base=(
            int(
                "aa87ca22be8b05378eb1c71ef320ad746e1d3b628ba79b98"
                "59f741e082542a385502f25dbf55296c3a545e3872760ab7",
                16,
            ),
            int(
                "3617de4a96262c6f5d9e98bf9292dc29f8f41dbd289a147c"
                "e9da3113b5f0b8c00a60b1ce1d7e819d7a431d7c90ea0e5f",
                16,
            ),
        ),
    ),
    # P-521
    bytes.fromhex("2b81040023"): Curve(
        prime=2**521 - 1,
        b=int(
            "0051953eb9618e1c9a1f929a21a0b68540eea2da725b99b315f3b8b489918ef109e1"
            "56193951ec7e937b1652c0bd3bb1bf073573df883d2c34f1ef451fd46b503f00",
            16,
        ),
        order=int(
            "01fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffa"
            "51868783bf2f966b7fcc0148f709a5d03bb5c9b8899c47aebb6fb71e91386409",
            16,
        ),
        base=(
            int(
                "00c6858e06b70404e9cd9e3ecb662395b4429c648139053fb521f828af606b4d3dba"
                "a14b5e77efe75928fe1dc127a2ffa8de3348b3c1856a429bf97e7e31c2e5bd66",
                16,
            ),
            int(
                "011839296a789a3bc0045c8a5fb42c7d1bd998f54449579b446817afbd17273e662c"
                "97ee72995ef42640c550b9013fad0761353c7086a272c24088be94769fd16650",
                16,
            ),
        ),
    ),
}


@dataclass(frozen=True)
class RsaKey:
    modulus: int
    exponent: int

    @property
    def size(self) -> int:
        """The key's length in bytes."""
        return (self.modulus.bit_length() + 7) // 8


@dataclass(frozen=True)
class CurveKey:
    curve: Curve
    point: Point


PublicKey: TypeAlias = RsaKey | CurveKey


def key_in_certificate(certificate: bytes) -> bytes:
    """The public key inside an X.509 certificate, as the DER bytes of its key field."""
    body: bytes = _expect(_expect(certificate, SEQUENCE), SEQUENCE)
    fields: list[tuple[int, bytes, bytes]] = _fields(body)
    # An optional version, then serial, algorithm, issuer, validity, subject and the key.
    index: int = 6 if fields and fields[0][0] == EXPLICIT_VERSION else 5
    if len(fields) <= index:
        raise KeyUnreadable("the certificate has no public key")
    return fields[index][2]


def parse_public_key(key: bytes) -> PublicKey:
    """Reads a DER SubjectPublicKeyInfo holding an RSA or a NIST curve key."""
    outer: list[tuple[int, bytes, bytes]] = _fields(_expect(key, SEQUENCE))
    if len(outer) != 2 or outer[0][0] != SEQUENCE or outer[1][0] != BIT_STRING:
        raise KeyUnreadable("the public key is damaged")
    algorithm: list[tuple[int, bytes, bytes]] = _fields(outer[0][1])
    # The first byte of a bit string counts its unused bits, always 0 here.
    content: bytes = outer[1][1][1:]
    if not algorithm or algorithm[0][0] != OBJECT_IDENTIFIER:
        raise KeyUnreadable("the public key is damaged")
    if algorithm[0][1] == RSA_KEY:
        numbers: list[int] = _integers(content)
        if len(numbers) != 2 or numbers[0] <= 0 or numbers[1] <= 0:
            raise KeyUnreadable("the RSA key is damaged")
        return RsaKey(numbers[0], numbers[1])
    if algorithm[0][1] == ELLIPTIC_CURVE_KEY and len(algorithm) > 1:
        curve: Curve | None = CURVES.get(algorithm[1][1])
        if curve is None:
            raise KeyUnreadable("the key is on a curve this check does not know")
        return CurveKey(curve, _parse_point(content, curve))
    raise KeyUnreadable("the key is neither RSA nor elliptic curve")


def is_rsa_pkcs1_signature(key: RsaKey, hash_name: HashName, data: bytes, signature: bytes) -> bool:
    """RSASSA-PKCS1-v1_5 (RFC 8017, 8.2.2)."""
    plain: bytes | None = _rsa_plain_text(key, signature)
    digest: bytes = hashlib.new(hash_name, data).digest()
    tail: bytes = b"\x00" + HASH_PREFIX[hash_name] + digest
    padding: int = key.size - len(tail) - 2
    if plain is None or padding < 8:
        return False
    return hmac.compare_digest(plain, b"\x00\x01" + b"\xff" * padding + tail)


def is_rsa_pss_signature(key: RsaKey, hash_name: HashName, data: bytes, signature: bytes) -> bool:
    """RSASSA-PSS with MGF1 and a salt as long as the hash, as APK signing fixes it (RFC 8017, 9.1.2)."""
    plain: bytes | None = _rsa_plain_text(key, signature)
    digest: bytes = hashlib.new(hash_name, data).digest()
    size: int = len(digest)
    bits: int = key.modulus.bit_length() - 1
    encoded_size: int = (bits + 7) // 8
    if plain is None or encoded_size < 2 * size + 2:
        return False
    encoded: bytes = plain[len(plain) - encoded_size :]
    if any(plain[: len(plain) - encoded_size]) or encoded[-1] != 0xBC:
        return False
    masked: bytes = encoded[: encoded_size - size - 1]
    seal: bytes = encoded[encoded_size - size - 1 : -1]
    mask: bytes = _mask(hash_name, seal, len(masked))
    block: bytearray = bytearray(left ^ right for left, right in zip(masked, mask, strict=True))
    unused_bits: int = 8 * encoded_size - bits
    if masked[0] >> (8 - unused_bits) != 0:
        return False
    block[0] &= 0xFF >> unused_bits
    padding: int = len(block) - size - 1
    if any(block[:padding]) or block[padding] != 1:
        return False
    salt: bytes = bytes(block[-size:])
    expected: bytes = hashlib.new(hash_name, bytes(8) + digest + salt).digest()
    return hmac.compare_digest(expected, seal)


def is_curve_signature(key: CurveKey, hash_name: HashName, data: bytes, signature: bytes) -> bool:
    """ECDSA (FIPS 186-4, 6.4)."""
    curve: Curve = key.curve
    try:
        numbers: list[int] = _integers(signature)
    except KeyUnreadable:
        return False
    if len(numbers) != 2 or not all(0 < number < curve.order for number in numbers):
        return False
    r: int
    s: int
    r, s = numbers
    digest: bytes = hashlib.new(hash_name, data).digest()
    excess: int = max(0, 8 * len(digest) - curve.order.bit_length())
    hashed: int = int.from_bytes(digest, "big") >> excess
    inverse: int = pow(s, -1, curve.order)
    total: Point | None = _add(
        curve,
        _multiply(curve, hashed * inverse % curve.order, curve.base),
        _multiply(curve, r * inverse % curve.order, key.point),
    )
    return total is not None and total[0] % curve.order == r


def _rsa_plain_text(key: RsaKey, signature: bytes) -> bytes | None:
    value: int = int.from_bytes(signature, "big")
    if len(signature) != key.size or value >= key.modulus:
        return None
    return pow(value, key.exponent, key.modulus).to_bytes(key.size, "big")


def _mask(hash_name: HashName, seed: bytes, size: int) -> bytes:
    output: bytes = b""
    counter: int = 0
    while len(output) < size:
        output += hashlib.new(hash_name, seed + counter.to_bytes(4, "big")).digest()
        counter += 1
    return output[:size]


def _parse_point(content: bytes, curve: Curve) -> Point:
    width: int = (curve.prime.bit_length() + 7) // 8
    if len(content) != 1 + 2 * width or content[0] != 4:
        raise KeyUnreadable("the curve key is not an uncompressed point")
    x: int = int.from_bytes(content[1 : 1 + width], "big")
    y: int = int.from_bytes(content[1 + width :], "big")
    if (y * y - (x * x * x - 3 * x + curve.b)) % curve.prime != 0:
        raise KeyUnreadable("the curve key is not a point on its curve")
    return x, y


def _add(curve: Curve, left: Point | None, right: Point | None) -> Point | None:
    """Adds two points. None is the point at infinity."""
    if left is None:
        return right
    if right is None:
        return left
    prime: int = curve.prime
    slope: int
    if left[0] == right[0]:
        if (left[1] + right[1]) % prime == 0:
            return None
        slope = (3 * left[0] * left[0] - 3) * pow(2 * left[1], -1, prime) % prime
    else:
        slope = (right[1] - left[1]) * pow(right[0] - left[0], -1, prime) % prime
    x: int = (slope * slope - left[0] - right[0]) % prime
    return x, (slope * (left[0] - x) - left[1]) % prime


def _multiply(curve: Curve, times: int, point: Point) -> Point | None:
    total: Point | None = None
    doubled: Point | None = point
    while times:
        if times & 1:
            total = _add(curve, total, doubled)
        doubled = _add(curve, doubled, doubled)
        times >>= 1
    return total


def _integers(data: bytes) -> list[int]:
    fields: list[tuple[int, bytes, bytes]] = _fields(_expect(data, SEQUENCE))
    if any(tag != INTEGER for tag, _content, _whole in fields):
        raise KeyUnreadable("a number was expected")
    return [int.from_bytes(content, "big", signed=True) for _tag, content, _whole in fields]


def _expect(data: bytes, tag: int) -> bytes:
    """The content of the DER value at the start of `data`, which must have this tag."""
    found: int
    content: bytes
    found, content, _whole = _read_value(data, 0)
    if found != tag:
        raise KeyUnreadable("the certificate or key is damaged")
    return content


def _fields(data: bytes) -> list[tuple[int, bytes, bytes]]:
    """The DER values in `data`, each as its tag, its content and its whole bytes."""
    values: list[tuple[int, bytes, bytes]] = []
    position: int = 0
    while position < len(data):
        value: tuple[int, bytes, bytes] = _read_value(data, position)
        values.append(value)
        position += len(value[2])
    return values


def _read_value(data: bytes, start: int) -> tuple[int, bytes, bytes]:
    if start + 2 > len(data):
        raise KeyUnreadable("the certificate or key is cut short")
    size: int = data[start + 1]
    content: int = start + 2
    if size & 0x80:
        width: int = size & 0x7F
        size = int.from_bytes(data[content : content + width], "big")
        content += width
    end: int = content + size
    if end > len(data):
        raise KeyUnreadable("the certificate or key is cut short")
    return data[start], data[content:end], data[start:end]
