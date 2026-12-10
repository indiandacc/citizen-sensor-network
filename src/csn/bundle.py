"""Signed, hash-chained daily bundles.

One day of one publisher's released records is two files:

- ``<date>.ndjson``: one record per line, canonical JSON (sorted keys, no
  spaces, UTF-8), records sorted by (time, trip/sensor, lat, lon).
- ``<date>.manifest.json``: what the signature covers.

The manifest names the publisher's keys, the date, the SHA-256 and record
count of the data file, and the SHA-256 of the previous day's manifest. That
last field chains a publisher's days into an append-only log: changing any past
day changes its hash and breaks every later link.

**Signatures are hybrid and post-quantum:** every manifest carries an Ed25519
signature *and* an ML-DSA-65 signature (NIST FIPS 204), and a bundle is valid
only if both verify. A quantum computer that breaks Ed25519 doesn't break
ML-DSA. If a flaw turns up in the newer ML-DSA, Ed25519 still holds. SHA-256
keeps 128-bit security against Grover's algorithm, which is enough.

Anyone can check a bundle with only the files and the public keys. No server
is trusted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import date as Date, datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey, MLDSA65PublicKey

from .schema import RECORD_SCHEMA, validate_record

FORMAT = "csn-bundle/1"
KEY_FORMAT = "csn-key/1"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def canonical(obj) -> bytes:
    """The one byte representation that hashes and signatures are computed over."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- keys -------------------------------------------------------------------

_RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)


@dataclass(frozen=True)
class PublisherKey:
    """A publisher's signing identity: one Ed25519 key and one ML-DSA-65 key."""

    ed25519: Ed25519PrivateKey
    mldsa65: MLDSA65PrivateKey

    def public(self) -> dict:
        return {
            "ed25519": self.ed25519.public_key().public_bytes(*_RAW).hex(),
            "mldsa65": base64.b64encode(self.mldsa65.public_key().public_bytes(*_RAW)).decode("ascii"),
        }

    def sign(self, message: bytes) -> dict:
        return {
            "ed25519": base64.b64encode(self.ed25519.sign(message)).decode("ascii"),
            "mldsa65": base64.b64encode(self.mldsa65.sign(message)).decode("ascii"),
        }


def generate_key() -> PublisherKey:
    return PublisherKey(Ed25519PrivateKey.generate(), MLDSA65PrivateKey.generate())


def derive_key(secret: bytes, label: str) -> PublisherKey:
    """A deterministic identity for ``label`` (e.g. one trip) under the owner's secret.

    Re-running produces the same keys, so nothing per trip has to be stored.
    Without the secret, two derived identities can't be linked to each other.
    """
    if not secret:
        raise ValueError("a non-empty secret is required")
    def seed(algorithm: str) -> bytes:
        return hmac.new(secret, f"csn-identity/1|{algorithm}|{label}".encode("utf-8"), hashlib.sha256).digest()
    return PublisherKey(Ed25519PrivateKey.from_private_bytes(seed("ed25519")),
                        MLDSA65PrivateKey.from_seed_bytes(seed("mldsa65")))


def publisher_id(public: dict) -> str:
    """Short, stable name for a publisher: SHA-256 of its canonical public keys."""
    return sha256_hex(canonical(public))[:32]


def save_private_key(key: PublisherKey, path: Path) -> None:
    """Write both 32-byte seeds as JSON, readable by the owner only. Never overwrites."""
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"{path} already exists; refusing to overwrite a key")
    seeds = {
        "format": KEY_FORMAT,
        "ed25519_seed": key.ed25519.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                  serialization.NoEncryption()).hex(),
        "mldsa65_seed": key.mldsa65.private_bytes_raw().hex(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(seeds, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def load_private_key(path: Path) -> PublisherKey:
    data = json.loads(Path(path).read_text("utf-8"))
    if data.get("format") != KEY_FORMAT:
        raise ValueError(f"not a {KEY_FORMAT} key file")
    return PublisherKey(
        Ed25519PrivateKey.from_private_bytes(bytes.fromhex(data["ed25519_seed"])),
        MLDSA65PrivateKey.from_seed_bytes(bytes.fromhex(data["mldsa65_seed"])),
    )


def verify_signatures(public: dict, sigs: dict, message: bytes) -> List[str]:
    """Both signatures must verify. Returns the names of any that don't."""
    bad = []
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public["ed25519"])).verify(
            base64.b64decode(sigs["ed25519"]), message)
    except (InvalidSignature, ValueError, TypeError, KeyError):
        bad.append("ed25519")
    try:
        MLDSA65PublicKey.from_public_bytes(base64.b64decode(public["mldsa65"])).verify(
            base64.b64decode(sigs["mldsa65"]), message)
    except (InvalidSignature, ValueError, TypeError, KeyError):
        bad.append("mldsa65")
    return bad


# --- building ---------------------------------------------------------------

def _sort_key(rec: dict):
    return (str(rec.get("time", "")), str(rec.get("trip", rec.get("sensor", ""))),
            rec.get("lat", 0.0), rec.get("lon", 0.0))


def encode_records(records: Iterable[dict]) -> bytes:
    lines = [canonical(r) for r in sorted(records, key=_sort_key)]
    return b"".join(line + b"\n" for line in lines)


def manifest_hash(manifest: dict) -> str:
    """Hash of the complete manifest, signature included: what the next day links to."""
    return sha256_hex(canonical(manifest))


def build_bundle(
    records: Sequence[dict],
    *,
    day: str,
    key: PublisherKey,
    prev_manifest: Optional[dict],
    created: Optional[datetime] = None,
) -> tuple[bytes, dict]:
    """Return (data bytes, signed manifest) for one day."""
    if not DATE_RE.match(day):
        raise ValueError("day must be YYYY-MM-DD")
    Date.fromisoformat(day)
    for i, rec in enumerate(records):
        problems = validate_record(rec)
        if problems:
            raise ValueError(f"record {i} breaks {RECORD_SCHEMA}: {'; '.join(problems)}")
        if not str(rec.get("time", "")).startswith(day):
            raise ValueError(f"record outside {day}: {rec.get('time')!r}")
    pub = key.public()
    if prev_manifest is not None:
        if prev_manifest.get("publisher") != pub:
            raise ValueError("previous manifest belongs to another publisher")
        if prev_manifest.get("date", "") >= day:
            raise ValueError("previous manifest must be for an earlier day")
    data = encode_records(records)
    body = {
        "format": FORMAT,
        "publisher": pub,
        "date": day,
        "record_schema": RECORD_SCHEMA,
        "data_sha256": sha256_hex(data),
        "count": len(records),
        "prev": manifest_hash(prev_manifest) if prev_manifest else None,
        "created": (created or datetime.now(timezone.utc)).replace(microsecond=0)
        .isoformat().replace("+00:00", "Z"),
    }
    return data, {**body, "sigs": key.sign(canonical(body))}


def write_bundle(directory: Path, data: bytes, manifest: dict) -> None:
    """Write both files. Never overwrites an existing day (history is append-only)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    day = manifest["date"]
    data_path = directory / f"{day}.ndjson"
    man_path = directory / f"{day}.manifest.json"
    if data_path.exists() or man_path.exists():
        raise FileExistsError(f"bundle for {day} already exists")
    data_path.write_bytes(data)
    man_path.write_bytes(json.dumps(manifest, sort_keys=True, indent=2).encode("utf-8") + b"\n")


def latest_manifest(directory: Path) -> Optional[dict]:
    paths = sorted(Path(directory).glob("*.manifest.json"))
    return json.loads(paths[-1].read_text("utf-8")) if paths else None


# --- verifying --------------------------------------------------------------

@dataclass
class VerifyReport:
    publisher: Optional[str] = None
    days: List[str] = field(default_factory=list)
    records: int = 0
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.days)


def verify_manifest(manifest: dict, data: bytes, expected_publisher: Optional[str] = None) -> List[str]:
    """``expected_publisher`` is a publisher ID (see ``publisher_id``)."""
    errors: List[str] = []
    day = manifest.get("date", "?")
    if manifest.get("format") != FORMAT:
        errors.append(f"{day}: unknown format {manifest.get('format')!r}")
        return errors
    pub = manifest.get("publisher")
    if not isinstance(pub, dict):
        errors.append(f"{day}: no publisher keys")
        return errors
    pid = publisher_id(pub)
    if expected_publisher and pid != expected_publisher:
        errors.append(f"{day}: publisher {pid} is not the expected {expected_publisher}")
    body = {k: v for k, v in manifest.items() if k != "sigs"}
    for name in verify_signatures(pub, manifest.get("sigs") or {}, canonical(body)):
        errors.append(f"{day}: {name} signature does not verify")
    if sha256_hex(data) != manifest.get("data_sha256"):
        errors.append(f"{day}: data file does not match its hash")
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if len(lines) != manifest.get("count"):
        errors.append(f"{day}: {len(lines)} records, manifest says {manifest.get('count')}")
    for i, line in enumerate(lines, 1):
        try:
            rec = json.loads(line)
        except ValueError:
            errors.append(f"{day}: line {i} is not JSON")
            break
        if canonical(rec) != line:
            errors.append(f"{day}: line {i} is not canonical")
            break
        if not str(rec.get("time", "")).startswith(day):
            errors.append(f"{day}: line {i} is dated {rec.get('time')!r}")
            break
        problems = validate_record(rec)
        if problems:
            errors.append(f"{day}: line {i} breaks {RECORD_SCHEMA}: {'; '.join(problems)}")
            break
    if manifest.get("record_schema") != RECORD_SCHEMA:
        errors.append(f"{day}: unknown record schema {manifest.get('record_schema')!r}")
    return errors


def verify_directory(directory: Path, expected_publisher: Optional[str] = None, *,
                     partial: bool = False) -> VerifyReport:
    """Verify every day in a directory and the chain between them.

    ``partial`` accepts a first day that links to an earlier day not present
    (a mirror holding only recent history). Every later link is still checked.
    """
    report = VerifyReport()
    directory = Path(directory)
    manifests = sorted(directory.glob("*.manifest.json"))
    if not manifests:
        report.errors.append("no manifests found")
        return report
    prev: Optional[dict] = None
    for man_path in manifests:
        try:
            manifest = json.loads(man_path.read_text("utf-8"))
        except ValueError:
            report.errors.append(f"{man_path.name}: not JSON")
            prev = None
            continue
        day = manifest.get("date", man_path.name)
        if man_path.name != f"{day}.manifest.json":
            report.errors.append(f"{man_path.name}: file name does not match date {day}")
        data_path = directory / f"{day}.ndjson"
        if not data_path.exists():
            report.errors.append(f"{day}: data file missing")
            prev = manifest
            continue
        expected = expected_publisher or report.publisher
        report.errors.extend(verify_manifest(manifest, data_path.read_bytes(), expected))
        if isinstance(manifest.get("publisher"), dict):
            report.publisher = report.publisher or publisher_id(manifest["publisher"])
        want_prev = manifest_hash(prev) if prev else None
        if manifest.get("prev") != want_prev:
            if prev is None and partial and not report.days:
                pass
            elif prev is None:
                report.errors.append(f"{day}: links to a previous day that is not present")
            else:
                report.errors.append(f"{day}: chain broken (does not link to {prev.get('date')})")
        report.days.append(day)
        report.records += int(manifest.get("count") or 0)
        prev = manifest
    return report
