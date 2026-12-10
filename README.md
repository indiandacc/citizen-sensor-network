# Citizen Sensor Network

Air-quality readings from citizens, published so that no single server, domain
or company can take them down, and without revealing where contributors live
or travel.

Why we're building it, and in what spirit: [VISION.md](VISION.md).
What we do to protect contributors, and what you should do too: [PRIVACY.md](PRIVACY.md).
How to set up your own publisher: [PUBLISHING.md](PUBLISHING.md).

**Status:** early. The release filter, the record schema, signed daily bundles
and a verifying map viewer exist. One fixed sensor publishes hourly. Onboarding
other contributors waits until quality control has a design that doesn't cost
contributor privacy.

## Design in one page

1. **Release filter (this repo, `src/csn/release.py`).** Runs on the
   contributor's own machine. Raw readings never leave it; only the filter's
   output may.
2. **Signed daily bundles** (next). One file per contributor per day, signed
   with Ed25519 and chained to the previous day by hash. Anyone can verify them,
   with no trusted server.
3. **Many copies:** IPFS, torrents and git mirrors. Losing one host loses nothing.
4. **Announcements on Nostr:** a signed note per new bundle, sent to many relays.
5. **A static app:** fetches from many sources, checks every signature in the
   browser, and draws the map. It's reachable by IPFS address, ENS name, a Tor
   onion address, disposable domains, or as a saved file.
6. **Publishing only over Tor, failing closed.**

## The release rules

Portable sensor:

| Rule | Default |
|---|---|
| Drop readings with no GPS fix or accuracy worse than | 100 m |
| A **stay** is any span within 200 m lasting at least | 15 min |
| Both ends of a data gap of at least 15 min, and the first and last fix, also count as stays | — |
| Drop everything within this distance of any stay | 5 km |
| ...and within this time of a stay's start or end | 20 min |
| Drop readings faster than (vehicle cabin air) | 25 km/h |
| Snap to a grid of | 5 km |
| Average per trip, cell and time bucket of | 10 min |
| Drop groups smaller than | 3 readings |
| Hold everything back for | 4 days |
| Trip ID | HMAC-SHA256(secret, trip start), first 16 hex characters |

Stationary sensor: hourly PM means at one fixed public point, chosen by the
contributor and snapped to the grid; same hold.

### What never leaves

Only `pm1`, `pm25`, `pm10`, `temperature`, `humidity`, `pressure` are released
(stationary: PM only). Battery level, GPS accuracy, VOC/NOx indexes and indoor
gases are device fingerprints or show when people are home.

### What it costs

Measured against a real multi-month portable-sensor history, the strictest
settings release well under 1% of readings. A personal portable sensor spends
nearly all its time near the places its owner stays. **Stationary outdoor sensors at a blurred point
are where a privacy-preserving network gets its data.**

## Development

```
python -m pip install -e '.[dev]'
python -m pytest
```

No runtime dependencies. Python 3.10+.

## Licence

Code: [GNU AGPL v3.0](LICENSE). Published data: [ODbL v1.0](DATA_LICENSE.md),
attributed to "Citizen Sensor Network contributors".
