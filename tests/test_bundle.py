"""Signed, hash-chained daily bundles with hybrid (Ed25519 + ML-DSA-65) signatures.

Test intent:
- A clean chain of days verifies; every kind of tampering is caught and named.
- Both signatures are required: breaking either one fails the day.
- History is append-only: existing days are never overwritten.
- Derived per-trip identities are stable for one secret and unlinkable across secrets.
"""

import base64
import json

import pytest

from csn import bundle as b
from csn.release import snap_to_grid

KEY = b.derive_key(b"secret", "station")
LAT, LON = snap_to_grid(12.3, 76.6, 5.0)


def rec(day, hour, pm25=12.5):
    return {"sensor": "s1", "kind": "stationary", "time": f"{day}T{hour:02d}:00:00Z", "bucket_minutes": 60,
            "lat": LAT, "lon": LON, "grid_km": 5.0, "n": 60, "pm25": pm25}


def write_chain(tmp_path, days=("2026-12-01", "2026-12-02", "2026-12-03"), key=KEY):
    prev = None
    for d in days:
        data, man = b.build_bundle([rec(d, 1), rec(d, 0)], day=d, key=key, prev_manifest=prev)
        b.write_bundle(tmp_path, data, man)
        prev = man
    return tmp_path


def test_clean_chain_verifies(tmp_path):
    report = b.verify_directory(write_chain(tmp_path))
    assert report.ok, report.errors
    assert report.days == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert report.records == 6
    assert report.publisher == b.publisher_id(KEY.public())


def test_records_are_canonical_and_sorted(tmp_path):
    write_chain(tmp_path, days=("2026-12-01",))
    lines = (tmp_path / "2026-12-01.ndjson").read_bytes().splitlines()
    assert [json.loads(x)["time"] for x in lines] == ["2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z"]
    assert all(b.canonical(json.loads(x)) == x for x in lines)


def test_edited_record_is_caught(tmp_path):
    write_chain(tmp_path)
    p = tmp_path / "2026-12-02.ndjson"
    p.write_bytes(p.read_bytes().replace(b'"pm25":12.5', b'"pm25":99.5', 1))
    assert any("does not match its hash" in e for e in b.verify_directory(tmp_path).errors)


def test_removed_line_is_caught(tmp_path):
    write_chain(tmp_path)
    p = tmp_path / "2026-12-02.ndjson"
    p.write_bytes(p.read_bytes().splitlines(keepends=True)[0])
    errors = b.verify_directory(tmp_path).errors
    assert any("hash" in e for e in errors) and any("records" in e for e in errors)


def test_edited_manifest_breaks_both_signatures(tmp_path):
    write_chain(tmp_path)
    p = tmp_path / "2026-12-02.manifest.json"
    m = json.loads(p.read_text())
    m["count"] = 3
    p.write_text(json.dumps(m))
    errors = b.verify_directory(tmp_path).errors
    assert any("ed25519 signature" in e for e in errors)
    assert any("mldsa65 signature" in e for e in errors)


@pytest.mark.parametrize("which", ["ed25519", "mldsa65"])
def test_each_signature_is_required(tmp_path, which):
    write_chain(tmp_path)
    p = tmp_path / "2026-12-02.manifest.json"
    m = json.loads(p.read_text())
    sig = bytearray(base64.b64decode(m["sigs"][which]))
    sig[5] ^= 0x01
    m["sigs"][which] = base64.b64encode(bytes(sig)).decode()
    p.write_text(json.dumps(m))
    errors = b.verify_directory(tmp_path).errors
    # The next day links to the complete manifest (signatures included), so its
    # link breaks too.
    assert errors == [f"2026-12-02: {which} signature does not verify",
                      "2026-12-03: chain broken (does not link to 2026-12-02)"]


def test_rewritten_past_day_breaks_the_chain(tmp_path):
    write_chain(tmp_path)
    # Re-sign day 2 with different data, as a coerced publisher might.
    first = json.loads((tmp_path / "2026-12-01.manifest.json").read_text())
    data, man = b.build_bundle([rec("2026-12-02", 1, pm25=1.0)], day="2026-12-02", key=KEY, prev_manifest=first)
    (tmp_path / "2026-12-02.ndjson").write_bytes(data)
    (tmp_path / "2026-12-02.manifest.json").write_text(json.dumps(man))
    errors = b.verify_directory(tmp_path).errors
    assert errors == ["2026-12-03: chain broken (does not link to 2026-12-02)"]


def test_missing_middle_day_is_caught_and_partial_mirror_allowed(tmp_path):
    write_chain(tmp_path)
    (tmp_path / "2026-12-02.manifest.json").unlink()
    (tmp_path / "2026-12-02.ndjson").unlink()
    assert any("chain broken" in e for e in b.verify_directory(tmp_path).errors)
    (tmp_path / "2026-12-01.manifest.json").unlink()
    (tmp_path / "2026-12-01.ndjson").unlink()
    assert not b.verify_directory(tmp_path).ok
    assert b.verify_directory(tmp_path, partial=True).ok


def test_wrong_publisher_is_caught(tmp_path):
    write_chain(tmp_path)
    other = b.publisher_id(b.derive_key(b"secret", "someone-else").public())
    assert any("not the expected" in e for e in b.verify_directory(tmp_path, other).errors)


def test_existing_day_is_never_overwritten(tmp_path):
    write_chain(tmp_path, days=("2026-12-01",))
    data, man = b.build_bundle([rec("2026-12-01", 3)], day="2026-12-01", key=KEY, prev_manifest=None)
    with pytest.raises(FileExistsError):
        b.write_bundle(tmp_path, data, man)


def test_build_refuses_bad_input():
    with pytest.raises(ValueError):
        b.build_bundle([rec("2026-12-02", 1)], day="2026-12-01", key=KEY, prev_manifest=None)
    _, m1 = b.build_bundle([rec("2026-12-02", 1)], day="2026-12-02", key=KEY, prev_manifest=None)
    with pytest.raises(ValueError):
        b.build_bundle([rec("2026-12-01", 1)], day="2026-12-01", key=KEY, prev_manifest=m1)
    with pytest.raises(ValueError):
        b.build_bundle([rec("2026-12-03", 1)], day="2026-12-03",
                       key=b.derive_key(b"secret", "other"), prev_manifest=m1)


def test_derived_identities_stable_and_unlinkable():
    a1 = b.publisher_id(b.derive_key(b"s1", "trip-a").public())
    assert a1 == b.publisher_id(b.derive_key(b"s1", "trip-a").public())
    assert a1 != b.publisher_id(b.derive_key(b"s1", "trip-b").public())
    assert a1 != b.publisher_id(b.derive_key(b"s2", "trip-a").public())


def test_key_file_round_trip_and_no_overwrite(tmp_path):
    k = b.generate_key()
    path = tmp_path / "publisher.key"
    b.save_private_key(k, path)
    assert b.publisher_id(b.load_private_key(path).public()) == b.publisher_id(k.public())
    with pytest.raises(FileExistsError):
        b.save_private_key(k, path)
