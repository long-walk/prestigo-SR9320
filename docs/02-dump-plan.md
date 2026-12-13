# Route A — getting the data out over USB

Goal: back up what the M29W640GT holds, with no soldering. Current state:
**done - the read primitive is found, stable, and as fast as full-speed USB allows
(61,800 B/s, complete export in 9 s).** The line in earlier versions of this file, "the
transfer is slow (64 B/s)", was a property of the reader and not of the remote: see
[01-protocol.md](01-protocol.md) §6.1/§6.2 for what exactly in the polling loop caused it.

## What the transfer actually is

Working hypothesis (best fit for the evidence): the bulk stream we can trigger is
**the PC-sync export bundle**, not a linear walk over the whole chip:

* it is mostly `0xFF` (unused slots) with sparse records;
* the records are user data: device slots of stride **0x6B (107 bytes)** marked
  `30 00 01 00 02 00 <slot>` and the user's own names (`Projektor`, `Receiver`,
  `UPC Box`, `Licht`, `PC`, `Fernsehen`) plus IR parameter bytes;
* it starts at a different place depending on the arming recipe / device state — **refuted**:
  every arm returns the same 262,148 bytes from the beginning (01-protocol.md §5);

If that is right, one completed stream is already the meaningful backup, and the
remaining megabytes are the factory firmware + IR library (not user-created data).
This has to be *proven*, not assumed — see the verification list below.
**Proven meanwhile**: no record index above `0x03` exists and the stream ends at these 262,148
bytes, so this one block is the whole thing that can be read out (01-protocol.md §4, §5).

## Operating rules (each one was learned the hard way, by resetting the remote)

1. **Serve `EP1 IN` enough for a reply to start.** It was written here that the firmware produces
   ≤1 packet/s and that polling only `EP2` resets the remote; both were host artefacts. What is
   true: the answer begins on `EP1` (length header, then 16-byte chunks), so a stream that is never
   served there does not get going - but once it runs, `EP2` alone delivers the whole window
   (01-protocol.md §3, §6 rule 3).
2. **Never write EP1 OUT while a transfer is running.** Bulk-OUT ZLPs are safe,
   EP1 writes during a stream are fatal (device resets).
3. **Wait for the answer you asked for, not for silence.** Silence before the first packet looks
   exactly like a finished transfer, and the frame sent then is what resets the remote; the first
   packet can need a few seconds, and after an early exit the report channel still has the rest of
   the answer in it (01-protocol.md §6 rule 6). The old advice here ("a report takes ~5 s, a short
   drain leaves the queue half full") was the same 1 s-timeout illusion.
4. **Do not abandon a half-read transfer** - a later command into a stalled stream resets the
   device. What works: stop the stream on purpose with a USB reset and wait for it to
   re-enumerate (~1 s), which is what the reader does at the end of a partial read.
5. **Do not pace the reads.** They were paced here ("10 ms between packets"); no pacing is needed -
   full-speed bulk is one 64-byte packet per millisecond frame and the remote keeps up
   (01-protocol.md §6.1).
6. One file per window + a JSONL manifest with sizes/SHA-256, so a partial run can
   never be mistaken for the finished backup.

## Tools

| tool | purpose |
|---|---|
| `reverse-engineering/tools/device_info.py` | one-shot **device report**: USB identity (sysfs, no traffic), decoded identity/version record, the small records, export-cycle state and the user data found in it; `--probe` reads it live from EP1 and refuses to run while the bulk stream is active |
| `reverse-engineering/tools/dump_windows.py` | the dumper: arms a recipe, then reads EP2 while continuously draining EP1; one file per window, auto re-arm after a reset, manifest with SHA-256 |
| `reverse-engineering/tools/stitch.py` | `assemble` merges windows by detecting real overlaps (and flags duplicates/gaps), `report` shows erased-vs-data regions + landmarks (device slots, names), `compare` diffs two chunks |
| `reverse-engineering/tools/analyze_dump.py` | `compare` two full passes (must be identical), `report` for a real 8 MB image (M32C endianness proof, 64 KiB block map, signature scan, string table) |
| `reverse-engineering/tools/survey_records.py` | patient record-index survey (drains to silence, measures the rate, fingerprints each record) |
| `reverse-engineering/tools/proto.py`, `reverse-engineering/tools/recon.py`, `reverse-engineering/tools/probe_index.py` | interactive recon/experiments and the discovery history in their log files |

Recipes: `reverse-engineering/tools/experiments/arm_rec4.txt` (full: records 1,2,3 then the bulk
stream), `reverse-engineering/tools/experiments/arm_min.txt` (select 3 + execute).

## Verification list before calling it "the backup"

1. **Termination**: does one stream end by itself (header length, a final short
   packet, or silence) and at what size? → **answered 2026-12-09**: silence after
   262,148 bytes = the announced `0x40000` plus the 4-byte header
   (`reverse-engineering/tools/past_the_window.py`).
2. **Idempotence**: arm + read again on a freshly power-cycled remote; a defined
   export must reproduce byte-identically (`stitch.py compare`). → **answered**:
   four passes (12-07, three on 12-08, 12-09) agree byte for byte, SHA-256
   `cec678fbcba85f01…`.
3. **Completeness**: search the stream for every user-visible item (all configured
   devices, favourites, activity names, learned buttons, icon customisations,
   settings such as backlight/wake). Anything the owner can see on screen must
   appear in the image. → devices, activities, macros, button tables and IR codes
   are in it; the **general settings are not** (searched for the language names and
   for plausible value tuples, 01-protocol.md §10.5) - the one item still open, and
   it needs a differential in which only a setting changes.
4. **Coverage of the 8 MB**: unless a seek is found, state honestly which flash
   regions this covers and which it does not; the rest is only reachable via a
   TSOP48 read (`docs/00-findings.md` §5 has the programmer options). → **no seek
   exists**: no record above `0x03`, no effect of the frame arguments. This block
   and nothing else is readable over USB.
5. **Two independent passes + SHA-256**, then three copies (two local, one off
   this machine). Never write to the remote. → done for this block.
