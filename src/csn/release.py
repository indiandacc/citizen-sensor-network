"""Private release filter for public air-quality data.

Turns raw sensor readings into records that are safe to publish. Pure: no DB,
no network, no clock unless one is passed in. Raw readings never leave the
owner's machine; only the output of this module may.

Portable sensor (``release_portable``):

1. Drop readings without a GPS fix, or with ``gps_accuracy`` above the limit.
2. Find stays: any span of ``stay_min_minutes`` or more within
   ``stay_radius_m``. A data gap of ``stay_min_minutes`` or more is a stay at
   both of its ends, because the phone usually goes quiet when someone stops.
3. Drop every reading within ``exclusion_km`` of any stay, and every reading
   within ``trim_minutes`` of a stay's start or end.
4. Drop readings faster than ``max_speed_kmh`` (cabin air, not street air).
5. Drop anything newer than ``hold_days`` before ``now``.
6. Split what is left into trips; give each trip an ID that is an HMAC of its
   start time under the owner's secret (stable across re-runs, unlinkable
   without the secret).
7. Snap to a ``grid_km`` grid and average per (trip, cell, time bucket). Only
   ``RELEASED_METRICS`` are kept, and groups smaller than ``min_group_size``
   are dropped.

Stationary sensor (``release_stationary``): hourly means of the released
metrics, attached to one fixed public point the owner chose; same hold.
"""

from __future__ import annotations

import hashlib
import hmac
import math
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

EARTH_RADIUS_KM = 6371.0088
KM_PER_DEG_LAT = 111.32

# Only these leave the machine. Battery, GPS accuracy, VOC/NOx indexes and
# indoor gases are fingerprints or occupancy signals (see README, "What never leaves").
RELEASED_METRICS: Tuple[str, ...] = ("pm1", "pm25", "pm10", "temperature", "humidity", "pressure")
STATIONARY_METRICS: Tuple[str, ...] = ("pm1", "pm25", "pm10")


@dataclass(frozen=True)
class ReleasePolicy:
    """Owner-tunable release parameters. Defaults are the project proposal (see README)."""

    max_gps_accuracy_m: float = 100.0
    stay_radius_m: float = 200.0
    stay_min_minutes: float = 15.0
    exclusion_km: float = 5.0
    trim_minutes: float = 20.0
    max_speed_kmh: float = 25.0
    grid_km: float = 5.0
    bucket_minutes: int = 10
    min_group_size: int = 3
    hold_days: float = 4.0
    trip_gap_minutes: float = 15.0
    decimals: int = 1

    def __post_init__(self) -> None:
        positive = (
            "stay_radius_m", "stay_min_minutes", "grid_km", "bucket_minutes",
            "min_group_size", "trip_gap_minutes", "max_speed_kmh",
        )
        for name in positive:
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        for name in ("exclusion_km", "trim_minutes", "hold_days", "max_gps_accuracy_m"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must not be negative")


@dataclass(frozen=True)
class Reading:
    """One raw reading. ``ts`` must be timezone-aware."""

    ts: datetime
    lat: Optional[float] = None
    lon: Optional[float] = None
    gps_accuracy: Optional[float] = None
    metrics: Dict[str, Optional[float]] = field(default_factory=dict)


@dataclass(frozen=True)
class Stay:
    lat: float
    lon: float
    start: datetime
    end: datetime


@dataclass
class ReleaseResult:
    records: List[dict]
    stats: Dict[str, int]
    # Kept for the local preview only. Never publish these.
    stays: List[Stay]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def snap_to_grid(lat: float, lon: float, grid_km: float) -> Tuple[float, float]:
    """Centre of the grid cell holding (lat, lon).

    Rows are ``grid_km`` tall. Each row's cells are ``grid_km`` wide at that
    row's centre latitude, so cells stay roughly square away from the equator
    and every point in a row snaps consistently.
    """
    lat_step = grid_km / KM_PER_DEG_LAT
    row = math.floor((lat + 90.0) / lat_step)
    centre_lat = -90.0 + (row + 0.5) * lat_step
    centre_lat = max(-89.999, min(89.999, centre_lat))
    lon_step = grid_km / (KM_PER_DEG_LAT * max(math.cos(math.radians(centre_lat)), 1e-6))
    col = math.floor((lon + 180.0) / lon_step)
    centre_lon = -180.0 + (col + 0.5) * lon_step
    if centre_lon > 180.0:
        centre_lon -= 360.0
    return round(centre_lat, 5), round(centre_lon, 5)


def trip_id(secret: bytes, trip_start: datetime) -> str:
    """Stable per-trip public ID; unlinkable to other trips without ``secret``."""
    if not secret:
        raise ValueError("a non-empty release secret is required")
    message = trip_start.astimezone(timezone.utc).isoformat().encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()[:16]


def _minutes(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 60.0


def _require_aware(readings: Sequence[Reading]) -> None:
    for r in readings:
        if r.ts.tzinfo is None:
            raise ValueError("reading timestamps must be timezone-aware")


def detect_stays(fixes: Sequence[Reading], policy: ReleasePolicy) -> List[Stay]:
    """Stay points (radius/duration) plus both ends of every long data gap."""
    stays: List[Stay] = []
    radius_km = policy.stay_radius_m / 1000.0
    n = len(fixes)
    i = 0
    while i < n:
        j = i + 1
        while j < n and haversine_km(fixes[i].lat, fixes[i].lon, fixes[j].lat, fixes[j].lon) <= radius_km:
            # A long gap inside the window is handled by the gap rule below;
            # it must not stretch a short visit into a "long" stay or hide one.
            if _minutes(fixes[j - 1].ts, fixes[j].ts) >= policy.stay_min_minutes:
                break
            j += 1
        span = fixes[i:j]
        if len(span) > 1 and _minutes(span[0].ts, span[-1].ts) >= policy.stay_min_minutes:
            stays.append(Stay(
                lat=sum(r.lat for r in span) / len(span),
                lon=sum(r.lon for r in span) / len(span),
                start=span[0].ts,
                end=span[-1].ts,
            ))
            i = j
        else:
            i += 1
    for prev, cur in zip(fixes, fixes[1:]):
        if _minutes(prev.ts, cur.ts) >= policy.stay_min_minutes:
            stays.append(Stay(prev.lat, prev.lon, prev.ts, prev.ts))
            stays.append(Stay(cur.lat, cur.lon, cur.ts, cur.ts))
    # The first and last fixes are edges of the unknown, like a gap.
    if fixes:
        stays.append(Stay(fixes[0].lat, fixes[0].lon, fixes[0].ts, fixes[0].ts))
        stays.append(Stay(fixes[-1].lat, fixes[-1].lon, fixes[-1].ts, fixes[-1].ts))
    return stays


class _StayIndex:
    """Answers "within km of any stay?" and "within minutes of any stay?" fast.

    Space: stays bucketed into square-ish cells at least ``km`` wide; a query
    checks its own cell and the 8 around it, then confirms with haversine.
    Time: stay intervals widened by ``minutes``, merged, and bisected.
    """

    def __init__(self, stays: Sequence[Stay], km: float, minutes: float) -> None:
        self.km = km
        self.cell_deg = max(km, 0.001) / KM_PER_DEG_LAT
        self.cells: Dict[Tuple[int, int], List[Stay]] = defaultdict(list)
        for s in stays:
            self.cells[self._cell(s.lat, s.lon)].append(s)
        pad = timedelta(minutes=minutes)
        spans = sorted((s.start - pad, s.end + pad) for s in stays)
        merged: List[List[datetime]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        self.starts = [m[0] for m in merged]
        self.ends = [m[1] for m in merged]

    def _cell(self, lat: float, lon: float) -> Tuple[int, int]:
        # Longitude cells are widened by 1/cos(row-centre lat) so they are at
        # least km wide; using the row centre keeps stays and queries in the
        # same row on the same column scheme.
        row = math.floor(lat / self.cell_deg)
        r_lat = (row + 0.5) * self.cell_deg
        lon_deg = self.cell_deg / max(math.cos(math.radians(r_lat)), 0.05)
        return row, math.floor(lon / lon_deg)

    def near_in_space(self, lat: float, lon: float) -> bool:
        row, _ = self._cell(lat, lon)
        # Neighbouring rows can sit at a slightly different latitude, so look
        # one extra column either side to stay safe near cell edges.
        for dr in (-1, 0, 1):
            r_lat = (row + dr + 0.5) * self.cell_deg
            lon_deg = self.cell_deg / max(math.cos(math.radians(r_lat)), 0.05)
            col = math.floor(lon / lon_deg)
            for dc in (-2, -1, 0, 1, 2):
                for s in self.cells.get((row + dr, col + dc), ()):
                    if haversine_km(lat, lon, s.lat, s.lon) <= self.km:
                        return True
        return False

    def near_in_time(self, ts: datetime) -> bool:
        i = bisect_right(self.starts, ts) - 1
        return i >= 0 and ts <= self.ends[i]


def _bucket_start(ts: datetime, minutes: int) -> datetime:
    ts = ts.astimezone(timezone.utc)
    floored = (ts.hour * 60 + ts.minute) // minutes * minutes
    return ts.replace(hour=floored // 60, minute=floored % 60, second=0, microsecond=0)


def _mean_metrics(group: Sequence[Reading], metrics: Sequence[str], decimals: int) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for name in metrics:
        values = [r.metrics.get(name) for r in group]
        values = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
        if values:
            out[name] = round(sum(values) / len(values), decimals)
    return out


def release_portable(
    readings: Sequence[Reading],
    *,
    secret: bytes,
    now: datetime,
    policy: ReleasePolicy = ReleasePolicy(),
) -> ReleaseResult:
    """Apply the release rules to a portable sensor's raw readings."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not secret:
        raise ValueError("a non-empty release secret is required")
    _require_aware(readings)
    stats: Dict[str, int] = defaultdict(int)
    stats["input"] = len(readings)

    fixes: List[Reading] = []
    for r in sorted(readings, key=lambda x: x.ts):
        if r.lat is None or r.lon is None or not (math.isfinite(r.lat) and math.isfinite(r.lon)):
            stats["dropped_no_fix"] += 1
        elif r.gps_accuracy is not None and r.gps_accuracy > policy.max_gps_accuracy_m:
            stats["dropped_inaccurate"] += 1
        else:
            fixes.append(r)

    stays = detect_stays(fixes, policy)
    stats["stays"] = len(stays)

    # Speed is judged on the raw fix sequence, before anything is removed.
    fast = set()
    for prev, cur in zip(fixes, fixes[1:]):
        hours = (cur.ts - prev.ts).total_seconds() / 3600.0
        if hours > 0 and haversine_km(prev.lat, prev.lon, cur.lat, cur.lon) / hours > policy.max_speed_kmh:
            fast.add(id(cur))

    index = _StayIndex(stays, policy.exclusion_km, policy.trim_minutes)
    hold_cutoff = now - timedelta(days=policy.hold_days)
    kept: List[Reading] = []
    for r in fixes:
        if r.ts > hold_cutoff:
            stats["dropped_hold"] += 1
        elif index.near_in_space(r.lat, r.lon):
            stats["dropped_near_stay"] += 1
        elif index.near_in_time(r.ts):
            stats["dropped_trim"] += 1
        elif id(r) in fast:
            stats["dropped_fast"] += 1
        else:
            kept.append(r)

    # Trips: kept readings separated by no more than trip_gap_minutes.
    trips: List[List[Reading]] = []
    for r in kept:
        if trips and _minutes(trips[-1][-1].ts, r.ts) <= policy.trip_gap_minutes:
            trips[-1].append(r)
        else:
            trips.append([r])

    records: List[dict] = []
    for trip in trips:
        tid = trip_id(secret, trip[0].ts)
        groups: Dict[Tuple[float, float, datetime], List[Reading]] = defaultdict(list)
        for r in trip:
            cell = snap_to_grid(r.lat, r.lon, policy.grid_km)
            groups[(cell[0], cell[1], _bucket_start(r.ts, policy.bucket_minutes))].append(r)
        trip_records = 0
        for (clat, clon, bucket), group in sorted(groups.items(), key=lambda kv: kv[0][2]):
            if len(group) < policy.min_group_size:
                stats["dropped_small_group"] += len(group)
                continue
            values = _mean_metrics(group, RELEASED_METRICS, policy.decimals)
            if not values:
                stats["dropped_no_metrics"] += len(group)
                continue
            records.append({
                "trip": tid,
                "kind": "portable",
                "time": bucket.isoformat().replace("+00:00", "Z"),
                "bucket_minutes": policy.bucket_minutes,
                "lat": clat,
                "lon": clon,
                "grid_km": policy.grid_km,
                "n": len(group),
                **values,
            })
            stats["released_readings"] += len(group)
            trip_records += 1
        if trip_records:
            stats["trips"] += 1

    stats["records"] = len(records)
    return ReleaseResult(records=records, stats=dict(stats), stays=stays)


def release_stationary(
    readings: Sequence[Reading],
    *,
    public_lat: float,
    public_lon: float,
    sensor_id: str,
    now: datetime,
    policy: ReleasePolicy = ReleasePolicy(),
) -> ReleaseResult:
    """Hourly PM means at the owner's fixed public point (snapped to the grid)."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    _require_aware(readings)
    lat, lon = snap_to_grid(public_lat, public_lon, policy.grid_km)
    hold_cutoff = now - timedelta(days=policy.hold_days)
    stats: Dict[str, int] = defaultdict(int)
    stats["input"] = len(readings)
    hours: Dict[datetime, List[Reading]] = defaultdict(list)
    for r in readings:
        if r.ts > hold_cutoff:
            stats["dropped_hold"] += 1
            continue
        hours[r.ts.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)].append(r)
    records: List[dict] = []
    for hour, group in sorted(hours.items()):
        if len(group) < policy.min_group_size:
            stats["dropped_small_group"] += len(group)
            continue
        values = _mean_metrics(group, STATIONARY_METRICS, policy.decimals)
        if not values:
            stats["dropped_no_metrics"] += len(group)
            continue
        records.append({
            "sensor": sensor_id,
            "kind": "stationary",
            "time": hour.isoformat().replace("+00:00", "Z"),
            "bucket_minutes": 60,
            "lat": lat,
            "lon": lon,
            "grid_km": policy.grid_km,
            "n": len(group),
            **values,
        })
        stats["released_readings"] += len(group)
    stats["records"] = len(records)
    return ReleaseResult(records=records, stats=dict(stats), stays=[])
