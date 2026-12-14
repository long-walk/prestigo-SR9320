# 17 — The write that did not land: cross-device restore, recovery mode, and the vendor's arming reads

Written 2026-12-13, late evening. The first live write of the reader (v1.5.0, `--upload-user-data`)
was applied only partially by the remote; the device then went into a recovery mode and repaired
itself; the vendor software was brought in, and its three captures of the same evening turned out
to hold the answer - the frame was never the whole story, and the vendor's flow carries three
things the first attempt did not. The reader (v1.6.0) now carries all of them.

Coordinates are **file offsets** (payload only), as in docs/12 and docs/16; the reader's
coordinates are +4. All times local.

---

## A. What was run

| time | what | outcome |
|---|---|---|
| 12-12 19:01 | backup of the **Secound remote** (`prestigo-backup-Secound_Device/`) | 13 devices, 7 activities, 200 learned records, 4 favourites; data set 1,885,938; icon index 9,468 |
| 12-13 11:44 … 16:11 | backups of the **test unit** (`prestigo-backup-20261213_1144/`, `xtestbackup/`, `test_button_overwride/`, `test_button_overwride2/`) | the unit's own states; data set 1,960,884; icon index 9,264 |
| 20:52 | the Secound remote, backed up again (`prestigo_user_data_backup_20261213/`) | region 0 **byte-identical** to the 12-12 backup (sha256 `fb1c2047…`) |
| 20:55:32 | the cable is on the **test unit** (the rollback read is byte-identical to `test_button_overwride2/`, sha256 `51baaedd…`); `--upload-user-data` of the Secound image | frame acknowledged, 262,144 bytes sent in 15.1 s, **verify-by-re-read fails** |
| 21:02 | backup of the test unit (`prestigo_bad_user_date/`, sha256 `d5c1db94…`) | the hybrid state of §B |
| 21:25 | identity read | mode byte 0x0C = 0x00, data set 1,960,884 |
| ~22:20 | the owner finds the unit on screen in **Wiederherstellungsmodus** (recovery mode); buttons do not emit | - |
| 22:24:46 | second write, the repair image (= the Secound image) | acknowledged, sent in 13.1 s, **state unchanged** - the write was ignored (§C) |
| ~22:30 | `philips-usb-capture_3.pcap`: the vendor software's **repair action** | §D; result per the owner: the unit came back showing **one device** |
| ~22:40 | `philips-usb-capture_4.pcap`: the vendor software **restores `Test_export.bin`** | "all was back again" |
| 22:46 | backup `prestigo_test_backup_after_restore/` | region 0 = `f4f4b422…` = `Test_export.bin` **byte-identical** |
| ~23:05 | `philips-usb-capture_5.pcap`: the vendor software **restores `prestigo_user_data_backup_20261213/user_data_0.bin`** - the file this tool wrote | §D; the unit keeps the Secound config, everything works |
| 23:18 | backup `prestigo_test_backup_second_device_with_config_from_first_device/` | region 0 = `fb1c2047…` **byte-identical to the image that was sent** - and region 2 regenerated (§D.3) |

Two remotes, not one: the 20:52 backup carries the Secound remote's identity (data set 1,885,938,
icon index 9,468) and is byte-identical to its 12-12 backup; everything from 20:55 on carries the
test unit's (1,960,884 / 9,264) and its rollbacks match the unit's own backups byte for byte. The
restore was therefore **device to device** - the donor and the target differ in data set, icon set
and calibration - which is exactly the case docs/06 §B.5 refused to bless. It worked, in the end,
but only with the vendor's flow (§D); this tool's first attempt at the same frame did not (§B).

## B. The first write, and what the remote did with it

The frame and the image were right - docs/15 had them captured - and the remote acknowledged the
write and took all 262,144 bytes. What it stored is a hybrid: ~244 KB byte-identical to the image
(all 13 device records, 7 activities, 200 learned records with a valid directory, 4 favourite
records, most of settings and of bank copy 2), and 18,209 bytes that are not:

| what the remote did | file offset | detail |
|---|---|---|
| zeroed | 0 | the device-count byte, 13 → 0 |
| erased | 1–7 | the device-type descriptor → `FF` |
| zeroed | 2,141 | first activity slot's u16 id low byte, 07 → 00 |
| zeroed / kept its own | 16,702 | language 3 → **0**; volume & brightness kept the **unit's own** (2/80), not the image's (1/20) |
| zeroed | 61,092 | the favourites-area byte, 06 → 00 |
| not written | 74,057–74,080 | a 24-byte block that only the Secound image holds - the old `FF` stayed |
| **erased** | 110,592–131,071 | **IR bank copy 1** (header + 18 KB of timer samples): all `FF` but a 31-byte fixed prefix; the header rewritten with the canonical signature and the unit's old counter |
| kept stale | 241,664–249,855 | **IR bank copy 2**: header and first two sectors keep the unit's *old* samples; the rest took the image's |

The state was stable - the 21:02 backup, the verify read of 20:55 and a read of 21:25 agree - and
regions 1–6 never moved (all five of them byte-identical to the 16:11 backup). The remote showed
the devices anyway (its firmware scans the records; the count byte did not matter to the screen),
but the buttons did not emit - IR bank copy 1, the timer samples, was gone (§C).

What the remote was doing is not fully knowable from outside, but the shape is consistent: it
applied what it could reconcile with its own state and zeroed, erased or skipped what it could
not - the count, the descriptor, the language, the bank samples that were measured on *another*
unit, a 24-byte block it did not recognise. docs/06 §B.5 had said a donor of the same model "can
still differ"; this is what the difference costs when the write path does not carry the vendor's
preconditions (§D).

## C. Recovery mode, the self-repair, and the ignored write

Between 21:02 and 22:24 the unit repaired itself, without being asked - 24,142 bytes of region 0
moved on their own:

* **IR bank copy 1 was rebuilt from the Secound data** (header `0f d9 7f 2f …` + the full 18 KB -
  the image's bank had been buffered and was committed now);
* settings (German, volume 1, brightness 20), the activity id, the favourites byte and the 24-byte
  block were restored to the image's values;
* IR bank copy 2 was **re-timed with the unit's own samples** - its header rewritten
  (`27 e9 b3 77 25 c2 ff 3f …`, the canonical signature, a new counter), five zones restored to
  the unit's old samples, the rest re-timed with fresh ones - the unit's calibration, not the
  donor's;
* the padding tail (255,780–262,143, a `20 00` run in the image) was zeroed;
* the count byte went 00 → **FF**, and the descriptor stayed erased.

At some point in that window the unit entered recovery mode - the owner found it there on screen
- and **byte 0x0C of the self-description reads 0x02 in it**: the first status of capture 3
(22:30) answers `… 53 52 54 39 33 32 30 20 00 02 05 01 0a …` with 0x02 at byte 0x0C, while every
normal reading of the day - this tool's manifests, captures 4 and 5, the statuses after capture
3's write - answers 0x00 there. The reader has parsed that byte as `device_mode` all along
(docs/01 §9); it had never been anything but 0.

The second write of this tool (22:24, the repair image) went into that state: the frame was
acknowledged, all 262,144 bytes were sent, and **nothing changed** - the state after it is
byte-identical to the state before it (re-checked a minute later). A write in recovery mode is
taken and dropped. The reader now refuses to write unless the mode byte reads 0x00 (§F).

Capture 3 then shows the vendor software's repair action reaching the unit **in recovery mode**
(0x02 at its first status): it wrote `Test_export.bin` with the same frame and rhythm as a normal
restore, and the unit came out of recovery mode (0x00 by the statuses that follow) - but only with
**one device** configured, per the owner's screen. No backup exists of that intermediate state, so
how much of the image landed is not on record; what is on record is that the same file, restored
ten minutes later through the vendor's connect routine (capture 4, normal mode), landed
**byte for byte** - `prestigo_test_backup_after_restore/` region 0 is `f4f4b422…`, identical to
`Test_export.bin`, all 7 devices and the activity back.

## D. The vendor's recipe, three times over

All three captures of the evening carry the same write; captures 4 and 5 also carry what precedes
it. The sequence, from the wires:

### D.1 The connect routine (captures 4 and 5, before the write frame)

| t | EP1 OUT | EP81 IN | EP82 (bulk in) |
|---|---|---|---|
| 16.18 | `00` status | identity (mode byte 0x00) | |
| 16.41 | `03 06` | `03 00 30 24 00 00` = 9,264 | the icon index, 9,264 B (`88760e33…`) |
| 16.89 | `01` info | `01 00 05 02 10 03 01 37 00 2d 00` | |
| 17.06 | `03 02` | `03 00 20 03 00 00` = 800 | the favourites block, 800 B (all `FF` - the unit had none) |
| 17.47 | `00` status | identity | |
| 35.00 | **`02 00 00 04 00 02 00 00`** - the write frame | | |
| 35.09 | `00` trigger (~85 ms after the frame) | | |
| 35.13 | | **`02 00`** - the acknowledgement | |
| 35.14–46.43 | | | EP2 OUT: 4,096 × 64 B, then a **zero-length packet** |

Capture 3's order differs - status, then the write frame (18 s of file dialog between), then the
connect reads *after* the write - and capture 3 is the one restore that did **not** land byte for
byte (§C). Captures 4 and 5 - connect reads first, then the write - both landed byte for byte.
The difference is not proven by two samples, but it is the only structural difference between the
writes that landed and the ones that did not (§E), and it costs five reads to carry.

### D.2 The rhythm of the image (all three captures)

64-byte packets at a median of 2.07–2.08 ms, with a pause of 493–974 ms **after packet 33 and
every 1,023 packets after that** - 33, 1,056, 2,079, 3,102 in all three captures, to the packet:
the remote is busy committing the 64 KiB chunk it just took (flash erase + program) and the pause
is that commit, surfacing through the host's synchronous writes. The stream then ends with a
**zero-length packet**: 262,144 is a multiple of the 64-byte packet size, so without it the remote
is left guessing whether the transfer is over. This tool's first write had no terminating packet
and no deliberate pauses, and it ran at ~3.7 ms per packet; the vendor's ran at 2.08 ms plus the
four commits.

### D.3 What the landed writes produced

* Capture 4 → `prestigo_test_backup_after_restore/`: region 0 = `Test_export.bin` byte for byte.
* Capture 5 → `prestigo_test_backup_second_device_with_config_from_first_device/`: region 0 =
  `fb1c2047…`, **byte for byte the file that was sent** - the very image this tool's first write
  could not land - and region 2 went from all-`FF` (`51e8e305…`) to `4096a67e…`, **byte-identical
  to the Secound remote's own favourites block**: the device regenerated the derived favourites
  region from the four favourite records inside the image. The first write never did that - the
  unit's region 2 stayed stale through the whole episode (§B), one more sign that it was applied
  in a degraded mode. Region 3/6 (the unit's data set and icon index) never moved: a user-data
  write does not touch them, and the identity keeps quoting the unit's own data set size.

## E. The vendor's flow vs this tool's old flow

| | vendor (captures 4, 5 - landed byte for byte) | this tool v1.5.0 (20:55 - applied partially) |
|---|---|---|
| before the frame | status, region 6 read, info, region 2 read, status | region 0 read (the rollback) only |
| mode check | none seen - but its restores ran in normal mode | none |
| the frame | `02 <len LE> <type 2 LE>` + trigger ~85 ms later | the same (docs/15) |
| the acknowledgement | `02 00`, gates the stream | the same |
| the image | 4,096 × 64 B @ 2.08 ms, pauses @ packets 33/1056/2079/3102 | 4,096 × 64 B @ ~3.7 ms, no deliberate pauses |
| the end of the stream | **zero-length packet** | nothing |
| result | region 0 byte-identical; derived region 2 regenerated | hybrid (§B); region 2 stale |

And the two writes that did **not** land, against the same table: capture 3 (no connect reads
before the frame, in recovery mode) landed partially; this tool's second write (same as the first,
in recovery mode) was ignored outright.

## F. What the reader (v1.6.0) changed

`--upload-user-data` now carries the vendor's whole flow, not just its frame:

1. **The arming reads** (`_arm_for_write()`): status, region 6 read to the end, info, region 2
   read to the end, status - the connect routine of captures 4 and 5, in that order, before the
   write frame. A read that does not complete aborts the write (a half-read block strands the
   remote, docs/01 §6 rule 8).
2. **The mode gate**: the first status is parsed; byte 0x0C must read 0x00 or the write is refused
   - the remote in recovery mode takes a write and drops it (§C), so there is nothing to gain by
   sending one.
3. **The chunk pauses**: 0.7 s after packet 33 and every 1,023 packets after that
   (`CHUNK_PAUSE_AFTER`, `CHUNK_PAUSE_EVERY`, `CHUNK_PAUSE_SECONDS`) - the vendor's own rhythm.
4. **The terminating zero-length packet** after the last image packet, as in all three captures.
5. **The verify mismatch now says where**: `_diff_lines()` prints the differing zones with sizes
   and sample bytes - the list this episode's whole analysis started from, handed to the user
   instead.

The rollback read and the typed word stay; the gates are now five deep: size, arming + mode,
rollback, the word, and the verify.

## G. What is still open

* **The mechanism.** Why the remote applies a write partially without the connect reads is not
  known - the reads may load the icon index and favourites the image's records are checked
  against, or prime the flash driver, or simply be the state machine the write handler expects.
  Two landed writes against two partial ones is a pattern, not a proof; the arming is carried
  because the vendor carries it, not because it is understood.
* **The zero-length packet** has never been tested alone: it is in all three vendor captures and
  out of all three of this tool's writes, so its weight against the arming reads is not
  separated.
* **Recovery mode**: what puts the remote into it (the degraded write of §B, at some point after
  it - the mode byte read 0x00 at 21:25 and 0x02 by 22:30), and what ends it (capture 3's write
  did). The mode byte is the only signal seen so far; a remote found in it should be power-cycled
  (battery out 10 s) or taken through the vendor software, and this tool now refuses to write into
  it.
* **Capture 3's intermediate state** (one device on screen) was never backed up, so what of
  `Test_export.bin` landed in recovery mode is not on record.
* The cross-device restore itself is now proven to work **through the vendor software** (capture
  5 → the 23:18 backup, byte for byte, derived region 2 regenerated). And the reader's v1.6.0
  flow lands it too: on 2026-12-14 the test unit took two writes from this tool - the
  Test_export image (`f4f4b422…`) over the Secound config, and back again - and the rollback
  read taken before the second write is byte-identical to the image the first one sent, so the
  first landed byte for byte; the owner confirms the unit works after both. The arming reads,
  the mode gate, the chunk pauses and the terminating zero-length packet are what the vendor's
  flow carries that the frame alone does not - on the wire, that is the whole difference
  between this tool's writes landing and not landing.