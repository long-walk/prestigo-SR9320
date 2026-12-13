# Read and Update procedure of the Philips Prestigo SRT9320/10

Written 2026-12-07/08, updated 2026-12-09. Part A is **measured on the device** and is what
the reader (`philips_prestigo_srt9320.py`), `reverse-engineering/tools/full_backup.py` and `reverse-engineering/tools/probe_record.py` implement. Part B is what
the vendor binaries, its help file and the manual reveal about the **write** direction, plus an
honest statement of what is still unknown and why restoring to another remote is not yet safe.

---

## A. The read procedure (established by measurement)

### A.1 Transport

| item | value | source |
|---|---|---|
| USB id | `0471:2067`, `bcdDevice = 0100` (revision 1.00), no string descriptors | sysfs / kernel log |
| speed / power | full speed 12 Mbit/s, self-powered (`bmAttributes 0xE0`) | sysfs |
| interface | 0, class `FF/A0/B0` (vendor specific) | active configuration |
| endpoints | `0x01` interrupt OUT 16 B, `0x81` interrupt IN 16 B, `0x02` bulk OUT 64 B, `0x82` bulk IN 64 B | measured |
| driver | plain **WinUSB** on the generic device interface (`SRT9320.inf`, driver 1.0.4.0) | the installer |
| vendor API | `WinUsb_Initialize`, `QueryPipe`, `QueryInterfaceSettings`, `GetCurrentAlternateSetting`, `QueryDeviceInformation`, `ReadPipe`, `WritePipe`, `AbortPipe`, `ResetPipe` | `objdump -x WinUsbWrapper.dll` |

Note what is **not** imported: `WinUsb_SetPipePolicy`. PrestigoSync therefore runs on default
pipe settings — like our libusb code. Which is also the evidence that the rate is not a driver
question at all: with default settings on both operating systems the same remote delivers
61,800 B/s, so any pacing observed in our own tools came from how the tool polled, not from the
remote (§A.6).

### A.2 Command model

```
host                                device
---- send 64-byte frame to EP1 OUT  ---->        byte 0 = operation, byte 1 = its argument
---- send one short packet          ---->        executes it (the vendor writes a single 00 byte)
                                 <---- EP1 IN    [u32 LE length][the answer]
                                 <---- EP2 IN    a region's bytes: [u32 LE length][payload]
```

* A **short packet** is what executes - any write shorter than the endpoint's 16-byte maximum. A
  zero-length packet works, one `00` byte works (that is what the vendor software sends), and sixteen
  `00` bytes do nothing of the kind because that is a full-size packet: the remote reads it as a
  frame (01-protocol.md §2, docs/08 §3).
* An **execute answers the command that was selected before it**, so after connecting, the first
  trigger may return something left over from the previous session. Under the framed protocol the
  report's first byte names the operation it belongs to, which is how the reader tells a stale
  answer from the one it asked for; the patient fallback (01-protocol.md §7) still drains the
  endpoint between the frame and the trigger.
* Byte 0 is an **operation**, byte 1 an argument that belongs to it. For operation 3 the argument is
  a region; for operations 0 and 1 it is zero. This was only true after 2026-12-10 - the frame used
  to be described as a 16-byte "record index plus decoration", and it is worth knowing that the
  16-byte frames still work, because every read in this project's history used them.
* **Both answers state their own length.** The report on `EP1` announces its own 64 bytes; a region
  read is answered by a report announcing the region's size (`03 00 00 00 04 00` = 0x40000) and then
  the bulk stream repeats that number as its first four bytes and sends exactly that many, so the
  window is 262,148 bytes on the wire (measured to the byte with `reverse-engineering/tools/past_the_window.py`, and
  confirmed packet-for-packet in the vendor capture, docs/08 §4). A reader that stops at the report's
  length throws the window away; a reader that relies on silence alone cannot tell a slow start from
  the end (§A.5 rule 5). The framed exchange - read the header, read that many - is what the reader
  now does by default, with `PRESTIGO_FRAMED=0` to fall back.

### A.3 The operations that answer

| frame | returns | content |
|---|---|---|
| `00 00` | 64 / 142 bytes on `EP1` | self-description: `"SRT9320 "`, three packed version fields, counters, the battery byte (01-protocol.md §9) |
| `01 00` | 64-byte report | the version block (`05 02 10 03 01 37 00 2d 00` + `0x66` fill) |
| `02 …` | 64-byte report | **the write command** - not sent by this project (§D) |
| `03 00` | **262,144** bytes on `EP2` | the export: device table, activities, working data (A.4) |
| `03 01` | 2,293,760 bytes on `EP2` | 2.19 MiB; the vendor's code builds the read and never says what it holds (docs/09 §4) |
| `03 02` | 800 bytes on `EP2` | the favourites block - all `FF` on this remote |
| `03 03` | 1,960,884 bytes on `EP2` | the data set the vendor software writes *down* - header, favourites, icon index, icon bitmaps; also the number at byte `0x2A` of the self-description. The vendor's code has no command for it |
| `03 04` | status `0x63`, nothing else | refused: this region needs the six-byte command form (two byte arguments plus a 16-bit big-endian value) |
| `03 05` | 3,145,728 bytes on `EP2` | 3 MiB; vendor command exists, its meaning does not |
| `03 06` | 9,264 bytes on `EP2` | the channel icon index, 12 bytes per entry (772 entries today; 777 in the capture) |
| `04 00`…`07 00` | a device reset | **no such operation** - see A.5 rule 2 |

Measured on this remote on 2026-12-11 with `--regions`, which asks for a region and then reads the
whole block it announced (A.5 rule 8). `--region N --out FILE` takes one region apart byte by byte
and follows the frames of a large one; `--region 4 --region-arg A,B,V` sends the six-byte form that
region needs (`03 04 A B Vh Vl`, big-endian), and `--report` shows the raw answer to every question,
regions included.

### A.4 What the window contains

Device records are 107 bytes, back to back, `30 00 01 00 02 00 <slot>` + six reference bytes +
name, and at fixed distances from the end: a key-count, a table offset in **72-byte entries**
(0/72/144/216/288) and a 16-bit library pointer. In front of the numbered slots sits an
un-numbered *device type* record (`UST Projektor`) with the same trailing fields.

Activities (`01 01 xx` + name) hold the two devices they work with, then a **step-count byte
followed by that many 6-byte steps**:

```
u16 device id, u16 key, u16 value      a key press on that device
u16 0x0000,  u16 0x0000, u16 ticks     a delay, ticks/1024 seconds  (256 = 0.25 s)
```

which matches the remote's own screen exactly, including the manual's §4.3 start/stop macros.
Key numbers are **per device** (key 38 = "OK" on UPC Box, "Power Off" on Receiver), which is
why the button names live in Philips' device library and not in this data.

Read continuously, the export is **one fixed block**: every arm returns the same 262,148 bytes
from the beginning, and the stream then stops (01-protocol.md §5). The "cycle of 209 280 bytes"
that an earlier version of this file claimed was an artefact of comparing repetitive filler bytes
against themselves - see 01-protocol.md §11.

### A.5 The eight rules that protect the device

Each of these cost at least one self-reset during this project:

1. **Never write EP1 OUT while a stream is running.** It re-enumerates within ~2 s. The vendor's
   software never has to, because it never leaves a stream running; and its recovery is a pipe reset,
   not a device reset - `WinUsbWrapper.dll` has no control-transfer import at all (01-protocol.md §6).
   Knowing how narrow that ladder is matters, because it turned out to be narrower than the problem:
   a stream left half-read is not mended by a pipe reset, nor by a device reset (rule 8).
2. **There is no operation above `0x03`.** `04 00`…`07 00` are each answered with a reset, tested
   from a clean state with `01 00` and `03 00` answering correctly in the same run
   (01-protocol.md §4). This is a statement about byte 0 only: byte 1 selects regions, and all
   seven of regions 0…6 answer, measured 2026-12-11, including region 3, for which the vendor's
   code has no command at all.
3. **Serve `EP1 IN` until the answer has started** - the length header and the report are the
   beginning of every reply. Once the bulk stream runs, `EP2` alone finishes it; interleaving
   a report wait between data packets costs a factor of 17 (§6.1).
4. **The first command after a long idle resets the device.** It comes back in ~1 s; wait and
   retry (both tools do this automatically). Do not reach for a reset to tidy up a read: measured
   on 2026-12-11, neither `CLEAR_FEATURE(ENDPOINT_HALT)` nor `dev.reset()` repairs a transfer that
   was stopped half way - rule 8 and 01-protocol.md §6.3.
5. **One frame at a time**, and nothing at all while an answer is owed: wait for the reply the
   frame was asked for (the first packet can need seconds), flush the report channel, then write.
   Silence *before* the first packet is not a finished transfer - treating it as one caused a
   whole series of resets on 2026-12-09 (§6 rule 6).
6. **Order does not matter**: `03 00` arms directly after `00 00`; walking the lower operations
   first is unnecessary (it was believed to be required until 2026-12-09).
7. **Never send operation `0x02`, and never write `EP2 OUT`.** That is the whole of the write path,
   and §D says what is now known about it and why the reader refuses to use it.
8. **Read an announced block to its end.** The report of a region read states a length; everything
   after that is the device's side of a promise, and abandoning it mid-packet leaves the remote
   answering every command and sending no data at all - for any region - until its power is taken
   out. Nothing host-side repairs it (rule 1's ladder, a device reset, `SET_CONFIGURATION`: all
   measured, none of them enough). This is why `--info` now reads the full 262,144-byte window
   instead of the 2,600 bytes the records need, why `--regions` drains what it asks about, and why
   the option that does not is called `--announce-only` and says what it costs (01-protocol.md §6
   rule 8, §6.3).

### A.6 Rate, and what that means for "all 8 MB"

The remote streams at the full-speed bulk ceiling. What varied in the earlier measurements was the
host's polling pattern, not the device (01-protocol.md §6.1 has the three patterns side by side):

| how the host reads | rate | 256 KiB block |
|---|---|---|
| data endpoint drained, report endpoint once per round | **61,800 B/s** | **4.2 s** |
| one packet per channel alternately, 20 ms report timeout | 2,800 B/s | 93 s |
| the same, with the library's 1 s default | 63 B/s | ~70 min |

The 256 KiB window is one fixed block and then silence (`reverse-engineering/tools/past_the_window.py`):

* an argument placed in the frame (index `0x03`, value in bytes 4…7 = 1, 2) produced
  **byte-identical windows** - no sub-selection inside region 0;
* re-arming gives the **same** window: four passes across three days are identical, i.e. there is
  no hidden cursor advancing through flash.

That is not the whole address space any more, and the earlier sentence ("8 MiB is not reachable
over USB") was written before the regions were asked for. On 2026-12-11 the remote announced
2,293,760 bytes for `03 01`, 1,960,884 for `03 03` and 3,145,728 for `03 05` - about 7 MiB of
announced payload across the seven regions, which is in the same order as the "8 MB" the professional
tools were believed to want. What has actually been **read** is region 0, and regions 2, 3 and 6 in
full or in part; regions 1 and 5 have announced themselves and never been taken, because a read of
2.19 MiB at 60 kB/s is 38 s and a half-finished one of them costs the rest of the day (A.5 rule 8).

So the honest statement is: the address space is at least several megabytes and region-selected by
byte 1, its largest regions have not been decoded, and the firmware read the vendor interface names
(`UploadFirmware`, `GetFirmwareRegion(nRegion)`, `GetFirmwareMemStatus`, docs/04 §2) is most likely
one of them rather than an eighth operation. Part B is about how to find out without losing a
remote's contents to an abandoned transfer.

### A.7 The backup tool

> **Historical.** `full_backup.py` was written for the 8 MiB image idea, which assumed one address
> space probed with offsets. Parts A.3 and A.6 have since shown that the reachable blocks are chosen
> by *region number*, one announced block per command, and no offset inside a region does anything.
> The tool still runs and its map format is still useful as an object lesson in aligning passes,
> but for a backup use `philips_prestigo_srt9320.py --backup FILE`, which takes the
> announced block to its end and refuses to write an empty one.

`reverse-engineering/tools/full_backup.py` writes a sparse 8 MiB image plus `*.map.json`: per 4 KiB chunk the hash,
read count, whether repeats agree, and when it was first/last seen.

```bash
.venv/bin/python reverse-engineering/tools/full_backup.py --out reverse-engineering/backup/2026-12-07/prestigo-8mib.bin --passes 2
.venv/bin/python reverse-engineering/tools/full_backup.py --out reverse-engineering/backup/2026-12-07/prestigo-8mib.bin --report
```

* **Resume** works by keeping the image and map: already-consistent chunks are never
  overwritten, conflicts are recorded rather than hidden, and each new pass is aligned to the
  first by landmark (the stream does not always start at the same byte).
* Every pass is also kept raw, one file per run and pass (`….p<run>-<n>.bin`), and the map
  records which of those files is the **reference pass**. That detail matters: an earlier
  version appended each run to the same file, and a repeated window then matched the tail of
  its own file — the aligner reported 262 144 "new" bytes at offset 262 144 for data that was
  already in the image. If a pass is aligned against anything other than the reference, the
  offsets mean nothing.
* The report states coverage as a percentage of 8 MiB and lists which 64 KiB blocks have data.
  **Read that line before ever calling the file a backup**: everything not listed is 0xFF
  because it was never delivered, not because the flash is erased.

---

## B. The update (write) procedure — what is known, and what is not

### B.1 Who calls what

```
PSGUI.exe / PSControl.exe        user interface, broker
   └─ PSInternalLogic.dll        update + backup orchestration
        └─ PSDeviceController.dll  device operations (Get*/Upload*/Download*)
             └─ WinUsbWrapper.dll  the only module that touches USB
```

`IPSDeviceController` (recovered from the compiled type library, `docs/04` §2) has the write side:
`DownloadUserData`, `DownloadIconDb`, `DownloadIrDb`, `DownloadRawChannelIcons`, plus
`Cancel`/`CancelTransfer`, `Shutdown`, `InvalidateCache`, `OverlappedInProgress`,
`SetDevicePath`. The application layer adds `RestoreUserSettings`, `SendFirmware`,
`InstallUpdates`, `RecoverDevice`, `BackupUserSettings`.

Direction convention, settled by observation: **Upload = device → PC, Download = PC → device.**

### B.2 The update package

`PSInternalLogic.dll` carries the schema as a contiguous UTF-16 block:

```
names.txt  icons_db.xml  device_library.bin  user_data.bin  firmware.bin
version  url  size  info  full_info_url  depends_name  depends_ver
categories: ChannelIcons   DeviceLibrary   Firmware
```

So a "firmware update" is `firmware.bin` described by an XML/VIF manifest with version, size
and dependency checks, downloaded from the Philips server. **That server is gone and
`firmware.bin` is nowhere in the installer** — only the channel-icon library ships inside it.
Consequence: the firmware on the chip is the only copy that exists.

### B.3 The transfer, as far as documentation reaches

From `PSHelp.chm` (`recovering_prestigo.htm`, `synchronizing_channel_icons.htm`,
`downloading_and_installing_updat.htm`) and the event names:

1. The PC assembles a **single packed binary** for the object it sends (stated explicitly for
   the icon library).
2. It calls the matching `Download…` / `SendFirmware`, showing progress through
   `TransferProgress` and finishing with `DownloadComplete`; errors surface as
   `CommunicationError` / `OnTransferError`.
3. **If the transfer is interrupted, the remote goes into recovery mode** and PrestigoSync
   detects it at the next synchronisation and offers **Repair**, backed by `RecoverDevice()`.
   The manual warns about the same for firmware upgrades.
4. Recovery of a *channel-library* corruption is possible offline (the library is on the CD);
   recovery of a *firmware* corruption would need `firmware.bin` — which nobody has.

That is a genuine, manufacturer-designed write path with a safety net. **What it does on the wire is
now known for one of its four data sets** - the whole of §D, from a capture of the vendor software
taken in December 2026.

### B.4 Both routes were taken, and what each gave

The two routes sketched here in December 2026-12-09 were both carried out, a day later, and the
honest summary is that neither one alone would have worked.

**The capture** (`reverse-engineering/resources/pcap/philips-usb-capture.pcap`, read by `reverse-engineering/tools/pcap_usb.py`) gave the
shape of the frame: 64 bytes, not 16; the trigger is any short packet; byte 1 is an argument, and
the same operation with different values of it announces different sizes. It also gave the byte-exact
image of one download, its header and its three regions (docs/08 §5). What it could not give is the
*meaning* of any of it, and it contains exactly one write, so nothing about the other three data-set
types is in it.

**The binaries** gave the meaning. The premise of this section - that these DLLs are stripped - was
wrong in an instructive way: they are built with debug information, and every function begins by
constructing a trace point naming **itself**. `reverse-engineering/tools/ps_dis.py --grep`, `reverse-engineering/tools/ps_slots.py` and
`reverse-engineering/tools/ps_menu.py` turn that into a symbol table, and the compiled type library in
`PSSharedTypes.dll` (`reverse-engineering/tools/ps_tlb.py`) supplies the interface and its slot order. From them: which
regions the vendor knows (six), which of them have names (three), the four download types and where
they are built, that the read path refuses any operation but 3, and that the report's first byte is
checked against the command's own operation (docs/09 §4).

What is *still* not known, stated plainly: what regions 1, 4 and 5 hold; the framing of download
types 1, 2 and 3, which have never been on a wire we have; and what `RecoverDevice` sends when a
remote really is in recovery mode. The first is one `--regions` away; the other two would need a
write experiment this project will not run.

### B.5 Restoring to another remote of the same type — current verdict

**Do not write to any device yet.** Specifically:

* Nothing here has ever been sent to a remote; every byte in this project was read.
* The M30800SAGP is **ROM-less**: code, IR library and configuration share the single
  M29W640GT. A half-written or wrong image is a dead remote, and there is **no firmware
  available to put back**.
* The flash's `VPP/WP` pin may float (the datasheet allows it), so there may be **no hardware
  write protection** to stop a mistaken command.
* A donor of the same model can still differ (board revision, device-library version, its own
  configuration) and writing *your* `user_data` over *its* data is a real, if small, loss.

Minimum evidence required before any write experiment, in this order:

1. read the target device completely and repeatably, store its image and hash (a rollback
   point that is not the factory);
2. read **your** device repeatedly until two independent passes agree chunk-for-chunk
   (`full_backup.py --report` showing 0 conflicting chunks over ≥ 2 passes);
3. obtain the vendor frames for the data set you mean to write, **by capture** - the existing
   capture documents type 4 only, and a frame reconstructed from a disassembly is a hypothesis
   about a device that will not survive being wrong (B.4);
4. implement `user_data` restore only, verify by re-read, and treat `DownloadFirmware` as
   out of scope until a chip-level (TSOP48) backup of the donor exists;
5. keep the remote on its external 5 V supply for every transfer, and never interrupt one
   (that is precisely how devices end up in recovery mode).

**Update 2026-12-13 — step 3 is satisfied.** The vendor's own restore has now been captured:
operation `02`, length 262,144, **type 2**, image = the region-0 file itself (no header), ACK
`02 00`, 64-byte packets at ~2 ms spacing, 24 KiB/s (docs/15). That is the vendor frame for the
user data set, by capture, not a hypothesis from disassembly. Steps 1–2 and the risk verdicts
above stand; step 4 (implementing the restore, verify by re-read) is the next phase, gated on
the open questions in docs/15 §E.

The good news, stated plainly: `user_data` (your devices and activities) is a small,
officially-supported object with a documented repair path. The firmware is not. Keep those two
apart, and the risk of restoring your *configuration* to another remote is manageable — while
restoring *firmware* is not, until someone has an image to fall back on.

---

## C. Tools involved

| tool | purpose |
|---|---|
| `philips_prestigo_srt9320.py` | the customer-facing reader: `--check --device --info --show --backup --changes --make-keymap --report --regions --region N --out FILE` |
| `tools/test_reader_timing.py` | the reader against a simulated remote: framed and legacy paths, slow remotes, and the two properties that must never regress (no frame while an answer is owed, no operation `0x02`) |
| `reverse-engineering/tools/pcap_usb.py` | reads the vendor capture: per-endpoint totals, the frames and answers, packet spacing, command→answer latency (`--timing`), raw bytes out (`--out`) |
| `reverse-engineering/tools/ps_dis.py`, `ps_slots.py`, `ps_tlb.py`, `ps_menu.py`, `ps_field.py`, `ps_frame.py` | the vendor binaries: disassemble with names, name vtable slots from trace strings, read the type library, walk menus and message maps, find every access to one member, and follow a stack frame to the record byte a getter returns |
| `reverse-engineering/tools/full_backup.py` | 8 MiB image + sector map, resumable, verifies repeats, states coverage |
| `reverse-engineering/tools/probe_regions.py`, `reverse-engineering/tools/probe_record.py` | does the frame take an argument? (`--args/--positions`) and which operations exist (`--walk N`), from a clean state |
| `reverse-engineering/tools/pe_xref.py`, `reverse-engineering/tools/ps_scan.py` | the older string/xref and verb/typelib scans, still useful for a quick look |
| `reverse-engineering/tools/device_info.py`, `reverse-engineering/tools/dump_windows.py`, `reverse-engineering/tools/stitch.py` | the earlier professional reader, dumper and assembler |

---

## D. The write path: what it is, and why nothing here sends it

The reader of a backup should be able to say exactly what it is refusing. Since December 2026 that
is possible, from a capture of the vendor software and a reading of its code
([08-vendor-capture.md](08-vendor-capture.md), [09-vendor-binaries.md](09-vendor-binaries.md)).

**The command.** `02` followed by a 32-bit length and a 32-bit data-set type, in a normal 64-byte
frame, executed by the same one-byte trigger as every read. The remote answers `02 00` and then
accepts the bytes on `EP2 OUT`:

```
02 b4 eb 1d 00 04 00 00 …     operation 2, 1,960,884 bytes, type 4
<EP2 OUT: 30,638 packets of 64 bytes and one of 52>
```

**The image** is a whole data set, never a patch: a 64-byte header (the version block the device had
just reported, then the three region lengths at +46, +50, +54), then the regions back to back -
800 bytes of favourites, the icon index, and the icon bitmaps; 64 + 800 + 9,264 + 1,950,756 = the
announced 1,960,884 exactly. The sync that produced it had deleted five icon index entries, which
removed 14,868 bytes from the data set and from the number the device reports at byte `0x2A` of its
self-description (01-protocol.md §9).

**Four data-set types exist.** The vendor's code builds all four writes (`0x10009940`, `0x10009960`,
`0x100099a0`, `0x10009980` for types 1, 2, 3, 4); type 4 is the channel-icon data set that was
captured, and `CPSInternalLogic::DownloadRawChannelIcons` and `DownloadIrDb` both use it. The other
three - among them, from the names, whatever `RestoreUserSettings` and a firmware update send - have
never been observed on a wire. **Update 2026-12-13: type 2 now has** - the vendor's own hidden
*Restore user settings* was captured sending `02 00 00 04 00 02 00 00` followed by the region-0
file itself (262,144 bytes, no header), after a `02 00` acknowledgement
(15-write-path-captured-2026-12-13.md). Types 1 and 3 remain unseen.

**Why this project does not send any of them.**

* The operation is unconditional: nothing in the frame says "merge", and the help file's own words
  are that an interrupted transfer puts the remote into recovery mode.
* The remote is ROM-less (Mitsubishi M30800SAGP) and its code, IR library and configuration share
  one 8 MB NOR flash. A half-written image is a dead remote.
* **No firmware image exists any more.** The update server is gone (`VersionInfoUrl =
  http://fakeVersionInfoUrl` in the installer's registry script) and `firmware.bin` was never in the
  installer, so there is nothing to fall back to. The chip in the remote may be the only copy.
* The write is slow on purpose: 1.96 MB at 30 kB/s is 94 seconds of opportunity for a cable to be
  pulled, a VM to hiccup, a laptop to sleep.
* And a restore to *another* remote of the same model would overwrite its own configuration with
  yours, irreversibly.

So operation `0x02` was banned in code, not in spirit: `arm_records()` raises if it is ever listed,
`tools/test_reader_timing.py` fails the suite if a frame with byte 0 equal to 2 ever reaches the
simulated wire, and `EP2 OUT` is never opened by any command in the reader. If someone later decides
that a write is worth the risk, §B.5 lists the evidence that should exist first - and the bytes in
`reverse-engineering/resources/pcap/` plus docs/08 are the starting point, not this document's summaries.

**Update 2026-12-13 — the evidence arrived, and one door opened.** The capture §B.5 step 3 asked
for was made the same day: the vendor's own hidden *Restore user settings* (fired on the test
device with docs/14's `postmsg.exe`) was recorded sending `02 00 00 04 00 02 00 00` - operation 2,
262,144 bytes, **type 2 = user data** - then, after a `02 00` acknowledgement, the region-0 file
itself on `EP2 OUT`: no header, no trailer, 64-byte packets at the vendor's own ~2.07 ms spacing
(docs/15). The reader (v1.4.0) now has exactly one writer: `--upload-user-data FILE`, reachable
only through three locks - the file must be exactly 262,144 bytes, a fresh complete read of the
remote's own region 0 must succeed first and be saved as the rollback, and the word `UPLOAD` must
be typed - and once the first image byte leaves, the write cannot be stopped. The simulator suite
holds every gate (a wrong size, a missing word or a missing `02 00` each stop it before a single
image byte moves), and `report()`/`arm_records()` still refuse operation 2 on principle: the upload
goes through neither. Firmware (`DownloadFirmware`, presumably a type still unseen) stays out of
scope: no firmware image exists anywhere, and no chip-level backup of the donor does either.
