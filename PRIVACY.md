# Privacy

This network publishes measurements of the air, never of people. This page
lists every precaution the code takes, and the ones we urge every contributor
to take. Several of them were learned the hard way while building the first
publisher; those are marked **lesson**.

Nothing here is legal advice. Know the law where you live and the risk you're
taking before you publish anything.

## What the code does for you

**Raw readings never leave your machine.** Only the release filter's output is
published. It runs locally, before anything is signed.

**Portable sensors** (`csn.release.release_portable`):

| Rule | Default | Why |
|---|---|---|
| Drop readings without a GPS fix, or with accuracy worse than | 100 m | Bad fixes are noise and can mislabel places |
| A **stay** is any span within 200 m lasting at least | 15 min | Homes, workplaces, friends, clinics |
| Both ends of a data gap (≥ 15 min), and the first and last fix, also count as stays | — | A phone usually goes quiet when someone has stopped |
| Drop everything within this distance of any stay | 5 km | The trail never leads to a door |
| …and within this time of a stay's start or end | 20 min | Trims arrivals and departures |
| Drop readings faster than | 25 km/h | Cabin air isn't street air (raise it knowingly) |
| Snap to a grid of | 5 km | Positions are cells, never points |
| Average per trip, cell and time bucket of | 10 min | No second-by-second trail |
| Drop groups smaller than | 3 readings | A lone reading is a pinpoint |
| Hold everything back for | 4 days | Never reveal where someone is now |
| Release only | `pm1`, `pm25`, `pm10`, `temperature`, `humidity`, `pressure` | Battery, GPS accuracy and VOC/NOx indexes are device fingerprints or indoor signals |

These defaults are deliberately strict. You can loosen them, but do it
knowingly, and look at the output before publishing (see the checklist).

**Fixed sensors** (`csn.release.release_stationary`) publish hourly PM means at
one public point you choose, snapped to the grid.

**The schema enforces this for everyone** ([SCHEMA.md](SCHEMA.md)). Every
viewer rejects a record that has an extra field, a position that isn't a
grid-cell centre, a grid finer than 1 km, or a misaligned time. That holds even
for a publisher who doesn't use this code.

**Identities carry no names.** A fixed sensor has one long-lived key; each
portable trip gets its own key, derived from a secret that stays on your
machine (`csn.bundle.derive_key`). Without that secret, two trips can't be
linked to each other or to your fixed sensor. Viewers show only the sensor's
kind and a key ID.

## What you have to do yourself

**Lesson: one contributor makes per-trip identities meaningless.** If you're
the only person publishing portable data, everyone knows every trip is yours,
however unlinkable the keys are. The network can then show "this person was in
this cell on this date". **Hold portable data back until other contributors are
publishing too.** Fixed sensors are fine to publish alone.

**Lesson: choose your fixed sensor's public point; never derive it.** A fixed
sensor with no GPS needs a location. Pick one deliberately, such as your town's
centre or a public landmark nearby, and never correct it to your real address
later. An early version guessed "home" as the cell where a portable sensor
spent the most time. That turned out to be a place its owner had stayed for
weeks, not home: wrong data, and a revealed place.

**Your raw data is the most sensitive copy.** The filter protects what you
publish, not what you keep. Encrypt the disk, delete raw GPS once it's been
released, and remember that a seized or stolen device exposes everything the
filter hid.

**Signatures are evidence.** A signature proves which key published a reading,
and that can't be denied later. If your device and key are ever tied to you,
so is everything they signed.
- Keep keys only where you publish from, and encrypt them at rest.
- Never fund a publishing account, or anything it pays for, from an account in
  your name.

**Keep your publishing identity separate from your personal one:**
- Use a separate email and account.
- Use a project-only git name and email in the publishing repository, from the
  first commit.
- Commit with UTC timestamps (`TZ=UTC`), so your time zone isn't recorded.
- **Lesson:** never *transfer* a repository from a personal account. Transfers
  leave a public redirect from the old name. Push a fresh history to the new
  account instead.
- Writing style, posting times and mentioning the project from personal
  accounts can link you too.

**Hosts see your IP address.** A git host or pinning service sees where each
push comes from, even if the public doesn't. Publishing over Tor closes that
gap. It's planned here but not built yet.

**Review exactly what a commit publishes before you push it.** Build the site
locally and look at it, or list the records it contains. If you publish
something by mistake, take it down at once: replace the history, or delete and
recreate the repository. Then assume copies may already exist. Published data
can't be recalled.

**Your phone keeps its own location history.** OS-level location history and
app backups are outside this system. Check them separately.

**Not privacy, but it breaks trust:** on Windows, git may convert line endings
in published files, and every signature then fails to verify. Put `* -text` in
the site repository's `.gitattributes` and set `core.autocrlf=false`.

## Pre-publish checklist

- [ ] The filter ran on this machine, and raw data isn't anywhere in the output folder.
- [ ] Portable data is held back, or other contributors are publishing too.
- [ ] Your fixed sensor's public point was chosen by you, not derived from GPS.
- [ ] `csn.bundle.verify_directory` passes for every publisher folder.
- [ ] You've looked at the built page (or the records) and they show nothing you don't want public.
- [ ] Commits use the project-only identity and UTC timestamps.
- [ ] You're pushing from the publishing-only account, with a key scoped to the site repository.
- [ ] Keys and secrets are outside every repository and readable only by you.
- [ ] You understand your local law and your personal risk.
