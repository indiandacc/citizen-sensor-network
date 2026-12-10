# Vision

## Why

The air we breathe is a shared fact. Everyone in a street breathes the same
air, and everyone deserves to know whether it's clean. Knowing is how people
decide when to open a window, when a child plays outside, and what to ask of
those who govern.

Air-quality data is data about our wellbeing. It should be easy to measure,
easy to share, easy to check and hard to make disappear.

This project starts in India, with the national monitoring stations (CPCB)
and the national air-quality bands (NAQI) as its reference. The design works
anywhere, and anyone with a sensor should eventually be able to take part.

## The spirit: d/acc

We build in the spirit of **d/acc**: decentralised, defensive, democratic
acceleration. The aim is technology that strengthens defence, spreads power
out, and increases people's agency, rather than concentrating control.

For this project that means:

- people measure their own air and publish it themselves;
- no single server, company or domain is required for the data to exist;
- the tools protect the people who contribute, not just the data.

## Principles

**Privacy by construction.** We publish measurements of the environment,
never of people. Raw readings stay on the contributor's own machine. Only
filtered records leave it:
- positions are blurred to grid cells;
- portable data is held back for days;
- places where someone stays are removed;
- each trip gets its own unlinkable identity.

The record schema is strict: a viewer rejects any record with an extra field
or a position that isn't a grid-cell centre. Exact locations and device
details can't be published, even by mistake. See [SCHEMA.md](SCHEMA.md).

**Verifiability over trust.** Every day's data is signed twice: with Ed25519,
and with ML-DSA-65, a post-quantum signature. Both must verify. Each day is
chained to the previous one by hash, so history can't be quietly rewritten,
not even by its publisher. A viewer checks everything itself; mirrors and
hosts don't need to be trusted.

**Resilience.** Data that exists in one place can be removed from one place.
The goal is many copies:
- mirrors and git repositories;
- content-addressed storage such as IPFS;
- announcements over many independent relays such as Nostr;
- a viewer that can be opened from several addresses, an onion service, or a
  saved file.

Most of this is planned, not built. See *Status*.

**Openness.** The code is open so that anyone can read exactly what is
collected, what is removed and what is published, and can run it themselves.

The code is licensed under the **GNU AGPL v3.0** ([LICENSE](LICENSE)): anyone
who runs a modified version as a service must share their changes. Published
data is under the **ODbL v1.0** ([DATA_LICENSE.md](DATA_LICENSE.md)): open to
use and build on, with attribution and share-alike.

**Defence over offence.** Nothing here watches contributors or viewers. No
accounts, no tracking, no profiles. Identities are keys, not people. If a
feature would make it easier to find a contributor, it doesn't belong here.

**Credibility.** The easiest way to dismiss inconvenient data is to call it
wrong. Low-cost sensors drift and need checking. The plan has three parts:
- calibrate against reference stations;
- compare neighbouring sensors;
- let curators vouch for contributors they trust.

None of this is built yet, which is why the network only accepts its first
publisher today.

## What this is not

- **Not a platform for personal data.** It carries averaged environmental
  readings for grid cells, nothing about who lives where or who goes where.
- **Not a tool for evading lawful process for wrongdoing.** It protects people
  who share measurements of the air; it isn't built to hide anything else.
- **Not against governments.** Official monitoring stations are shown next to
  community data, with credit. Community sensors add coverage where official
  ones are sparse; they don't replace them.

## If sharing is restricted

Data about public health should be hard to suppress, because the people most
affected by bad air are often the ones least able to measure it, or to be
heard when they do.

The design helps in three ways:
- **Copies:** signed bundles can be mirrored by anyone, and losing one host
  loses nothing.
- **Signatures:** a copy can't be altered without detection, so mirrors can
  be strangers.
- **Contributor anonymity:** published data carries no names, and per-trip
  identities can't be linked.

Its limits, honestly:
- A determined adversary can still block websites, pressure hosts, or seize
  devices.
- Raw data on a contributor's own machine is the most sensitive copy, and no
  amount of cryptography protects a device someone else holds.
- Anonymity depends as much on habits as on code.

Anyone who contributes should understand the laws where they live and the
risks they personally face. Nothing in this repository is legal advice.

## How to take part

Today:
- **Read the code.** Start with the release filter and the schema.
- **Run the tests:** see the [README](README.md).
- **Open an issue.** Questions, criticism, privacy concerns and ideas are all
  welcome. Privacy weaknesses especially.

Publishing from new contributors comes later, once quality control exists that
doesn't cost contributors their privacy.

## Status

Early. What exists:
- the privacy filter;
- the record schema, enforced at build and verify time;
- signed, hash-chained daily bundles with hybrid post-quantum signatures;
- a single-file map viewer that verifies everything it shows.

Not yet built:
- mirroring over IPFS, Nostr and onion services;
- publishing only over Tor;
- a contributor kit;
- calibration and curation.
