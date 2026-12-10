"""The record schema every contributor publishes (csn-record/1).

A record is one averaged reading for one grid cell over one time bucket. The
schema is strict on purpose: unknown fields are rejected (so battery levels,
device names, accuracy values or labels can't leak), and coordinates must be
the exact centre of a grid cell (so a precise location can't be published, even
by mistake). The verifier applies the same rules, so a bundle that breaks them
is rejected by every viewer, not just by honest publishers.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from .release import snap_to_grid

RECORD_SCHEMA = "csn-record/1"
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00Z$")
ID_RE = re.compile(r"^[0-9a-z_-]{1,64}$")
MIN_GRID_KM = 1.0

# field -> (type, required, (min, max) or None, description)
FIELDS: Dict[str, tuple] = {
    "kind": (str, True, None, '"stationary" (fixed sensor) or "portable" (moving sensor)'),
    "time": (str, True, None, "start of the time bucket, UTC, YYYY-MM-DDTHH:MM:00Z, aligned to bucket_minutes"),
    "bucket_minutes": (int, True, (1, 1440), "length of the averaging bucket; must divide 1440"),
    "lat": (float, True, (-90, 90), "latitude of the grid-cell centre (never the sensor's real position)"),
    "lon": (float, True, (-180, 180), "longitude of the grid-cell centre"),
    "grid_km": (float, True, (MIN_GRID_KM, 100), "grid-cell size in km; at least 1"),
    "n": (int, True, (1, 100000), "number of raw readings averaged into this record"),
    "trip": (str, False, None, "portable only: per-trip ID, an HMAC under the contributor's secret"),
    "sensor": (str, False, None, "stationary only: the contributor's own short name for the sensor, not a device model or place"),
    "pm1": (float, False, (0, 2000), "PM1, µg/m³"),
    "pm25": (float, False, (0, 2000), "PM2.5, µg/m³"),
    "pm10": (float, False, (0, 3000), "PM10, µg/m³"),
    "temperature": (float, False, (-60, 70), "°C"),
    "humidity": (float, False, (0, 100), "% relative humidity"),
    "pressure": (float, False, (300, 1100), "hPa"),
}
METRICS = ("pm1", "pm25", "pm10", "temperature", "humidity", "pressure")


def validate_record(rec: Any) -> List[str]:
    """Problems with one record, or an empty list."""
    if not isinstance(rec, dict):
        return ["record is not an object"]
    errors: List[str] = []
    extra = sorted(set(rec) - set(FIELDS))
    if extra:
        errors.append(f"unknown field(s) {extra}: only the schema's fields may be published")
    for name, (typ, required, rng, _) in FIELDS.items():
        if name not in rec:
            if required:
                errors.append(f"missing required field {name!r}")
            continue
        v = rec[name]
        if typ is float:
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        elif typ is int:
            ok = isinstance(v, int) and not isinstance(v, bool)
        else:
            ok = isinstance(v, str)
        if not ok:
            errors.append(f"{name} must be {typ.__name__}")
            continue
        if rng and not (rng[0] <= v <= rng[1]):
            errors.append(f"{name}={v} outside {rng[0]}..{rng[1]}")
    if errors:
        return errors

    kind = rec["kind"]
    if kind not in ("stationary", "portable"):
        errors.append('kind must be "stationary" or "portable"')
    if kind == "portable" and ("trip" not in rec or "sensor" in rec):
        errors.append("portable records carry a trip ID and no sensor name")
    if kind == "stationary" and ("sensor" not in rec or "trip" in rec):
        errors.append("stationary records carry a sensor name and no trip ID")
    for key in ("trip", "sensor"):
        if key in rec and not ID_RE.match(rec[key]):
            errors.append(f"{key} must be 1-64 chars of [0-9a-z_-]")
    if not any(m in rec for m in METRICS):
        errors.append("record has no measurement")

    bucket = rec["bucket_minutes"]
    if 1440 % bucket:
        errors.append("bucket_minutes must divide 1440")
    if not TIME_RE.match(rec["time"]):
        errors.append("time must look like 2026-12-10T04:00:00Z")
    else:
        t = datetime.strptime(rec["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if (t.hour * 60 + t.minute) % bucket:
            errors.append(f"time is not aligned to its {bucket}-minute bucket")

    centre = snap_to_grid(rec["lat"], rec["lon"], rec["grid_km"])
    if abs(centre[0] - rec["lat"]) > 1e-5 or abs(centre[1] - rec["lon"]) > 1e-5:
        errors.append("lat/lon is not a grid-cell centre: exact positions may not be published")
    return errors


def json_schema() -> dict:
    """The same rules as JSON Schema (draft 2020-12), for other implementations.

    The grid-centre and bucket-alignment rules can't be expressed in JSON
    Schema; they're in the description and enforced by ``validate_record``.
    """
    props = {}
    for name, (typ, _req, rng, desc) in FIELDS.items():
        p: dict = {"description": desc, "type": {"str": "string", "int": "integer", "float": "number"}[typ.__name__]}
        if rng:
            p["minimum"], p["maximum"] = rng
        props[name] = p
    props["kind"]["enum"] = ["stationary", "portable"]
    props["time"]["pattern"] = TIME_RE.pattern
    props["trip"]["pattern"] = props["sensor"]["pattern"] = ID_RE.pattern
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": RECORD_SCHEMA,
        "title": "Citizen Sensor Network record",
        "description": "One averaged reading for one grid cell over one time bucket. lat/lon must be the centre "
                       "of the grid cell given by grid_km (see csn.release.snap_to_grid); time must be aligned "
                       "to bucket_minutes. Unknown fields are not allowed.",
        "type": "object",
        "additionalProperties": False,
        "required": [n for n, f in FIELDS.items() if f[1]],
        "properties": props,
        "oneOf": [
            {"properties": {"kind": {"const": "portable"}}, "required": ["trip"], "not": {"required": ["sensor"]}},
            {"properties": {"kind": {"const": "stationary"}}, "required": ["sensor"], "not": {"required": ["trip"]}},
        ],
        "anyOf": [{"required": [m]} for m in METRICS],
    }
