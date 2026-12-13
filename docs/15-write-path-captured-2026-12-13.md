# 15 — The write path, captured: type 2 is user data

Written 2026-12-13. Phase 1 of the user-data write investigation (the tool is docs/14) was run on
the XP VM: the hidden menu commands 40007 (Backup) and 40008 (Restore), with the **test device**
and its own export file. This document records what the wire showed — the first capture of a
user-data write, and the closed round trip. It upgrades docs/06 §B.5 step 3 from "required
evidence" to "in hand", and it answers the open question docs/09 §3 left (whether the hidden
handlers reach the device at all): **they do.**

---

## A. What was run

| item | value |
|---|---|
| host | the Windows XP VM ("Windows XP (with Programs, update broken)"), PrestigoSync 1.0 |
| device | the **test unit** (old data set, 7 devices / 1 activity) — never the main Secound remote |
| trigger | `postmsg.exe 40007` → save `Test_export.bin`; then `postmsg.exe 40008` → pick the same file |
| captures | `reverse-engineering/resources/pcap/philips-usb-capture_2.pcap` (2,218,772 B, 16,831 records, 115.27 s) and `philips-network-capture_2.pcap` (15,907 B) |
| result | both commands ran end-to-end; the device stayed alive afterwards; the capture ends with the last write packet |

## B. The export file is region 0 itself

* `Test_export.bin` = **262,144 bytes** — exactly region 0's size, no header, no trailer.
* It differs from the stored MiniDisk_2 `user_data_0.bin` (2026-12-12) by only **155 bytes**; at
  every differing offset the export holds data where the older backup holds `FF` — the device's
  state drifted between the two snapshots. The icon index and the favourites are byte-identical
  in both snapshots, so the drift is confined to region 0.
* On the wire the backup read delivered `[4-byte length header][262,144 payload]`, and the app
  saved the payload. **The backup file is the region-0 payload** — the same shape as this
  project's `--region 0 --out FILE`.

## C. The sequence on the wire

All seven commands, their EP81 answers, and the bulk traffic. Timestamps in seconds from capture
start; every 64-byte frame is followed ~30–90 ms later by a one-byte `00` trigger — the rule of
docs/08 §2, unchanged.

| t | EP1 OUT | EP81 IN | bulk |
|---|---|---|---|
| 26.872 | `00` status | `40 00 00 00` → `00 00 00 01 "SRT9320 " 00 05 01 0a 00 01 06 0e` | |
| 27.126 | `03 06` record 6 | `40 00 00 00` → `03 00 30 24 00 00` = **9,264** | EP82 27.268: `[hdr 9,264][icon index]` |
| 27.600 | `01` info | `40 00 00 00` → `01 00 05 02 10 03 01 37 00 2d 00` | |
| 27.794 | `03 02` record 2 | `40 00 00 00` → `03 00 20 03 00 00` = **800** | EP82: `[hdr 800][favourites]` |
| 28.140 | `00` status | `40 00 00 00` → the status answer again | |
| | | *49.5 s silence — the save dialog* | |
| 77.269 | `03 00` record 0 | `40 00 00 00` → `03 00 00 00 04 00` = **262,144** | EP82 77.41–86.28: `[hdr 262,144][region 0]` = 262,148 B |
| | | *18.2 s — the open dialog* | |
| 104.452 | **`02 00 00 04 00 02 00 00`** | `40 00 00 00` → **`02 00`** = the write ACK | EP2 104.61–115.27: 4,096 × 64 B |

The write frame decodes as: operation `02`, length `00 00 04 00` = 262,144 (LE), and
**type `02 00 00 00` = 2** — the user-data type, seen for the first time. docs/09 §4 had found
four types in the binaries; only type 4 (channel icons, docs/08 §5) had ever been captured.

The EP2 stream is **byte-identical to `Test_export.bin`** — 262,144 bytes, no header, no trailer.
Contrast type 4, whose image began with a 64-byte header and carried favourites + icon index +
bitmaps (docs/08 §5).

EP82 carried 272,220 bytes in two bursts, and every byte is accounted for:

| offset | size | contents | comparison |
|---|---|---|---|
| 0 | 4 | `30 24 00 00` = 9,264 | length header |
| 4 | 9,264 | icon index (record 6) | **byte-identical** to the 2026-12-12 backup |
| 9,268 | 4 | `20 03 00 00` = 800 | length header |
| 9,272 | 800 | favourites (record 2) | **byte-identical** to the 2026-12-12 backup |
| 10,072 | 4 | `00 00 04 00` = 262,144 | length header |
| 10,076 | 262,144 | region 0 (record 0) | **byte-identical** to `Test_export.bin` |

Pacing of the write: 64-byte bulk packets, mean interval 2.08 ms, three pauses of ~0.52 s,
10.66 s total = **24.0 KiB/s average** (≈30.8 KiB/s without the pauses). The first data packet
followed the `02 00` ACK by ~10 ms.

## D. What this proves

1. **Type 2 = user data.** The vendor's own `RestoreUserSettings` sends operation 2 with type 2 —
   a captured frame, not a reconstruction from disassembly.
2. **The user-data image is the raw region-0 file**: exact length announced in the frame, no
   framing, no checksum field anywhere in it.
3. **Backup and restore are mirror images**: `03 00` → `[4-byte header][region 0]`;
   `02 len 02` → region 0. The app strips the header when saving and sends the file unchanged.
4. **The hidden menu path reaches the device.** docs/09 §3 left this open (the call chain "dies
   in an unresolvable helper"); docs/14 §A asked. Both handlers ran end-to-end.
5. **An identical-content restore completed without incident**: the device stayed alive, no reset,
   no re-enumeration, no error traffic after the last packet.
6. **docs/06 §B.5 step 3 is satisfied** — the vendor frame for the data set we mean to write is
   now in hand, by capture.

## E. What this does not prove (open for Phase 2)

* **Validation**: the frame carries the length only. Whether the device validates contents (or
  only length) is unknown — an identical file passing proves almost nothing about that.
* **Mismatch behaviour**: a short/long stream, or a second write while one runs, is untested
  (deliberately).
* **Types 1 and 3** are still unseen. Candidates by elimination: firmware (menu 40009) and the
  devices library (40010) — docs/14 §A.
* **Pacing requirements**: whether ~2 ms/packet is required or is host-side flow control is
  unknown. Phase 2 should mimic the vendor's pacing and never interrupt (docs/06 §B.5 rule 5).
* **Preconditions**: the vendor's flow did status + two reads before writing; whether the device
  needs that arming, or would take a cold write, is unknown.
* The `03 06`/`03 02` reads precede the backup command by 50 s and look like the app's
  **connect routine** (they also appeared in the first capture, docs/08 §2) — not part of
  `BackupUserSettings` itself.

## F. The network capture

`philips-network-capture_2.pcap` (136 packets): PrestigoSync resolved `mpa.one.trafficmanager.net`
(CNAME → 72.152.173.4), connected to :443, sent 77 bytes, and was **RST** by the server — the dead
update endpoint again (the first capture saw NXDOMAIN for `update.homecontrol.philips.com`,
docs/08 §8; the registry names `VersionInfoUrl = http://fakeVersionInfoUrl`, docs/03). The rest is
Windows noise (NetBIOS, SLP, broadcasts). **No user-data traffic on the network** — everything
went over USB.

## G. Safety record

* Only the test device was written to, and only with identical content. The main remote (Secound)
  is untouched; its capture remains the rollback point.
* No operation `0x02` was sent by this project's tools. The reader's ban (docs/06 §D) stood;
  **update 2026-12-13, later the same day: Phase 2 is implemented** - the reader (v1.4.0) has
  `--upload-user-data`, the captured frame behind three locks (exact size, fresh rollback read,
  typed word) with verify-by-re-read, and the simulator suite holds every gate (tests 15-18).
  The first live write to real hardware is still the user's decision, on the test device first.
