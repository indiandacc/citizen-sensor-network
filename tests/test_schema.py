"""The csn-record/1 schema: what a contributor may publish, and nothing else.

Test intent:
- Well-formed portable and stationary records pass.
- Extra fields (battery, device names, labels) are rejected, so they can't leak.
- Exact positions are rejected: lat/lon must be a grid-cell centre, grid >= 1 km.
- Time must be aligned to its bucket; values must be in range; kinds are exclusive.
- The verifier rejects a signed bundle whose records break the schema.
- The published JSON Schema matches the field list.
"""

import json

import pytest

from csn import bundle as b
from csn.release import snap_to_grid
from csn.schema import FIELDS, json_schema, validate_record

LAT, LON = snap_to_grid(12.3, 76.6, 5.0)


def portable(**kw):
    r = {"kind": "portable", "trip": "a1b2c3d4e5f60718", "time": "2026-12-01T10:10:00Z", "bucket_minutes": 10,
         "lat": LAT, "lon": LON, "grid_km": 5.0, "n": 12, "pm25": 31.5, "pm10": 40.2}
    r.update(kw)
    return r


def stationary(**kw):
    r = {"kind": "stationary", "sensor": "station", "time": "2026-12-01T10:00:00Z", "bucket_minutes": 60,
         "lat": LAT, "lon": LON, "grid_km": 5.0, "n": 60, "pm25": 12.0}
    r.update(kw)
    return r


def test_valid_records_pass():
    assert validate_record(portable()) == []
    assert validate_record(stationary()) == []


@pytest.mark.parametrize("field", ["battery", "gps_accuracy", "label", "device", "voc_index"])
def test_extra_fields_are_rejected(field):
    assert any("unknown field" in e for e in validate_record(portable(**{field: 1})))


def test_exact_position_is_rejected():
    assert any("grid-cell centre" in e for e in validate_record(portable(lat=12.30123, lon=76.60456)))


def test_tiny_grid_is_rejected():
    lat, lon = snap_to_grid(12.3, 76.6, 0.1)
    assert any("grid_km" in e for e in validate_record(portable(lat=lat, lon=lon, grid_km=0.1)))


def test_misaligned_time_is_rejected():
    assert any("aligned" in e for e in validate_record(portable(time="2026-12-01T10:13:00Z")))
    assert any("aligned" in e for e in validate_record(stationary(time="2026-12-01T10:30:00Z")))
    assert any("look like" in e for e in validate_record(portable(time="2026-12-01 10:10:00")))


def test_ranges_and_types():
    assert any("outside" in e for e in validate_record(portable(pm25=-1.0)))
    assert any("outside" in e for e in validate_record(portable(humidity=140.0)))
    assert any("must be float" in e for e in validate_record(portable(pm25="31")))
    assert any("must be int" in e for e in validate_record(portable(n=True)))


def test_kinds_are_exclusive_and_ids_constrained():
    assert validate_record(portable(sensor="x"))
    assert validate_record(stationary(trip="x"))
    assert validate_record(stationary(sensor="Home by the lake"))  # spaces/capitals: names, not IDs


def test_measurement_required():
    r = portable(); del r["pm25"]; del r["pm10"]
    assert any("no measurement" in e for e in validate_record(r))


def test_build_refuses_and_verify_rejects_bad_records(tmp_path):
    key = b.derive_key(b"s", "x")
    with pytest.raises(ValueError):
        b.build_bundle([stationary(battery=80)], day="2026-12-01", key=key, prev_manifest=None)
    # A publisher who bypasses build_bundle still gets rejected by every verifier.
    bad = stationary(lat=12.30123)
    data = b.canonical(bad) + b"\n"
    body = {"format": b.FORMAT, "publisher": key.public(), "date": "2026-12-01", "record_schema": "csn-record/1",
            "data_sha256": b.sha256_hex(data), "count": 1, "prev": None, "created": "2026-12-02T00:00:00Z"}
    b.write_bundle(tmp_path, data, {**body, "sigs": key.sign(b.canonical(body))})
    errors = b.verify_directory(tmp_path).errors
    assert any("grid-cell centre" in e for e in errors)


def test_json_schema_matches_fields():
    js = json_schema()
    assert set(js["properties"]) == set(FIELDS)
    assert js["additionalProperties"] is False
    json.dumps(js)
