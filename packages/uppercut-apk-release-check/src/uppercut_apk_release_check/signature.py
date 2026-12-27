"""Who signed an APK, and whether its bytes are still the ones that were signed.

Reads APK Signature Scheme v2 and v3 as https://source.android.com/docs/security/features/apksigning
describes them, and checks every signature in them. The older v1 scheme (signed JAR files) is only
seen, not checked, because no phone from Android 7 on relies on it when v2 is there.
"""

from __future__ import annotations

import hashlib
import mmap
import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

from uppercut_apk_release_check.archive import Archive, Sections
from uppercut_apk_release_check.public_key import (
    CurveKey,
    HashName,
    KeyUnreadable,
    PublicKey,
    RsaKey,
    is_curve_signature,
    is_rsa_pkcs1_signature,
    is_rsa_pss_signature,
    key_in_certificate,
    parse_public_key,
)

SchemeName: TypeAlias = Literal["v2", "v3", "v3.1"]

SCHEMES: Final[dict[int, SchemeName]] = {
    0x7109871A: "v2",
    0xF05368C0: "v3",
    0x1B93AD61: "v3.1",
}
CHUNK_SIZE: Final[int] = 1024 * 1024
V1_SIGNATURE_SUFFIXES: Final[tuple[str, ...]] = (".RSA", ".DSA", ".EC")

# Attributes in which a signer says that a newer scheme signed the file as well.
STRIPPING_PROTECTION: Final[int] = 0xBEEFF00D
ROTATION_MIN_SDK: Final[int] = 0x559F8B02


@dataclass(frozen=True)
class Algorithm:
    """One of the signature algorithms of schemes v2 and v3."""

    hash_name: HashName
    kind: Literal["RSA PKCS #1", "RSA PSS", "ECDSA"]


ALGORITHMS: Final[dict[int, Algorithm]] = {
    0x0101: Algorithm("sha256", "RSA PSS"),
    0x0102: Algorithm("sha512", "RSA PSS"),
    0x0103: Algorithm("sha256", "RSA PKCS #1"),
    0x0104: Algorithm("sha512", "RSA PKCS #1"),
    0x0201: Algorithm("sha256", "ECDSA"),
    0x0202: Algorithm("sha512", "ECDSA"),
}


class SignatureBroken(Exception):
    """A signature that is there does not hold."""


@dataclass(frozen=True)
class Signer:
    """One verified signer of one scheme."""

    scheme: SchemeName
    certificate_sha256: str


@dataclass(frozen=True)
class Signatures:
    """What the signatures prove. `signers` holds only signers whose signature was checked."""

    signers: tuple[Signer, ...]
    has_v1: bool
    problems: tuple[str, ...]


def read_signatures(archive: Archive) -> Signatures:
    """Checks every v2 and v3 signature in the APK. A signature that fails is a problem."""
    has_v1: bool = any(
        entry.name.startswith("META-INF/")
        and entry.name.count("/") == 1
        and entry.name.upper().endswith(V1_SIGNATURE_SUFFIXES)
        for entry in archive.entries
    )
    present: dict[SchemeName, bytes] = {
        SCHEMES[identifier]: block
        for identifier, block in archive.signing_blocks.items()
        if identifier in SCHEMES
    }
    content: _ContentDigests = _ContentDigests(archive.data, archive.sections)
    signers: list[Signer] = []
    problems: list[str] = []
    for scheme, block in present.items():
        try:
            signers.extend(_verify_scheme(scheme, block, content.digest, set(present)))
        except SignatureBroken as error:
            problems.append(f"{scheme}: {error}")
        except KeyUnreadable as error:
            problems.append(f"{scheme}: {error}")
        except struct.error:
            problems.append(f"{scheme}: the signature is damaged")
    return Signatures(tuple(signers), has_v1, tuple(problems))


def _verify_scheme(
    scheme: SchemeName,
    block: bytes,
    content_digest: Callable[[HashName], bytes],
    present: set[SchemeName],
) -> list[Signer]:
    signers: list[bytes] = _split(_prefixed(block, 0)[0])
    if not signers:
        raise SignatureBroken("it names no signer")
    return [_verify_signer(scheme, signer, content_digest, present) for signer in signers]


def _verify_signer(
    scheme: SchemeName,
    signer: bytes,
    content_digest: Callable[[HashName], bytes],
    present: set[SchemeName],
) -> Signer:
    signed_data: bytes
    position: int
    signed_data, position = _prefixed(signer, 0)
    sdk_range: bytes = b""
    if scheme != "v2":
        sdk_range = signer[position : position + 8]
        position += 8
    signature_list: bytes
    signature_list, position = _prefixed(signer, position)
    public_key: bytes = _prefixed(signer, position)[0]
    signatures: list[tuple[int, bytes]] = _numbered(signature_list)

    key: PublicKey = parse_public_key(public_key)
    checked: list[Algorithm] = []
    for identifier, signature in signatures:
        algorithm: Algorithm | None = ALGORITHMS.get(identifier)
        if algorithm is None:
            continue
        if not _is_signature(key, algorithm, signed_data, signature):
            raise SignatureBroken("the signature does not match its key")
        checked.append(algorithm)
    if not checked:
        listed: str = ", ".join(f"0x{identifier:04x}" for identifier, _signature in signatures)
        raise SignatureBroken(f"it is signed only in ways this check does not know ({listed})")

    digest_list: bytes
    digest_list, position = _prefixed(signed_data, 0)
    certificate_list: bytes
    certificate_list, position = _prefixed(signed_data, position)
    if scheme != "v2":
        if signed_data[position : position + 8] != sdk_range:
            raise SignatureBroken("its Android versions were changed after signing")
        position += 8
    attributes: dict[int, bytes] = dict(_numbered_plain(_prefixed(signed_data, position)[0]))

    digests: list[tuple[int, bytes]] = _numbered(digest_list)
    if [identifier for identifier, _digest in digests] != [
        identifier for identifier, _signature in signatures
    ]:
        raise SignatureBroken("its digests and signatures do not belong together")
    for identifier, digest in digests:
        known: Algorithm | None = ALGORITHMS.get(identifier)
        if known is not None and digest != content_digest(known.hash_name):
            raise SignatureBroken("the file was changed after it was signed")

    certificates: list[bytes] = _split(certificate_list)
    if not certificates:
        raise SignatureBroken("it holds no certificate")
    if key_in_certificate(certificates[0]) != public_key:
        raise SignatureBroken("its certificate belongs to another key")
    if scheme == "v2" and STRIPPING_PROTECTION in attributes and "v3" not in present:
        raise SignatureBroken("the file was signed with v3 as well, and that signature is gone")
    if scheme == "v3" and ROTATION_MIN_SDK in attributes and "v3.1" not in present:
        raise SignatureBroken("the file was signed with v3.1 as well, and that signature is gone")
    return Signer(scheme, hashlib.sha256(certificates[0]).hexdigest())


def _is_signature(key: PublicKey, algorithm: Algorithm, data: bytes, signature: bytes) -> bool:
    if isinstance(key, RsaKey):
        if algorithm.kind == "RSA PSS":
            return is_rsa_pss_signature(key, algorithm.hash_name, data, signature)
        if algorithm.kind == "RSA PKCS #1":
            return is_rsa_pkcs1_signature(key, algorithm.hash_name, data, signature)
        return False
    if isinstance(key, CurveKey) and algorithm.kind == "ECDSA":
        return is_curve_signature(key, algorithm.hash_name, data, signature)
    return False


class _ContentDigests:
    """The digest of the whole file but its signing block, worked out once for each hash."""

    def __init__(self, data: mmap.mmap, sections: Sections) -> None:
        self._data: mmap.mmap = data
        self._sections: Sections = sections
        self._known: dict[HashName, bytes] = {}

    def digest(self, hash_name: HashName) -> bytes:
        if hash_name not in self._known:
            self._known[hash_name] = self._work_out(hash_name)
        return self._known[hash_name]

    def _work_out(self, hash_name: HashName) -> bytes:
        sections: Sections = self._sections
        # The end record is signed as if the zip directory started where the signing block does.
        end_record: bytearray = bytearray(self._data[sections.end_record_start :])
        struct.pack_into("<I", end_record, 16, sections.block_start)
        chunks: list[bytes] = []
        for start, end in (
            (0, sections.block_start),
            (sections.directory_start, sections.end_record_start),
        ):
            for position in range(start, end, CHUNK_SIZE):
                chunk: bytes = self._data[position : min(end, position + CHUNK_SIZE)]
                chunks.append(_chunk_digest(hash_name, chunk))
        chunks.append(_chunk_digest(hash_name, bytes(end_record)))
        joined: bytes = b"\x5a" + struct.pack("<I", len(chunks)) + b"".join(chunks)
        return hashlib.new(hash_name, joined).digest()


def _chunk_digest(hash_name: HashName, chunk: bytes) -> bytes:
    return hashlib.new(hash_name, b"\xa5" + struct.pack("<I", len(chunk)) + chunk).digest()


def _prefixed(data: bytes, position: int) -> tuple[bytes, int]:
    """The bytes after a four byte length, and where the next value starts."""
    size: int = struct.unpack_from("<I", data, position)[0]
    end: int = position + 4 + size
    if end > len(data):
        raise struct.error("a value runs past its end")
    return data[position + 4 : end], end


def _split(data: bytes) -> list[bytes]:
    """The values in a row of values that each start with their length."""
    values: list[bytes] = []
    position: int = 0
    while position < len(data):
        value: bytes
        value, position = _prefixed(data, position)
        values.append(value)
    return values


def _numbered(data: bytes) -> list[tuple[int, bytes]]:
    """Values that each hold a number and then bytes with a length of their own."""
    return [(struct.unpack_from("<I", value)[0], _prefixed(value, 4)[0]) for value in _split(data)]


def _numbered_plain(data: bytes) -> list[tuple[int, bytes]]:
    """Values that each hold a number and then bytes up to the end."""
    return [(struct.unpack_from("<I", value)[0], value[4:]) for value in _split(data)]
