# 8 — The vendor software on the wire

Reference capture: `reverse-engineering/resources/pcap/philips-usb-capture.pcap` (8,147,296 bytes, 61,747 records),
taken 2026-12-10 with **VirtualBox's own USB capture** - the remote was attached to a Windows XP
guest with `VBoxManage controlvm … usbattach … --capturefile`, and the host's `usbmon` records were
written out as a pcapng file with link type 220. `reverse-engineering/resources/pcap/philips-redme.txt` holds the exact
commands, including the matching `--nictrace1` that produced `philips-network-capture.pcap` (§8).

What the session did is measurable from the file rather than from anybody's memory of it: the icon
index that came up at 20.0 s has 777 entries, the one that went down at 44.5 s has 772, and the data
set the remote reports in its own self-description shrank by **14,868 bytes** (§5, and docs/01 §9).
Five channel icons were removed and re-synchronised - one whole read-and-rewrite of a 1.96 MB data
set, which is precisely the write path this project promises not to use.

Reproduce everything below with the reader of the capture itself:

```
.venv/bin/python reverse-engineering/tools/pcap_usb.py                        # what is in the file, as a histogram
.venv/bin/python reverse-engineering/tools/pcap_usb.py --ep 0x01 --hex         # the nine frames and nine triggers
.venv/bin/python reverse-engineering/tools/pcap_usb.py --ep 0x81 --hex         # the nine answers
.venv/bin/python reverse-engineering/tools/pcap_usb.py --ep 0x02 --out sent.bin   # the download, byte for byte
.venv/bin/python reverse-engineering/tools/pcap_usb.py --ep 0x82 --out read.bin   # the two regions it uploaded
.venv/bin/python reverse-engineering/tools/pcap_usb.py --timing                # spacing, and command -> answer latency
```

`reverse-engineering/tools/pcap_usb.py` prints both halves of every URB (the kernel writes a `submit` record when the
host starts a transfer and a `complete` record when it ends), so a number quoted here can always
be traced back to a record count rather than to an interpretation.

## 1. What the traffic looks like in total

```
endpoint  direction  transfer   records   bytes
  ep00     host  -> device  control        60           0     (enumeration, 30 URBs)
  ep80     device -> host  control         15         174
  ep01     host  -> device  interrupt      18         585     9 frames of 64 + 9 triggers of 1
  ep81     device -> host  interrupt       18         612     9 reports of 64 + 9 length headers
  ep02     host  -> device  bulk        30,639   1,960,884    the download
  ep82     device -> host  bulk           161      10,132     the upload
```

Two numbers carry most of the information in the file. **585 = 9 × 64 + 9 × 1**: the whole session
sent nine command frames and nine trigger bytes, and nothing else, on the command channel.
**1,960,884**: the size of the download - and it is the same number the remote states, 95 seconds
later, at byte `0x2A` of its self-description, which is how that field was recognised as the size of
the **stored data set** rather than as free space (docs/01 §9).

## 2. The command frame is 64 bytes, and byte 1 is an argument

Every one of the nine frames, in the order the vendor sent them:

| time (s) | frame, first 8 bytes | what it asks for | the report that came back |
|---|---|---|---|
| 19.662 | `00 00 00 00 00 00 00 00` | the self-description | `00 00 00 01 53 52 54 39 33 32 30 …` (64 bytes, busy form) |
| 19.916 | `03 06 00 00 00 00 00 00` | read region 6 | `03 00 6c 24 00 00 …` → announces 9,324 |
| 20.396 | `01 00 00 00 00 00 00 00` | the version block | `01 00 05 02 10 03 01 37 …` (64 bytes) |
| 20.560 | `03 02 00 00 00 00 00 00` | read region 2 | `03 00 20 03 00 00 …` → announces 800 |
| 20.968 | `00 00 …` | the self-description again | 64 bytes |
| 43.019 | `01 00 …` | the version block | 64 bytes |
| 44.116 | `00 00 …` | the self-description | 64 bytes |
| 44.348 | `02 b4 eb 1d 00 04 00 00` | **a download of 1,960,884 bytes is coming** | `02 00 66 66 …` |
| 139.166 | `00 00 …` | the self-description, 95 s later | 64 bytes |

This is the correction that reorganised docs/01: the frame is **64 bytes wide** (the same width as
the data pipe, and the program had been sending 16), and the **second** byte is a region inside the
operation, not part of a "record index". `03 06` and `03 02` are the same operation asking for two
different regions, and each answer announces a different size. `01 00`, by contrast, is a
*number* (the version block, 0x37 bytes long), which is why the second byte is zero there and the
meaning is carried by the operation.

## 3. A short packet executes a frame - and the vendor's short packet is one zero byte

Each frame is followed, **85 to 93 ms** later, by a **one-byte** write containing `00`. That is what
makes the remote answer. The rule is not "a zero byte" but "a packet shorter than the endpoint's
maximum size", which is also why the zero-length packet this program used for weeks works just as
well: both end the transfer early, and the remote is watching for that, not for the value.

It also explains the observation that sixteen zero bytes get no reply: that is a *full-sized*
packet, so the remote reads it as a frame - the empty frame, operation 0 region 0 - and not as
"execute". A trigger must be short.

The 85 to 93 ms is the vendor's own pacing, not the device's: the frames and the triggers are the
only two things on that pipe, and nothing the remote does in between depends on the gap. The reader
keeps the gap anyway (`TRIGGER_DELAY = 0.08`) because it is free - a command costs 0.2 s either way
and the reader sends nine of them per session at most - but a protocol reader should not conclude
from it that the device needs a rest between the two halves of one command.

Nothing else was written to EP1 in the whole session: 585 bytes, no other endpoint, no control
transfer after enumeration. So the command channel needs no setup, no altsetting change, no
keep-alive.

## 4. The answer is a length header, then the report

The nine replies on EP1 IN arrive as a **4-byte** packet followed by a **64-byte** packet: the
header is the length of what follows as a 32-bit little-endian number, delivered as its own short
transfer. `40 00 00 00` = 64. The reader therefore never has to decide when a reply has ended - it
reads four bytes and then exactly that many.

The same framing carries the bulk data, and there the last packet proves it. Region 6 was announced
as 9,324 bytes, and EP82 IN delivered a 4-byte packet (`6c 24 00 00`), 145 packets of 64 bytes and
one of **48** - 4 + 145×64 + 48 = 9,328 = the header plus the region. Region 2, announced as 800,
came as a 4-byte header, 12 packets of 64 and a tail of **32** = 804. Both region reads together are
10,132 bytes, which is the whole upload in the capture, both complete, both ending on a short
packet exactly when the announced count is reached. `--ep 0x82 --out read-stream.bin` writes them,
and the two halves are then `[u32 length][payload]` back to back.

The first six bytes of a report are `[opcode][status][u32 length]`, and that is literally a length
wherever the command is a read:

```
03 00 6c 24 00 00 66 66 66 66 …     read, ok, 9,324 bytes follow (on EP2)
03 00 20 03 00 00 66 66 66 66 …     read, ok, 800 bytes follow
02 00 66 66 66 66 66 66 …           download accepted, nothing to send
01 00 05 02 10 03 01 37 00 2d 00    the version block: opcode, status, then the block itself
00 00 00 01 53 52 54 39 …           the self-description: opcode, status, then the record
```

Operations 0 and 1 are the two answers whose body is **not** a length: the remote replies with a
record straight after the opcode and status byte, which is why anchoring on the model name (the way
`find_identity()` does) beats trusting bytes 2..5 there. The version block is worth another look
some day: the report's body is `05 02 10 03 01` followed by the two little-endian words `0x0037` = 55
and `0x002d` = 45, and the download image of §5 begins with the same five-byte prefix and the same
two words in the opposite order. 55 is also the number of identity-record bytes the vendor's own
controller keeps (docs/09 §5), which may or may not be the same 55.

`0x66` is padding, nothing else: it fills the packet behind every short answer, and reading it as a
field value is the bug that produced the phantom `0x66666666` counter (docs/01 §9). Two lengths of
the self-description were ever seen on the wire: 64 bytes while the remote is busy and 142 when it
is idle (docs/01 §7), and the vendor's own controller copies **55** bytes of it into its object and
never looks further (docs/09 §5) - which is consistent with the capture, where the `0x66` padding of
the 64-byte answer begins at byte 55.

## 5. The download: what the image actually is

`02 b4 eb 1d 00 04 00 00` = operation 2, then `b4 eb 1d 00` = **1,960,884 bytes**, then `04 00 00 00`
= data set type 4. What followed on EP2 was 30,639 transfers: 30,638 of exactly 64 bytes and one of
52, which is precisely 1,960,884 bytes - no padding, no trailer. `reverse-engineering/tools/pcap_usb.py --ep 0x02
--out /tmp/opencode/write-stream.bin` writes those bytes, and the structure of the image is:

| offset | size | contents |
|---|---|---|
| 0 | 64 | the header: the version block the device had just reported (`05 02 10 03 01 00 2d 00 37 00`), then zeros, then three little-endian lengths at +46, +50 and +54 |
| 64 | 800 | the favourites block - byte-for-byte the same 800 bytes `03 02` had read out, all `FF` because this remote has no favourites |
| 864 | 9,264 | the channel icon index: 772 entries of 12 bytes |
| 10,128 | 1,950,756 | the icon bitmaps: 772 variable-length blocks, 1,108 to 3,090 bytes each |

64 + 800 + 9,264 + 1,950,756 = 1,960,884, exactly the announced length and exactly the sum of the
three lengths in the header. So a "download" is one whole data set - there is **no incremental
write** in this protocol, which is also why the operation takes 94 seconds and why an interruption
is a real problem rather than a lost byte (docs/09 §3).

The index entries are `[u32 id][u32 offset][u32 offset2]`, and comparing the index the remote sent
up at 20.0 s with the index the PC sent down at 44.5 s shows the edit exactly:

* **777 entries up, 772 down**, same ids in the same order, none added, five gone;
* the offsets are positions **inside this image**, and they were rebuilt: the first icon is at
  10,128 in the download (864 + 9,264) and was at 10,188 in the upload (800 + 64 + 9,324), so the
  60-byte difference is the five removed entries and everything after it shifts again when the
  removed icons' bitmaps are dropped;
* the last entry ends at 1,959,756, leaving 1,128 bytes of slack at the end of the icon area.

That is the whole story of the sync as far as the wire is concerned: **read the data set, change the
index in memory, write the data set back.** The remote is never asked to merge anything, and no
command in the capture addresses a single icon.

**Confirmed from the device on 2026-12-11.** A year of "the write path is one-way, we can never
prove what the remote made of it" ended when `--region 3` was read: 1,960,884 bytes came back,
`cmp`-identical to `write-stream.bin`, SHA-256 `bec6bd886192f53f…` on both sides. The favourites at
+64 equal region 2, the index at +864 equals region 6, and 40 of the first 40 index entries point at
offsets that fall inside the bitmap area with `end > start`. Everything in §5 above was inferred from
a capture of a write; all of it survived the comparison.

## 6. How fast it actually is, measured

`reverse-engineering/tools/pcap_usb.py --timing` produces this table; the numbers below are its output, not estimates.

| channel | packets | bytes | median spacing | longest gap |
|---|---|---|---|---|
| EP2 OUT (the download) | 30,639 | 1,960,884 | **2.08 ms** | 1,055 ms |
| EP82 IN (the two region reads) | 161 | 10,132 | **2.08 ms** | 344 ms |
| EP1 OUT (9 frames + 9 triggers) | 18 | 585 | 92.91 ms | - |
| EP1 IN (9 headers + 9 reports) | 18 | 612 | 128 ms | - |

Both bulk directions run at **one 64-byte packet every 2.08 ms**, in either direction, so about
**30 kB/s**. The download occupied the bus from 44.49 s to 138.35 s - 93.9 s - of which **28.9 s is
twenty-nine pauses of about one second** that come at exactly 1,023 packets (65,472 bytes) apart:
the vendor program writes in blocks and something in its loop costs a second per block. The device
itself answered every 64-byte packet long before the next one arrived, which is why the reader's
`read_round()` - drain the data pipe completely, look at the report pipe once per round - is what it
takes to reach that ceiling: the wait was in the host, not in the remote (docs/01 §6.1).

The command timings are the other useful half:

| from | to | measured |
|---|---|---|
| the frame | the trigger byte | 85 to 93 ms - the vendor's own two-step, not the device's |
| the trigger byte | the 4-byte length header | **10 to 85 ms** |
| the header | the 64-byte report | 32 to 64 ms |
| the report announcing a region | the first data packet on the other pipe | **6 ms** (20.0495 → 20.056) |
| the trigger, 95 s after a download | the header, the report | **1,062 ms**, then 184 ms |

Two things follow. A region read needs **one** command, and the data is already on its way 6 ms
after the answer: nothing has to be negotiated, polled or ACKed. And the remote is roughly **ten
times slower to answer for at least a minute and a half after a download** - 1.06 s instead of
0.02 s - which is the reason the reader waits after a transfer instead of firing the next command
into the same second (§6 of docs/01, and the reason a "quiet period" belongs in any script).

## 7. What the enumeration says

Thirty control URBs occupy the first 19.7 s of the capture - enumeration and configuration - and
then EP0 carries only four more requests in the remaining 120 s. Counting them is worth the trouble
because they are the whole of the vendor software's pipe management:

| SETUP | count | when |
|---|---|---|
| `02 01 00 00 81 00 00 00` | 9 | `CLEAR_FEATURE(ENDPOINT_HALT)`, **EP1 IN**, immediately before every command frame |
| `02 01 00 00 01 00 00 00` | 9 | same, **EP1 OUT**, in the same pairs |
| `02 01 00 00 82 00 00 00` | 1 | same, **EP2 IN** - at 44.48 s, 1 ms before the first byte of the download |
| `02 01 00 00 02 00 00 00` | 1 | same, **EP2 OUT**, directly after that one |

So: configuration is a one-time, complete act; no command, keep-alive or error ever goes over EP0;
and the only control traffic after enumeration is the interrupt pair cleared before each command and
the bulk pair cleared once, as part of starting a download. `WinUsbWrapper.dll` imports
`WinUsb_ResetPipe`/`AbortPipe` and no `ControlTransfer` (docs/09 §7), which is exactly this shape -
a pipe reset is the strongest thing the shipped program can do, and it has no way to reset the device.

Two things follow that this document did not say before:

* **the vendor never clears a pipe after a *read*.** The upload's 9,264 bytes end at 20.74 s and the
  next command at 20.97 s is preceded by the usual `0x81`/`0x01` pair only: a finished block needs no
  tidying, which is the same conclusion the remote forced on 2026-12-11 from the other side (an
  unfinished block is what needs tidying, and cannot be - docs/01 §6 rule 8).
* **`CLEAR_FEATURE` on the bulk IN pipe is a toggle reset, and the vendor reaches for it before
  writing, not after reading.** Measured on Linux on 2026-12-11 against a remote that had been left
  mid-transfer and was refusing to send: `dev.clear_halt(0x82)` returns without complaint and
  `GET_STATUS(ENDPOINT)` still says "not halted" before and after - the request is accepted by the
  host stack and changes nothing observable, and the very next read returned 0 bytes. A pipe clear
  is therefore not a recovery for a half-read block on this device, whatever it is for in the
  vendor's download sequence.

The descriptors are in the capture (as EP0 IN payloads, `reverse-engineering/tools/pcap_usb.py --ep 0x80 --hex`), and
the whole device is described in 46 bytes:

```
12 01 00 01 ff 00 00 10 71 04 67 20 00 01 00 00 00 01     device
09 02 2e 00 01 01 00 c0 01                                configuration
09 04 00 00 04 ff a0 b0 00                                interface 0, 4 endpoints
07 05 01 03 10 00 0a      07 05 81 03 10 00 0a             EP1 out/in  interrupt, 16 B, bInterval 10
07 05 02 02 40 00 0a      07 05 82 02 40 00 0a             EP2 out/in  bulk,      64 B
```

| field | value | what it means here |
|---|---|---|
| `bcdUSB` | `0x0100` | USB 1.10 - the remote is a **full-speed** device and never pretends otherwise, so 12 Mbit/s and one 64-byte packet per 1 ms frame per pipe is the ceiling |
| `idVendor:idProduct` | `0471:2067` | Philips; the pair is not in `usb.ids`, which is why the OS shows a nameless device |
| `bcdDevice` | `0x0100` | device version 1.00, the same number the firmware reports |
| class | `FF/00/00` at device level, `FF/A0/B0` on the interface | vendor-specific through and through: **not CDC**, despite two interrupt plus two bulk endpoints, and no driver can be guessed from it |
| `bMaxPacketSize0` | 16 | EP0 is a slow pipe; a 64-byte frame would need four control transfers, which is one more reason the command channel is EP1 |
| `bmAttributes` | `0xC0` | self-powered, **no** remote wakeup |
| `bMaxPower` | `0x01` = 2 mA | the remote asks the USB bus for essentially nothing: it runs on its own battery and uses the link only to talk |
| string indices | all 0 | no manufacturer, product or serial-number strings exist, so nothing identifies the device except its ids |

`bmAttributes 0xC0` with `bMaxPower 2 mA` together explain a behaviour the reader has to live
with: the link is a pure data channel and the remote does not care whether the PC is feeding it, so
pulling the cable mid-transfer really does happen and really does need the recovery mode of
docs/09 §3. And the endpoint table confirms the split this document is built on: the command pair
is interrupt with a 16-byte packet (which is why *any* packet under 16 bytes is a short packet and
therefore a trigger), and the data pair is bulk with a 64-byte packet, matching the report length
the remote announces.

## 8. What the capture does *not* show

* **No write of the firmware or of the user-settings region.** Only operation 2 with type 4 (the
  icon data set) appears. The other three download types the vendor's own code can send are in
  docs/09 §4; the capture proves nothing about them.
* **No recovery session.** The remote was never left in the state the manual calls "damaged", so
  `RecoverDevice`'s traffic is unknown.
* **No error behaviour either.** Every command in the file was answered, no pipe was reset, no
  transfer aborted and the device never re-enumerated - 61,747 records without one URB whose status
  is not success. So the capture documents the happy path only, and everything this project knows
  about the remote's protective behaviour (docs/01 §6: the resets, the stale-answer rule) still comes
  from having caused those states on purpose.
* **Nothing from the network.** The matching network capture
  (`reverse-engineering/resources/pcap/philips-network-capture.pcap`, 13,564 bytes) holds one DNS attempt -
  `update.homecontrol.philips.com`, NXDOMAIN - and otherwise Windows background noise, which is what
  established that the icon library is not downloaded: everything the sync sent had already been read
  out of the remote itself. See docs/03 for the registry key that names the dead update
  URL (`VersionInfoUrl = http://fakeVersionInfoUrl`).
