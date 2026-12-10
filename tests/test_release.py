"""The private release filter for public air-quality data.

Test intent:
- No released record may sit within the exclusion distance of any place the
  owner stayed: long stays, short visits, both ends of a data gap, and the
  first/last fix.
- Readings faster than walking/cycling pace, and anything inside the hold
  window, are never released.
- Only the six allowed metrics leave; device fingerprints never do.
- Trip IDs are stable for one secret, differ across secrets and across trips.
- The spatial/time index agrees with a brute-force check.
- Coordinates are tracks around an arbitrary inland point, not anyone's home.
"""

import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from csn import release as rel


ORIGIN = (12.30, 76.60)  # arbitrary
T0 = datetime(2026, 11, 1, 6, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=10)
SECRET = b"test-secret"


def east(lat, lon, km):
    return lat, lon + km / (rel.KM_PER_DEG_LAT * math.cos(math.radians(lat)))


def stay(lat, lon, start, minutes, step_s=30, jitter_m=20):
    rng = random.Random(int(start.timestamp()))
    out = []
    for k in range(int(minutes * 60 // step_s) + 1):
        dlat = rng.uniform(-jitter_m, jitter_m) / 1000 / rel.KM_PER_DEG_LAT
        out.append(rel.Reading(start + timedelta(seconds=k * step_s), lat + dlat, lon,
                               5.0, {"pm25": 30.0, "pm10": 50.0, "battery": 80.0}))
    return out


def walk(lat, lon, start, km, speed_kmh=5.0, step_s=30):
    out = []
    steps = int(km / speed_kmh * 3600 // step_s)
    for k in range(1, steps + 1):
        plat, plon = east(lat, lon, km * k / steps)
        out.append(rel.Reading(start + timedelta(seconds=k * step_s), plat, plon, 5.0,
                               {"pm25": 40.0, "pm1": 20.0, "voc_index": 100.0}))
    return out


def day_trip(base=ORIGIN, t0=T0, km=16.0, speed=5.0):
    """3h at an Airbnb, walk km east, 3h at a friend's, return the readings and stay points."""
    a = stay(*base, t0, 180)
    w = walk(*base, a[-1].ts, km, speed)
    b_point = east(*base, km)
    b = stay(*b_point, w[-1].ts + timedelta(seconds=30), 180)
    return a + w + b, [base, b_point]


def released(readings, policy=rel.ReleasePolicy(), now=NOW, secret=SECRET):
    return rel.release_portable(readings, secret=secret, now=now, policy=policy)


def test_releases_only_the_middle_of_a_long_walk():
    readings, stays = day_trip(km=16.0)
    result = released(readings)
    assert result.records, result.stats
    for rec in result.records:
        for s in stays:
            # The published cell centre can be up to ~half a diagonal from the
            # raw point, so check the raw rule on the stats and the cell loosely.
            assert rel.haversine_km(rec["lat"], rec["lon"], *s) > 5.0 - 5.0 * 0.71
    assert result.stats["dropped_near_stay"] > 0


def test_no_raw_reading_within_exclusion_survives():
    readings, stays = day_trip(km=16.0)
    policy = rel.ReleasePolicy(grid_km=0.001, min_group_size=1)  # near-raw positions
    result = released(readings, policy)
    assert result.records
    for rec in result.records:
        for s in stays:
            assert rel.haversine_km(rec["lat"], rec["lon"], *s) > 5.0 - 0.01


def test_short_cafe_visit_is_a_stay():
    a = stay(*ORIGIN, T0, 180)
    w1 = walk(*ORIGIN, a[-1].ts, 12.0)
    cafe = east(*ORIGIN, 12.0)
    c = stay(*cafe, w1[-1].ts + timedelta(seconds=30), 20)
    w2 = walk(*cafe, c[-1].ts, 12.0)
    end = east(*cafe, 12.0)
    b = stay(*end, w2[-1].ts + timedelta(seconds=30), 180)
    policy = rel.ReleasePolicy(grid_km=0.001, min_group_size=1)
    result = released(a + w1 + c + w2 + b, policy)
    assert result.records
    for rec in result.records:
        assert rel.haversine_km(rec["lat"], rec["lon"], *cafe) > 5.0 - 0.01


def test_data_gap_ends_are_treated_as_stays():
    w1 = walk(*ORIGIN, T0, 20.0)
    gap_end_point = (w1[-1].lat, w1[-1].lon)
    # Phone silent for an hour, then the walk resumes from the same spot.
    w2 = walk(*gap_end_point, w1[-1].ts + timedelta(hours=1), 20.0)
    policy = rel.ReleasePolicy(grid_km=0.001, min_group_size=1)
    result = released(w1 + w2, policy)
    assert result.records
    for rec in result.records:
        assert rel.haversine_km(rec["lat"], rec["lon"], *gap_end_point) > 5.0 - 0.01
        assert rel.haversine_km(rec["lat"], rec["lon"], *ORIGIN) > 5.0 - 0.01


def test_both_ends_of_a_gap_are_protected_when_far_apart():
    # Phone goes quiet at A (e.g. arrives somewhere) and wakes 40 km away at B
    # two hours later. Neither A nor B may be revealed.
    w1 = walk(*ORIGIN, T0, 20.0)
    a = (w1[-1].lat, w1[-1].lon)
    b = east(*a, 40.0)
    w2 = walk(*b, w1[-1].ts + timedelta(hours=2), 20.0)
    policy = rel.ReleasePolicy(grid_km=0.001, min_group_size=1)
    result = released(w1 + w2, policy)
    assert result.records
    for rec in result.records:
        assert rel.haversine_km(rec["lat"], rec["lon"], *a) > 5.0 - 0.01
        assert rel.haversine_km(rec["lat"], rec["lon"], *b) > 5.0 - 0.01


def test_vehicle_speed_is_dropped():
    readings, _ = day_trip(km=60.0, speed=40.0)
    result = released(readings)
    assert result.records == []
    assert result.stats["dropped_fast"] > 0


def test_hold_window_blocks_recent_readings():
    readings, _ = day_trip(km=16.0)
    assert released(readings, now=T0 + timedelta(days=3, hours=23)).records == []
    assert released(readings, now=T0 + timedelta(days=5)).records


def test_only_allowed_metrics_and_fields_leave():
    readings, _ = day_trip(km=16.0)
    allowed = {"trip", "kind", "time", "bucket_minutes", "lat", "lon", "grid_km", "n",
               *rel.RELEASED_METRICS}
    for rec in released(readings).records:
        assert set(rec) <= allowed
        assert "battery" not in rec and "voc_index" not in rec and "gps_accuracy" not in rec


def test_inaccurate_and_missing_fixes_are_dropped():
    bad = [rel.Reading(T0, None, None, None, {"pm25": 1.0}),
           rel.Reading(T0 + timedelta(seconds=30), *ORIGIN, 500.0, {"pm25": 1.0})]
    result = released(bad)
    assert result.records == []
    assert result.stats["dropped_no_fix"] == 1
    assert result.stats["dropped_inaccurate"] == 1


def test_trip_ids_stable_per_secret_and_distinct_across_trips():
    d1, _ = day_trip(t0=T0)
    d2, _ = day_trip(t0=T0 + timedelta(days=1))
    first = {r["trip"] for r in released(d1 + d2).records}
    again = {r["trip"] for r in released(d1 + d2).records}
    other = {r["trip"] for r in released(d1 + d2, secret=b"another").records}
    assert len(first) == 2
    assert first == again
    assert first.isdisjoint(other)


def test_empty_secret_refused():
    with pytest.raises(ValueError):
        released([], secret=b"")


def test_naive_timestamps_refused():
    with pytest.raises(ValueError):
        released([rel.Reading(datetime(2026, 1, 1), *ORIGIN, 5.0, {"pm25": 1.0})])


def test_grid_snap_is_consistent_and_close():
    rng = random.Random(1)
    for _ in range(500):
        lat = rng.uniform(-60, 60)
        lon = rng.uniform(-179, 179)
        clat, clon = rel.snap_to_grid(lat, lon, 5.0)
        assert rel.haversine_km(lat, lon, clat, clon) <= 5.0 * 0.75
        assert rel.snap_to_grid(clat, clon, 5.0) == (clat, clon)


def test_stay_index_matches_brute_force():
    rng = random.Random(7)
    stays = [rel.Stay(ORIGIN[0] + rng.uniform(-0.5, 0.5), ORIGIN[1] + rng.uniform(-0.5, 0.5),
                      T0 + timedelta(minutes=rng.randint(0, 5000)),
                      T0 + timedelta(minutes=rng.randint(5000, 6000))) for _ in range(60)]
    index = rel._StayIndex(stays, 5.0, 20.0)
    for _ in range(3000):
        lat = ORIGIN[0] + rng.uniform(-0.7, 0.7)
        lon = ORIGIN[1] + rng.uniform(-0.7, 0.7)
        brute = any(rel.haversine_km(lat, lon, s.lat, s.lon) <= 5.0 for s in stays)
        assert index.near_in_space(lat, lon) == brute
        ts = T0 + timedelta(minutes=rng.randint(-100, 7000))
        brute_t = any(s.start - timedelta(minutes=20) <= ts <= s.end + timedelta(minutes=20)
                      for s in stays)
        assert index.near_in_time(ts) == brute_t


def test_policy_validation():
    with pytest.raises(ValueError):
        rel.ReleasePolicy(grid_km=0)
    with pytest.raises(ValueError):
        rel.ReleasePolicy(hold_days=-1)


def test_stationary_is_hourly_pm_at_snapped_point_with_hold():
    readings = [rel.Reading(T0 + timedelta(minutes=m), metrics={"pm25": 10.0 + m % 3, "co2": 900.0,
                                                               "humidity": 70.0})
                for m in range(0, 180)]
    result = rel.release_stationary(readings, public_lat=12.31, public_lon=76.61,
                                    sensor_id="cube-public", now=NOW)
    assert len(result.records) == 3
    cell = rel.snap_to_grid(12.31, 76.61, 5.0)
    for rec in result.records:
        assert (rec["lat"], rec["lon"]) == cell
        assert "co2" not in rec and "humidity" not in rec
        assert rec["time"].endswith(":00:00Z")
    assert rel.release_stationary(readings, public_lat=12.31, public_lon=76.61,
                                  sensor_id="cube-public", now=T0 + timedelta(days=1)).records == []
