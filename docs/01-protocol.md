# Prestigo SRT9320/10 — USB protocol

Status: **model verified end to end for reading, and the write framing is now known too** — it was
captured from the vendor software in December 2026 and is described in
[08-vendor-capture.md](08-vendor-capture.md) and [09-vendor-binaries.md](09-vendor-binaries.md).
Knowing it is not an invitation to use it: this project reads and never writes (§6 rule 7).
Everything here comes from measuring the device or from the vendor binaries — nothing is
assumed. Each claim names its evidence. A corrections history is at §11, because several early
conclusions were wrong and the same trap is easy to fall into again.

---

## 1. Device

| | |
|---|---|
| USB id | `0471:2067` (Philips), `bcdDevice 0100`, no string descriptors at all |
| speed | **full speed** 12 Mbit/s (`bcdUSB 0x0100`), EP0 max packet 16 |
| class | device `FF/00/00`, interface `FF/A0/B0` — vendor-specific; one interface, **not** CDC-ACM |
| endpoints | `EP1 OUT` interrupt 16 B · `EP1 IN` interrupt 16 B (both `bInterval 10`) · `EP2 IN/OUT` bulk 64 B |
| power | self-powered, no remote wakeup (`bmAttributes 0xC0`), `bMaxPower 2 mA` — screen on its own battery, USB for data only |
| host driver | the vendor app uses plain **WinUSB** (`WinUsb_ReadPipe/WritePipe/AbortPipe/ResetPipe`), no pipe policies → the transport is equivalent to ours |

The descriptors are in the reference capture as EP0 payloads, and are reproduced byte for byte in
[08-vendor-capture.md](08-vendor-capture.md) §7; the two numbers that matter downstream are that the
command endpoints are **interrupt with a 16-byte maximum packet** (which is what makes any short
write a trigger, §2) and that the bulk pipes are 64 bytes wide, which is why a frame is 64 bytes.

## 2. Command model

```
EP1 OUT : a 64-byte frame     [operation, region, ...operation's own arguments..., zero padding]
EP1 OUT : one short packet          <- this is what EXECUTES the frame
EP1 IN  : the answer, framed by a length header (§3)
```

The frame is 64 bytes wide - the same width as the bulk pipe - and the vendor software always writes
all 64 (docs/08 §2). This program sent 16-byte frames for weeks and they worked: the remote reads the
first two bytes and ignores the rest. The difference matters only for what those extra 48 bytes are
*not*: nothing carries state between frames, so a 64-byte frame that was partly filled by an earlier
command is not a hazard, and is also not a way to pass arguments (§8).

Executing is done by **any packet shorter than the endpoint's 16-byte maximum**. The vendor writes a
single `00` byte; a zero-length packet works exactly as well, because the remote watches for the end
of the transfer, not for a value. Writing sixteen zero bytes does nothing of the kind: that is a
full-size packet, so it is read as the empty frame (operation 0, region 0) and not as "execute".

```
01 00 00 00 00 00 00 00 … 64 bytes   operation 1, region 0   -> the version block
00 00 00 00 00 00 00 00 … 64 bytes   operation 0, region 0   -> the self-description
03 00 00 00 00 00 00 00 … 64 bytes   operation 3, region 0   -> read a region (§4)
00                                              + execute
```

Byte 0 is an **operation**, not a record index, and byte 1 is an argument whose meaning belongs to
that operation: for operation 3 it selects a region of the remote's memory, for operations 0 and 1
it is always zero. Operation `0x02` - "a download of N bytes is coming" - is the write path and is
never sent by this program (§6 rule 7).

## 3. Reply framing — and why EP1 must be served to *start* a stream

Two channels carry one answer, and **every answer states its own length**, on whichever channel
carries it:

```
EP1 IN  : [u32 LE length][payload]          e.g. 40 00 00 00 = 64, then one 64-byte packet
                                            e.g. 8e 00 00 00 = 142 (the idle self-description)
EP1 IN  : 03 00 00 00 04 00 66 66 …         a read report: opcode 3, status 0, length 0x40000
EP2 IN  : 00 00 04 00 | payload …           the bulk answer begins with *its* length too: 0x40000,
                                            then 262,144 bytes in 64-byte packets
```

So the four bytes `00 00 04 00` appear twice with the same meaning - the length of the data window -
once in the report and once as the first four bytes of the bulk stream. An early version of this file
had the second one as "an address", which is a comfortable way to lose a whole window if a reader
trusts the wrong length (the `EP1` header's value there is 64, the length of the report).

A read is answered **twice**: first with the report, then with the bytes. The report's length field
is the size of the region, and the same number appears again at the head of the bulk stream - but
for a large region that second number is **not** the whole block: `03 05` announced 3,145,728 bytes
in its report and headed its bulk answer with 65,536. A big region therefore arrives as **several
length-headed frames**, and a reader that stops at the end of the first frame stops 3 MiB short of
what the device committed to, mid-transfer, which is rule 8's disaster. The reader carries the
report's total through the reading (`read_framed(..., up_to=announced)`) and keeps taking frames
until it is reached.

Two corollaries. A frame's own header is a short packet of four bytes, and the gaps between frames
are at least as long as the remote's one-second pauses, so "the answer is over" needs two different
patiences: a short one for "has an answer started at all", and a long one for "is the next frame
coming". Conflating them is how one `--regions` run spent 14 seconds on a region the remote had not
answered, and how an earlier version stopped reading in the middle of a slow device's answer.

**Both behaviours are now measured** (2026-12-11, same remote, same evening, 25 minutes apart):

| reading | how the 3 MiB of `03 05` arrived | result |
|---|---|---|
| inventory run, region asked first | one header, then the block continuously at 90 kB/s | 3,145,728 bytes, complete, no further header |
| a second read of the same region, minutes later | a header of 65,568, payload, then **another header of 65,568**, payload, … | frame chasing took over and the block completed |

So the remote hands out a big region either as one block or as frames of 65,536 payload bytes, and
which of the two it chooses is not something the host can rely on. That is exactly why the reader
carries the report's total and follows headers until it is reached: a reader written for either
behaviour alone breaks on the other, and breaking means stranding.

And a reader that wants only the size *could* stop after the report - it must not, because what
follows is a transfer the device has already committed to (rule 8). `--regions` therefore reads
every block it asks about (`region_header(..., drain=True)`), and the option that stops at the
announcement is called `--announce-only` and says what it costs.

Take the bulk answer in whole packets. The header arrives as a short packet of its own - four bytes
on `EP2`, four or sixteen on `EP1` - and asking the pipe for exactly four bytes consumes the packet
it came in: the host controller copies four bytes up and drops the rest. A four-byte-at-a-time read
of a data pipe is how this project spent an afternoon believing the remote sent nothing (2026-12-11,
§6.2).

`EP2` only starts after `EP1` has been served: the report and its length field are the beginning of
the answer, and a reader that never takes them leaves the transfer unarmed - this is what an early
measurement looked like ("poll `EP2` alone and it stalls at the first packet"). Serving `EP1` for
the rest of the transfer, however, is **not** needed, and trying to do it costs a factor of 17
(§6 rule 3, §6.1): once the window is running, reading `EP2` alone takes it all, measured
2026-12-09. So the loop is: read `EP1` until the answer begins → then drain `EP2`, with a look at
`EP1` now and then. On the reference capture the first bulk packet follows the report by **6 ms**
(docs/08 §6); on this host, through libusb and a virtual machine, it has measured up to 0.1 s, which
is the only reason `FIRST_REPLY` is generous.

## 4. The operations, and the regions under operation 3

| frame | answer | content |
|---|---|---|
| `00 00` | 64 / **142** | self-description (§9); 142 B when the remote is idle, 64 B while it is busy (§7). Its bytes 2..5 are *not* a length - the record follows the opcode and status directly |
| `01 00` | 64 | the version block: `05 02 10 03 01 37 00 2d 00` then `66` fill |
| `02 …` | 64 | **the write path** - "a download of N bytes is coming". Never sent here (§6 rule 7) |
| `03 00` | report + **262,144** B | the **data window**: profile table first, then the continuous cycle (§5). What `--info`, `--backup` and `--region 0` read |
| `03 01` | report + **2,293,760** B | 2.19 MiB, **read in full 2026-12-11**. Begins with `2a 04 80 00` repeated, 38 % `FF`, no strings: a dense table, still unnamed in the vendor's code (it builds the command, `raw_UploadFile` type 2, and never says what it reads) |
| `03 02` | report + **800** B | the favourites block; all `FF` on this remote |
| `03 03` | report + **1,960,884** B | the whole data set the vendor software writes *down* (§4.1): 64-byte header + favourites + icon index + icon bitmaps. No command for it exists in the vendor's code, and it is the number the remote quotes at byte `0x2A` of its self-description |
| `03 04` | status **`0x63`**, 0 B | **refused, both ways.** The two-byte frame is refused, and so is the exact six-byte form the vendor's builder assembles (`03 04 00 00 00 01`, `…00 02`, `…00 00`, measured 2026-12-11 on a healthy remote): same status, no length. Either the arguments mean something else than "icon number", or region 4 is only answerable in a state this remote is not in (docs/09 §4 has the disassembly) |
| `03 05` | report + **3,145,728** B | 3 MiB, **read in full 2026-12-11**, and the region that showed a large answer can arrive as frames of 65,536 bytes (§3). Starts `20 00 01 00 0a 26 10 0e`, 26 % `FF`, no strings; it is **not** the icon bitmaps (those live in region 3) and not the window's IR bank |
| `03 06` | report + **9,264** B | the channel icon index, 12 bytes per entry: 772 entries today, 777 (9,324 B) in the capture of 2026-12-10 - the index follows what is actually stored, so it shrinks when icons go |
| `03 07`… | — | no command exists for these in the vendor's code; `--regions` asks anyway |
| `04 …`…`07 …` | — | **no such operation**: each is answered with a device reset (§6 rule 2) |

The sizes above were taken from the remote on 2026-12-11 (`--regions`, which now reads each block
to its announced end rather than only asking for its length). Byte 1 of operation 3 is a region
selector with at least seven values, four of which the vendor's own binaries name.

### 4.1 Region 3 is the data set, byte for byte

The upload Philips' software performed on 2026-12-10 (§docs/08 §4) moved 1,960,884 bytes down the
bulk-out pipe. On 2026-12-11 the remote was asked for region 3, and what came back is **identical to
that captured image**: same 1,960,884 bytes, same SHA-256 (`bec6bd886192f53f…`), compared
byte-for-byte between `reverse-engineering/backup/2026-12-11/region-3.bin` and the `EP2 OUT` stream extracted from the
capture with `reverse-engineering/tools/pcap_usb.py --ep 0x02 --out`.

The read-back also produced the first piece of readable text found outside the window: **each icon
block begins with the channel's name in ASCII** - `3sat`, `ABC Family`, `Antena 3`,
`ARD - Das Erste`, 769 of the 772 - which is what §4.1's table now records.

The layout is the download header's own, and every part of it is separately readable:

| in region 3 | length | equals |
|---|---|---|
| 0 | 64 | the download header, starting with the version block `05 02 10 03 01 00 2d 00 37 00`; the three region lengths sit at +46, +50, +54 as 800 / 9,264 / 1,950,756 |
| 64 | 800 | region 2, the favourites block, byte-identical |
| 864 | 9,264 | region 6, the icon index, byte-identical |
| 10,128 | 1,950,756 | the icon bitmaps: 772 blocks, 792 to 4,960 bytes apart (median 2,529). **Each block begins with the channel's name in ASCII** - `3sat`, `ABC Family`, `Antena 3`, `ARD - Das Erste`, `A - Atlantic - Halifax` - 769 of 772, followed by the bitmap data. The index entry's two offsets are two pointers *inside* that block (typically 4 to 24 bytes apart), not its bounds |

Every one of the 772 offset pairs lands inside the bitmap area with `end > start`, and no icon id
occurs anywhere in the 256 KiB window: the channels a user actually selected are not stored in
region 0, which is a second, independent pointer to the still-unfound general-settings area.

So region 3 is one command that reads back the whole data set the vendor software keeps in the
remote, and it is the number the remote quotes at byte `0x2A` of its self-description. Nothing in
the vendor's code builds a command for it: the read exists, the shipped program just never uses it.

The three named regions come from the vendor's binaries and are confirmed by the sizes its software
asked for on the wire (`03 06` → 9,324 and `03 02` → 800, both in the capture, docs/08 §2), and by
the functions that build the commands (`raw_UploadRawFavorites`, `raw_UploadRawIconDbIndex`,
docs/09 §4).

`00 00 04 00` is the record's **length** (`0x40000`), not an address: re-arming returns the same
window from the beginning (§8).

The refusal of operations `0x04` and up was measured 2026-12-09 by
[reverse-engineering/tools/probe_record.py](../reverse-engineering/tools/probe_record.py): the remote is re-enumerated over USB, asked for
record `0x00` (so it is demonstrably awake and accepting selections), and only then for the unknown
index. Records `0x01` and `0x03` answered correctly in the same run with the same procedure;
`0x04`, `0x05`, `0x06`, `0x07` each reset the device. **The conclusion has since been re-read in the
light of the capture**: what was being tested was byte 0, the *operation*, and the operation space
ends at 3 - which says nothing about byte 1. Operation 3 does have regions 4, 5 and 6, and they are
what `--regions` exists to find (docs/08 §2, docs/09 §4). So "no record selection reaches another
block of the flash" is no longer true: region selection is exactly what byte 1 does.

**Pitfall when asking for a region**: executing `03 00` answers a short 64-byte report first, and the
window follows afterwards on the bulk endpoint. A reader that stops when the length announced by that
first reply is satisfied throws the whole window away (this is exactly what the first version of
`reverse-engineering/tools/walk_records.py` did, and it looked like the device had stopped streaming). Under the framed
protocol the rule is now the opposite of what this file used to say: **end a read on the announced
length** - take the report, read its number of bytes, and only use silence as the fallback for a
remote that answers in the old unframed way.

## 5. The data window: one fixed 256 KiB block

Measured 2026-12-07/08: three consecutive full arms produced **byte-identical** windows
(262,144 B each, 0 conflicts, digest `fb188657…`), and distinctive 200-byte probes taken from
the window occur **exactly once** inside it - with one exception, the IR bank of §5.1, which the
window holds twice. So the record-3 reply is one fixed block that the device re-sends from the
beginning on every arm. It is not an address-selected slice of flash
and it is not a repeating cycle (both of those were believed earlier - see §11).

The complete, byte-by-byte account is generated in [07-memory-map.md](07-memory-map.md)
(`reverse-engineering/tools/memory_map.py`); the summary of the same data:

| offset | content |
|---|---|
| 0 | 4-byte payload header `00 00 04 00`, then a byte that counts the device records (5 → 6 when the user created a device) |
| 11 … ~650 | device records, 107 bytes each (§10) |
| 2,145 … 2,536 | activity records: names, device assignment, macros |
| 9,946 / 20,136 | small blocks of IR code data; new codes are appended here (a 21-byte code record appeared when a button was re-recorded) |
| 61,080 / 93,541 | small u16 tables with one row per device (extended when a device was created) |
| 74,797 … 80,167 | **the button tables** of the devices (§10) plus library name fragments |
| 112,649 … 151,333 | IR signal samples (repeating 16-bit timer pairs) and high-entropy learned code blocks |
| 243,714 … 262,147 | the **second copy of the bank** that starts at 112,642 (§5.1), cut short by the end of the export |

44,120 of the 262,148 bytes are populated, the rest is erased (`FF`) or zero - so this is the
**user data + IR code area**, not the program code.

| Property | Value |
|---|---|
| size | 262,144 bytes (`0x40000`), announced in the length header |
| on the wire | **262,148 bytes**: the 4-byte length header plus that payload, then the remote falls silent by itself (`reverse-engineering/tools/past_the_window.py`, 2026-12-09) — nothing follows the block |
| re-arm | returns the same bytes from the start (no cursor; the only internal duplicate is the IR bank, §5.1) |
| capacity of the device area | 19 numbered slots of 107 bytes plus the type record = **20 device records**, matching the manual's "bis zu 20 verschiedene Geräte" |
| populated | 44,120 of 262,148 bytes (16.8 %); 44,018 of them inside a labelled region |
| erased filler | sparse `FF` runs inside structured areas, so `FF` ≠ free space |

The captures taken before 2026-12-09 were cut at 262,144 bytes, so the last four bytes of the
payload are missing from `reverse-engineering/backup/2026-12-08/deep.bin` (they are `68 5a 68 5a`). The complete
stream is `reverse-engineering/backup/2026-12-08/deep.pdeep-1.bin`, which today's reading reproduced byte for byte
(SHA-256 `cec678fbcba85f01…`) — another sign that this block really is fixed content rather than
a window that moves.

### 5.1 The IR bank is stored twice, and the window cuts the second copy short

Offsets **112,642…131,071** and **243,714…262,143** are the same 18,430-byte block, one exactly
131,072 bytes after the other. Measured agreement between the two copies:

| reading | copies identical |
|---|---|
| 2026-12-07 | 66.67 % (12,287 of 18,430) |
| 2026-12-08, and again 2026-12-09 | 99.99 % (18,428 of 18,430) — the only two bytes that differ are the per-copy field at the start |

Each copy carries a 2-byte field at its start that differs between the copies (0x656d / 0x73dc on
12-08) followed by a 6-byte signature (`b3 77 25 c2 ff 3f`; its first byte was `bb` on 12-07).
That is a redundancy pair with a checksum or serial number, and **the second copy can lag behind**
— so a backup must keep both copies and must not assume the second one is current.

The block itself runs to 131,847, i.e. its second copy would have to end at 262,919 - **771 bytes
past the last byte the remote ever sends**. So the mirrored copy is incomplete in the export, and
what follows it is not: the window ends where the region ends. That content is unreachable
*through region 0* - and, as of 2026-12-11, that is no longer the same as unreachable altogether: the
remote has other regions (§4), three of which have never been asked for, and one of them is a likely
home for the 1.9 MB of IR and icon data that the vendor's data set carries and this 256 KiB block
does not. Whether the tail of a mirrored IR bank lives in one of them is now a question `--regions`
and `--region N` can answer - which is the first thing to try with the remote on the bench.

## 6. Device protection behaviour (eight rules, each one cost a reset)

1. **Never write `EP1 OUT` while a stream is running.** Mid-stream writes produced resets (the
   classic symptom), and the abort of `reverse-engineering/tools/dump_prestigo.py` was caused exactly this way. The
   vendor's own recovery primitives are worth knowing, because they are narrower than ours:
   `WinUsbWrapper.dll` imports `WinUsb_ReadPipe`, `WritePipe`, `AbortPipe` and `ResetPipe` - and
   **not** `WinUsb_ControlTransfer`, so the shipped software cannot issue a device reset or any
   control request at all. Its entire idea of recovering a stuck transfer is `AbortPipe` plus
   `ResetPipe`, which is `CLEAR_FEATURE(ENDPOINT_HALT)`. In the reference capture it never needed
   even that (EP0 is silent after enumeration, docs/08 §7). It is worth knowing how narrow that
   ladder is, because it turned out to be **shorter than the problem**: on 2026-12-11 the remote
   was left mid-transfer, and `CLEAR_FEATURE(ENDPOINT_HALT)` did not mend it, and neither did
   `dev.reset()` - only taking its power out did (rule 8, and §6.3 for the measurements).
2. **Operations above `0x03` do not exist.** `04 00`, `05 00`, `06 00`, `07 00` are each answered
   with a reset. This was measured 2026-12-09 without the confound that made the earlier result
   ambiguous (§4): freshly re-enumerated remote, `0x00` answered first, and `0x01`/`0x03` answered
   correctly in the same run with the same procedure. Note what this does *not* say: it is a
   statement about byte 0. Byte 1 - the region under operation 3 - has values 0, 1, 2, 4, 5 and 6
   in the vendor's code, and three of them had never been tried here when this rule was written
   (§4, docs/09 §4). What the previous version of this rule claimed - that indices merely have to be
   *offered in ascending order* - is **wrong in the other direction**: ordering does not matter at
   all, see rule 5.
3. **`EP1 IN` must be served, but not at the cost of `EP2`.** §3 measured that the *reply* to a
   command stops coming if the report endpoint is not read, and the framing of every record answer
   depends on it. What is **not** true, measured 2026-12-09, is that it has to be serviced between
   individual data packets: reading `EP2` alone for 5.4 s delivered the whole window without
   stalling. Serving `EP1` once per round rather than once per packet is therefore both safe and
   17 times quicker (§6.1).
4. **The first command after a long idle resets the remote** (confirmed 2026-12-07: device
   detaches, re-enumerates ~1 s later, then behaves normally). Passive — reading nothing writes
   nothing — and the device returned correctly each time. Recovery: wait for re-attaching,
   retry. A `libusb` device reset (or unplugging) clears the same state on demand.
5. **One command at a time, and nothing sent while an answer is owed.** The device keeps the
   previous answer in a transfer buffer that has to be emptied before the next command (§3).
   Ascending order is *not* part of this: measured 2026-12-09, `03 00` arms correctly
   directly after `00 00` (`reverse-engineering/tools/arm_timing.py --skip-low`, and every reader run since), so the
   walk through the lower operations costs ~3 s and buys nothing. The reader asks for the window
   directly and falls back to the longer sequence on a clean remote if that produces nothing - and
   **that fallback is where operation 2 used to be sent**: the walk was written as "records 1, 2 and
   3", and once the capture showed that byte 0 is an operation, number 2 in that list turned out to
   be the download command. It is banned structurally now (`arm_records()` raises if operation 2 is
   ever listed, and `tools/test_reader_timing.py` asserts it never reaches the wire).
6. **"No data for a moment" is not the same as "it has finished".** A reply can take seconds to
   *start*; a wait that concludes "done" before the first packet looks identical to a completed
   transfer, and the frame sent next then lands while the device is still producing the previous
   answer - which resets it. This was the cause of an uninterrupted series of self-resets on
   2026-12-09, and it is what an early exit now has to earn: wait for the answer you asked for
   (up to 6 s for the first packet), then flush the report channel, then write. Under the framed
   protocol this rule has a much better form: the answer announces its length, so "finished" is a
   number, and the wait for silence is only the fallback for the unframed path.
7. **Never send operation 2, and never write the bulk-out pipe.** Operation 2 is the remote's
   "prepare to be written" command; with the bulk pipe it replaces what the device holds, and the
   vendor's own help file says an interrupted transfer puts the remote into recovery mode
   (docs/09 §6). Nothing in this program can produce either: `OP_PREPARE` appears in constants and
   in prose, and the ban is enforced in `arm_records()` rather than left to discipline. The write
   path is documented in docs/06 §D so that whoever reads the flash some day does not have to
   rediscover it.
8. **Once a block has been announced, read it to the end - including the ones this program does
   not want.** This is the expensive rule of the set and the last one found. A read is answered
   twice: the report states a length, then that many bytes follow on `EP2 IN`. Stopping between the
   two - deliberately (`--limit`), by accident (Ctrl+C), or because a clever `read_target()` said
   the device records were already complete - leaves the remote in a state where it answers every
   command *perfectly* (operation 0 gives its self-description, operation 3 gives the right length
   for every region) and sends no data at all, for any region, forever:

   | what was tried on the stuck remote | result |
   |---|---|
   | `GET_STATUS(ENDPOINT)` on all four endpoints | nothing halted, host side or device side |
   | `CLEAR_FEATURE(ENDPOINT_HALT)` on `EP2 IN` (the vendor's deepest move) | next read: 0 bytes |
   | `dev.reset()` + `SET_CONFIGURATION` + fresh command sequence | next read: 0 bytes |
   | the owner removing its power for 10 s | reads correctly, first try |

   The best explanation is the bulk IN data toggle, or the device's own send task waiting for a
   host that already left: both are state its firmware keeps across a USB reset, and only a
   power-on clears. Two consequences, both now enforced in code:

   * the framed reading always takes the announced block. At the measured 60 kB/s the whole
     262,144-byte window is 4.3 s, so finishing what was started is *cheaper* than the old
     early exit plus the recovery it caused;
   * `--regions`/`--report` drain each region they ask about, and the switch that skips that is
     called `--announce-only` rather than something that sounds free.

   `tools/test_reader_timing.py` asserts the first of these: on the framed path the byte count
   must equal the announced length, and "read only 2,600 bytes because that held the records" is
   now reported as a failure rather than as efficiency.

### 6.1 Throughput: it was never the remote, it was how the host asked

The same remote, the same minute, three polling patterns:

| how the host reads the two endpoints | rate | measured |
|---|---|---|
| **drain the data channel, look at `EP1` once per round** | **48,000 - 61,800 B/s** - the complete 262,148-byte export in 2.5 - 5.4 s | 2026-12-09, `--timing` and the phase test |
| one packet from each channel alternately, `EP1` with a 20 ms timeout | 2,808 - 2,924 B/s (the window in 88 - 93 s) | 2026-12-09 |
| the same alternation, `EP1` with the library's 1 s default | **63 - 64 B/s** — the celebrated "slow state" | 2026-12-07/08 |

A bulk IN packet is only delivered while a transfer is outstanding on that endpoint. A loop that
blocks for a second waiting for a *report* that is not coming therefore asks the remote for data
once per second, and the remote, having no buffer offered, keeps the packet - which is exactly the
"one packet per second, device NAKing" picture usbmon showed. That is what the earlier two-state
theory ("fast after it has rested, slow after repeated reads") was looking at: **the state was in
the reader, not in the remote**, so everything in the older documents about waiting for the remote
to rest, reading only once, and planning for 63 B/s is obsolete. The device delivers at the
full-speed bulk ceiling (64 B per millisecond frame); the remote is never the bottleneck.

Two consequences worth remembering:

* a reading that "ends after a pause" is a host artefact too - the pause is the timeout, so the
  end of a transfer must be decided on a *content* target (§5, `read_target`) and only secondarily
  on silence;
* the interrupt endpoint tells you nothing about speed: USB polls it itself (bInterval ≈ 50 ms
  here), so a "50 ms per packet" figure on `EP1` describes the host controller.

### 6.2 Host-side measurement traps (each one cost a wrong conclusion here)

* **`dev.timeout` is ignored by this pyusb (1.3.1).** The timeout has to be passed to
  `dev.read(ep, size, timeout=…)`; without it every empty read took the library default of 1 s.
* **that timeout is in milliseconds, and a fraction is truncated to zero** - `timeout=0.15` is
  `timeout=0`, which libusb means literally: *wait forever*. That hung a read indefinitely and
  looked like the device had died.
* **never interleave a blocking wait on `EP1` with reads on `EP2`** (§6.1: 17x, then another 20x).
* **a stalled transfer is easy to mistake for an idle device**: after a partial read the remote is
  still trying to send the rest of the window. `bulk_quiet()` cannot detect that with an unbounded
  read - the leftover packets arrive instantly - so the reader stops a leftover stream on purpose.
  As of rule 8 it no longer needs to: the reading finishes what it starts, and the pipe clear that
  used to be the first rung of the recovery ladder is now known to be unable to help
  (§6.3 - it clears the halt flag, not the data toggle).
* **`dev.read(ep, 4)` does not give you the first four bytes of a packet and leave the rest in the
  pipe.** It consumes the packet: the host controller copies four bytes up, and the other sixty
  are gone. Reading a `[u32 length]` header in four-byte mouthfuls therefore ate one packet per
  read on `EP2` and delivered the *second* packet's content where the length should have been -
  which this program misread as "the remote sends nothing" (fixed 2026-12-11: a frame is taken in
  units of the endpoint's own maximum packet size).
* **a transfer that returned less than was asked for is not the end of the payload.** libusb ends
  a bulk transfer at the buffer limit as happily as at a short packet, so `len(got) < size` with
  `size = 4,096` ends after the first 4 KiB of a 256 KiB block. Only an empty read means the
  device stopped, and only a return shorter than a full packet means the transfer is over.
* **the host's own pauses look like device behaviour.** The 29 ≈1 s pauses in the capture are the
  remote's (docs/08 §6, exactly every 65,472 bytes), but the "one packet per second" this project
  believed for a day was the reader's 1 s default timeout (§6.1). Attribute a pause to the device
  only when the host was not the one waiting.

### 6.3 One power cycle, four transfers: the session of 2026-12-11

The measurement that produced rule 8, in order, on a remote that had refused every transfer since
the vendor software's write of 2026-12-10:

| time | what happened | bytes on `EP2 IN` |
|---|---|---|
| 17:53 | owner removes power for 10 s, re-enumerates as bus 3 addr 6 | - |
| 18:45 | region 0, read to its announced end | **262,144** in 4.27 s (60 kB/s) |
| 18:45 | region 6, complete, same minute | **9,264** in 0.78 s |
| 18:45 | region 2, complete | **800** in 0.69 s |
| 18:45 | region 0, stopped at 2,000 of 262,144 | 0 (the refusal had begun) |
| 18:45 | region 6, complete | 64, then silence |
| 18:45 | `CLEAR_FEATURE(ENDPOINT_HALT)` on `EP2 IN`, then region 6 | 0 |
| 18:45 | `dev.reset()`, re-open, then region 6 | **9,264** - and this is where the table disagrees |
| 19:17 | a second partial read (98,304 of 262,144) from the reader | 98,304 |
| 19:20 | any read at all, after that | 0, through `clear_pipes`, `dev.reset()`, `SET_CONFIGURATION` |

The 18:45 reset row looked like a mend and was not one: the reset happened *after* a read that had
returned nothing, and the following transfer succeeded because the device had been reset out of a
state with no half-sent block outstanding. The 19:20 row is the careful re-test of the same move
after a real partial read, and it failed. `stop_stream()` carries both results; the conclusion the
program acts on is the conservative one - **do not get there**, read the announced block.

Three announced blocks in a row after one power cycle is the other half of the finding: a cycle
buys as many complete transfers as you ask for, which is what makes "always finish the block"
affordable rather than heroic.

`tools/test_reader_timing.py` checks these against a simulated remote, including the two properties
that must never regress: no frame is ever written while an answer is in flight, and operation `0x02`
is never sent at all.

## 7. "Busy" state and reading identity without a replug

The remote answers the **self-description (`00 00`) with 64 bytes while it is still streaming and
142 bytes when idle** — the length doubles as a busy flag. (This file said `01 00` here for as long
as byte 0 was thought to be a record index; `01 00` is the version block, §4 and docs/08 §2.) The
captured busy answer is:

```
00 00 00 01 53 52 54 39 33 32 30 20 00 05 01 0a 00 01 06 0e 00 01 00 00 04 00 00 00
04 00 00 00 23 00 00 00 23 00 00 00 28 00 c8 25 1e 00 00 00 30 00 00 00 30 00 02 66 66 …
```

fifty-five bytes of record and then `0x66` padding to the 64-byte packet - the same fifty-five the
vendor's controller copies and no further (docs/09 §5).

The framed exchange makes this cheap: `report(OP_STATUS)` asks once and reads the answer by its
announced length, 0.2 s. When the remote answers in the old unframed way the reliable sequence is
still the patient one:

1. ask for the self-description; if the reply is 64 bytes, the device is busy;
2. clear the condition by finishing or stopping the stream (§6.2), not by resetting if it can be
   helped;
3. ask again, draining both endpoints, until the length is 142.

A subtlety that cost several wrong readings: **an execute answers the command that was selected
before it**, so a single attempt that writes frame and trigger back to back can pick up the
*previous* answer's data if the endpoint still held it. Under the framed protocol the report's first
byte names the operation it belongs to - the vendor's own code checks that too (docs/09 §4) - so a
reader can tell a stale answer from the one it asked for instead of retrying blindly.

## 8. Re-asking the same command is idempotent — but byte 1 is not decoration

What was originally written in this section was measured with 16-byte frames whose bytes 2..7 were
varied (0, 2, 4, 0x1000): every attempt delivered the same 148,464-byte prefix byte for byte, and two
readings that looked different (139,264 and 512 bytes) turned out to be **truncated copies of the
same window** - the next write cut the stream short. That is still correct, and it is still the trap
to recognise: compare content, not length.

What it was taken to mean - "there is no address selection in the read command" - is wrong, and the
capture explains the experiment: bytes 2 and beyond were varied while the argument that matters is
**byte 1**, and the frame was half the width the vendor uses. So:

* repeating `03 00` returns the same 262,144-byte window from the beginning every time - the remote
  keeps no read position between commands, which is what makes a partial read harmless;
* `03 01`, `03 02`, … select **different regions**, with different announced sizes (docs/08 §2 and
  `--regions`);
* beyond byte 1 there is one known argument in the whole command set: the region-4 read is six bytes
  and carries a 16-bit number (big-endian) plus two more, which is the vendor's way of asking for one
  icon's data (docs/09 §4). Nothing else on the command channel takes arguments; the download's size
  and type are carried in the operation-2 frame itself.

## 9. The self-description (operation 0)

The byte-exact answer of a real remote, captured while it was mid-stream (docs/08 §2), is 55 bytes
and then `0x66` padding to the 64-byte packet. Four samples were taken in that session; they differ
in one field only, and that one field is the most interesting thing in the record:

```
0x00  00 00 00 01 53 52 54 39  33 32 30 20 00 05 01 0a
0x10  00 01 06 0e 00 01 00 00  04 00 00 00 04 00 00 00
0x20  23 00 00 00 23 00 00 00  28 00 c8 25 1e 00 00 00
0x30  30 00 00 00 30 00 02                              then 66 66 66 66 …
```

| off | value in the capture | what can be said about it |
|---|---|---|
| 0x00 | `00 00 00 01` | a prefix, not a length: the bytes that follow are the record itself, starting with the model name. The idle answer observed on the bench begins differently (`08 00 00 00 04 01 …`) and is 142 bytes long, so this prefix is the least understood part of the record |
| 0x04 | `"SRT9320 "` | the model name, eight bytes: `"SRT9320"` plus a trailing space, so the next field begins at `0x0C`. `find_identity()` anchors here rather than on any header |
| 0x0C | `00 05 01 0A` | a four-byte group, leading zero, read by our tools as the version `5.1.10` (the three bytes at `0x0D`) and called "firmware" - **unproven**, see the note below |
| 0x10 | `00 01 06 0E` | `1.6.14`, called the device library - unproven |
| 0x14 | `00 01 00 00` | `1.0.0`, called the data format - unproven |
| 0x18, 0x1C | 4, 4 | two small counters, identical in every sample |
| 0x20, 0x24 | 35, 35 | two more, also identical: the obvious candidates for "slots" and "used slots" |
| 0x28 | `28 00` = 40 | a 16-bit value |
| **0x2A** | **1,975,752** → **1,960,884** | **the size of the stored data set.** The last sample, taken 1.4 s after the sync finished, states exactly the length of the image that had just been written down (docs/08 §5). It is not free space: it moved by exactly the amount the five deleted icons occupied, 14,868 bytes, and the number is a size rather than a remainder |
| 0x2E | 0 | 16-bit |
| 0x30, 0x34 | 48, 48 | two more values of the same shape as 0x20/0x24 |
| 0x36 | `02` | the byte the user of this remote confirmed as the **battery state** (it was `03` on another day). Verified on the bench in the 142-byte form; the busy form agrees in position but this is the one field whose meaning came from a human rather than from a hex dump |
| 0x37…0x4A | - | only present in the idle 142-byte answer, together with a second copy of the counter at 0x37 and a printable fingerprint at 0x47 (`((P2`, `P)P3`, `(P)4` on different days - it changes, so it is not a version) |

Two cautions, both learned the hard way:

**The two lengths are not the same record at two sizes.** The older version of this table mixed the
two answers into one: it put the name at `0x07` (where the *idle* answer has it, behind a longer
prefix) and the versions at `0x0D`/`0x11`/`0x15` (which are the version bytes of the *busy* answer,
whose four-byte groups begin one byte earlier, at `0x0C`). Read as one record, those rows overlap -
a name running to `0x0E` and a field starting at `0x0D`. A field-by-field comparison of the two forms
on one remote in one minute has still never been done; what the idle form's extra 87 bytes hold, and
whether its `0x18`-onward fields sit at the same offsets, is an open question that `--report` can
answer in one run.

**`0x66` is padding.** Reading the fill as a field produced the phantom counter `0x66666666` =
1,717,986,918, which was reported here as a storage figure for a while (§11). Anything at an offset
beyond the announced length is not a value: ask for the length first (docs/08 §4), and never believe
a number that ends in `6666`.

## 10. User data structures

Established by comparison of records and, decisively, by a **differential**: the owner created a
device, linked its volume keys and re-recorded one button between two full captures
(2026-12-07 and 2026-12-08, both 256 KiB). 7,785 bytes changed, and every change belongs to one
of the structures below. Tools: `reverse-engineering/tools/find_changed_records.py`, `reverse-engineering/tools/side_by_side.py`.

### 10.1 Device record — 107 bytes, starting at ~0x69, one per slot

```
00 : 30 00 01 00 02 00        constant record marker
06 : u8                       slot number (0-based)
07 : u16                      device type id; bit 0x1000 set = a page the user created from
                              that library type (Licht 0x1007 -> Receiver 0x0007,
                              TV 2 0x101d -> library type 0x001d)
09 : u16 , 11 : u16           two more references into the IR library area (meaning unknown)
13 : [32] ascii               device name, zero padded
45 : [47]                     code pointers (24-bit pointers + 0x00 filler)
92 : u16                      number of buttons   <- VERIFIED: equals the row count of the
                              device's button table, for all five devices (40/25/27/31/53)
94 : u16                      72 * (slot + 1)
105: u16                      flash pointer (0xbb.. / 0xbd..)
```

An unused slot is all `FF`. Five numbered slots are in use here; the record in front of the slot
table is the **device type** the page was created from (`UST Projektor`, no ids, same trailing
fields).

### 10.2 Button table — 13 bytes per button, one table per device

Found in the 74-80 KiB area on 2026-12-08 and confirmed by the counts:

```
u16 device type id | u8 button number | u8 0 | u16 flags | u16 entry | u16 code | 3 zero bytes
```

* `entry` counts up through the device's own list, `code` numbers an IR signal in the code area;
* the table is exactly `number of buttons` rows long - Receiver 40 rows, UPC Box 25, Licht 27,
  PC 31, and the new TV 2 arrived with 53 rows in one piece at 79,479;
* this is where a **re-recorded button** lives: the button keeps its number, the code it points
  at (or the code's content) changes. Nothing else in the record changes, which is why a single
  reading cannot name the overwritten buttons - two readings can (`--changes`).
* the tables have **gaps** (UPC Box has no rows for 0x09, 0x0b, 0x0d, 0x0e, 0x15-0x17), and the
  activity `Fernsehen` presses `UPC Box / 0x0026`, which is outside that table entirely. So a
  page can have buttons that carry no IR code of their own (navigation keys), and a button
  number missing from the table is normal, not a parse error. Confirmed by the owner's screen,
  which really shows `OK` on that step.

### 10.3 Activity record

Name record `01 01 <n>` + name, then a three-u16 record naming the devices the activity works
with, then the macros:

```
u8 = number of steps, then per step 6 bytes:  u16 device | u16 key | u16 value
device == 0  ->  delay of `value` ticks, 1024 ticks = 1 s  (256 -> 0.25 s)
device != 0  ->  press `key` of that device with `value`
```

Verified exactly for `Fernsehen`: 4 steps in the start macro, 7 in the stop macro, with the
devices, order, key numbers and both 0.25 s delays the remote displays. The scan for the step
count byte has to advance **one byte at a time** - a two-byte scan steps over it and the whole
macro disappears (that bug hid the start macro for a day).

### 10.4 What the differential showed

| changed area | meaning |
|---|---|
| byte 4 (05 → 06) | number of device records |
| 533 (107 B) | the new `TV 2` device record |
| 79,479 (689 B) | TV 2's button table, 53 rows |
| 16,887 / 16,986 / 61,080 / 93,541 | one row added per table for the new device (u16 tables; the row at 93,541 is 14 bytes and carries the device type id plus a reference `0x1d`) |
| 20,227 (21 B) | a new IR code record appended after the existing ones |
| 112,642 / 115,544-117,973 / 156,076 (771 B) / 243,714-250,799 | IR signal samples and a large high-entropy block: the re-recorded signal and the library codes copied for the new device |

The 93,541-style rows are the best candidate for the "volume / programme keys come from another
device" setting of manual §4.2.4, and the third u16 of the activity record is the same kind of
reference (`0x1d` = the library type TV 2 was built from). **Not proven** which field is volume
and which is programme: that needs one more differential in which only that setting changes.

### 10.5 Not in this area

The general settings the owner asked about - **language (8 choices), screen brightness (80 %),
backlight time (5 s), key backlight (off), key sound (50 %)** - are not in region 0: no language
name appears anywhere in it (searched in latin-1 and UTF-16) and no byte sequence holds those values
as bytes or u16 pairs. "They must live in a part of the flash the known commands do not address" was
what this said until 2026-12-11; the better sentence now is **"they must live in a region we have not
read yet"**, because the known commands address more than one region (§4) and three of them have
never been asked. `--regions` is the first experiment, and on the bench it costs about half a minute:
if the language, brightness or backlight values turn up in region 1 or 5, the question - and with it
the claim that this program cannot back the settings up - closes the same day.

Undecoded otherwise: the meaning of a step's `value`, what the `entry`/`code` pair addresses
exactly, the IR signal sample format, and the format of the 24-bit code pointers in the record.

## 11. Corrections history

| believed | why it was wrong | how it was fixed |
|---|---|---|
| "the stream is a **cycle of ~256 KiB blocks**; re-arming moves a window" | the 256 KiB arm was treated as one block | full-window byte comparison → one 209,280 B cycle spanning more than one window (§5) |
| "`00 00 04 00` could be a start address" | length and address were both plausible | re-arming returns identical bytes; `0x40000` = the payload size (§4, §8) |
| "profiles are **lost between sessions** — the remote lost its data" | our own dumper discarded the first ~8 KiB, where the table lives | `reverse-engineering/tools/full_backup.py` keeps every byte; records appear in both captures at the same offsets |
| "`00 00 00 00` = erased flash" | sparse `FF` runs occur inside the structured area | reported as "sparse FF", not as free space |
| "the device sends ~1 packet/s" | that is the **slow** state; a fast one reaches 3.9-11 KB/s | both states measured on the same day (§6.1) |
| "a reset or re-plug restores the fast rate" | a deliberate `dev.reset()` immediately followed by a 64 B/s arm | cause listed as unknown (§6.1) |
| "the stream is a cycle of 209,280 bytes" | the probes used for that were repetitive filler and erased-vs-erased matches, which agree at almost any shift | distinctive probes occur exactly once; three arms return identical bytes (§5) |
| "the second half of the window mirrors the first (shift 131,072)" | 91 % agreement, but only because both halves are mostly `FF`; the real duplicate is one 18 KB block, not a whole half | comparing only non-`FF` areas, then measuring the duplicate exactly (§5.1) |
| "the reachable window is the whole exported area" | the mirrored bank runs 775 bytes past the point where its second copy is cut off by the window's end | geometry of the mirrored block (§5.1) |
| "record 3 delivers 262,144 B and then the next block follows" | the first packet after a re-arm is not a new header | the stream is one continuous cycle (§5) |
| "the firmware version is `5.1.10`" | offsets are consistent with three version structs, but the app→device correspondence was never measured | labelled `5.1.10 (our reading: firmware)`, unproven (§9) |
| "different variants of a frame give different windows" (139,264 / 512 B replies) | those were truncated copies of the same window, cut short by the next write | content comparison of the variant reads (§8) |
| the device is bus-powered | `bmAttributes 0xC0` = self-powered, 50 mA data only | corrected in §1 |
| **the remote has a fast and a slow state** (believed until 2026-12-09) | the same remote in the same minute delivered **61,800 B/s** with a different polling pattern: every "per packet" figure had been counting the host's own wait for a report that was not coming | §6.1, §6.2 - the states were in the reader |
| "`EP1` must be served continuously or the stream stalls" | the entire window arrives while only `EP2` is read; `EP1` matters for *starting* the answer, not for keeping it flowing | §3, §6 rule 3 |
| "record indices have to be offered in ascending order" | record `0x03` arms correctly directly after `0x00` | §6 rule 5 |
| "records `0x04`+ were refused *because* they were out of sequence" | retested on a freshly enumerated remote that had just answered `0x00`, with `0x01`/`0x03` answering correctly in the same run | §4, §6 rule 2 - the indices simply do not exist |
| "the exported area continues beyond 256 KiB" | the stream falls silent by itself after 262,148 bytes; the mirrored bank is merely cut short by the end of the export | §5, §5.1 (`reverse-engineering/tools/past_the_window.py`) |
| "our captures are the complete export" | they stopped at 262,144 bytes, four payload bytes short of what the remote sends | complete stream in `reverse-engineering/backup/2026-12-08/deep.pdeep-1.bin`; `docs/07-memory-map.md` regenerated at that width |
| "the data channel sends a packet every 53 ms" | 53 ms is the interrupt endpoint's own poll interval (and later the reader's timeout), never the bulk channel's | §6.1 |
| **byte 0 of a frame is a record index and the rest of the frame is decoration** (believed until 2026-12-10) | the vendor software's nine commands include `03 06` and `03 02`, which are one operation asking for two different things, with answers of 9,324 and 800 bytes; and it always writes **64** bytes, not 16 | §2, §4, §8 - byte 0 is an operation, byte 1 the region, docs/08 §2 |
| "operations `0x04`+ are refused, therefore the remote exposes no other data" | the probe varied byte 0 and concluded something about byte 1: the operation space does end at 3, but under operation 3 the vendor builds regions 0, 1, 2, 4, 5 and 6 | §6 rule 2, docs/09 §4 - `--regions` exists to ask about each |
| "a zero-length packet is what executes a frame" | the vendor sends a **one-byte** `00`; the rule is any packet shorter than the endpoint's 16-byte maximum, which a ZLP also is | §2, docs/08 §3 |
| **"end a read on silence, never on a length"** | written when no answer could be trusted to be complete; every answer in the capture is length-framed, the last packet is short by construction, and a silence-based end is what loses windows | §3, §4 - read the announced length, keep silence as the fallback for the unframed path |
| "the identity report is 142 bytes with the name at `0x07` and three versions from `0x0D`" | that table described two different answers at once: a triple at `0x0D` overlaps a name running to `0x0E`. The busy answer, measured byte for byte, puts the name at `0x04` and the triples at `0x0C`, `0x10`, `0x14` | §9 rewritten from the capture; a second dump of the idle form is still owed |
| "`0x2A` is a live free-space counter (1,991,086 / 1,990,830 / 1,965,010 on three days)" | the capture shows it as 1,975,752 before the sync and **1,960,884** 1.4 s afterwards - exactly the length of the image that had just been written | §9: it is the size of the stored data set |
| "the free-space figures PrestigoSync shows must come from a command we have not found" | `GetUserDataMemStatus` and its siblings only read fields of a cached copy of the self-description; the cache is filled once by `GetAllInfo`, which copies 55 bytes | docs/09 §5 - the numbers are in the record `--info` already reads |
| "the vendor's app downloads the icon library from Philips' server" | the matching network capture holds one DNS attempt for `update.homecontrol.philips.com`, NXDOMAIN, and the registry key says `VersionInfoUrl = http://fakeVersionInfoUrl`; everything in the download had been read out of the remote | docs/08 §8, docs/03 |
| **"the legacy fallback walks records 1, 2 and 3"** (in the code until 2026-12-11) | once byte 0 was known to be an operation, the middle step of that walk was **operation 2 - the download command**. It had been sent to real remotes, harmlessly, for months | `arm_records()` refuses operation 2 and the test suite asserts it never reaches the wire (§6 rules 5 and 7) |
| "the greyed menu items are waiting for something - a registration, a registry key, a device capability" | their update handler enables them from one member of the view object, and **no code writes that member** | docs/09 §2 - the features were cut by leaving the flag at zero |
| the device is bus-powered / asks 50 mA / has a CDC-ACM interface | `bmAttributes 0xC0`, `bMaxPower = 2 mA`, one interface `FF/A0/B0`, and the descriptors in the capture show four endpoints and no communication class | §1, docs/08 §7 |
| **`dev.read(EP2, 4)` gives you a 4-byte header and leaves the packet in the pipe** (in the code until 2026-12-11) | a bulk read consumes the packet it is served: four bytes asked, four bytes copied, sixty thrown away, and the *next* packet's content where the length should have been - which this program reported as "the remote announces 262,144 and sends nothing" | §3 - a frame is taken in units of the endpoint's maximum packet size; §6.2 |
| "a transfer that returned less than was asked for has ended the payload" | libusb ends a bulk transfer at the buffer limit as happily as at a short packet, so `len(got) < 4096` stopped a 262,144-byte block at 4 KiB - a stranding read, see rule 8 | §6.2 - keep going to the announced total; only an empty read is the device stopping |
| **"a half-read block is repaired by `CLEAR_FEATURE`, or failing that by `dev.reset()`"** (the recovery ladder until 2026-12-11) | measured against a remote stuck that way: the pipe clear returned no error and changed nothing (`GET_STATUS(ENDPOINT`: not halted, before or after), and the next read gave 0 bytes; a device reset, `SET_CONFIGURATION` and a fresh command sequence gave 0 bytes too. The owner's battery-out fixed it in one go | §6 rule 8, §6.3 - the program must not strand a transfer, because nothing it can send afterwards mends one |
| "the clever reading stops when the device records are complete" (`read_target`, ~2,600 bytes of a 256 KiB block) | the device has committed to the whole block by then, and the early exit is precisely the stranding of rule 8 - it cost the remote its willingness to send for the rest of the day, twice | §6 rule 8 - take the announced block: 4.3 s at 60 kB/s, cheaper than a recovery that does not exist |
| "the remote answers only the regions the vendor's code builds" | `03 03` answers with 1,960,884 bytes - the exact size of the data set the vendor software writes down, and the number at byte `0x2A` of the self-description - and no command for it exists in its binaries | §4, §4.1 |
| "`03 06` announces 9,324 bytes" | it did, in the capture, with 777 icons in it; the remote answered 9,264 (772 entries) after the sync of 2026-12-10, so the index tracks the stored set rather than being a fixed table | §4 - `--regions` prints both numbers when they differ |
