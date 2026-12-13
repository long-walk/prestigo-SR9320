# Memory map of the readable window - 262,148 bytes

Generated 2026-12-11 10:43 from `reverse-engineering/backup/2026-12-08/deep.pdeep-1.bin` (SHA-256 `cec678fbcba85f011960c20d3d6e9fa4…`)

Differential basis: compared against `reverse-engineering/backup/2026-12-07/prestigo-8mib.bin` - 36 area(s) differ, so regions marked *changed* are where the owner's edits were written.

Regenerate with:

```bash
.venv/bin/python reverse-engineering/tools/memory_map.py reverse-engineering/backup/2026-12-08/deep.pdeep-1.bin --width 262148 \
    --compare reverse-engineering/backup/2026-12-07/prestigo-8mib.bin \
    --markdown docs/07-memory-map.md --json reverse-engineering/backup/<today>/memory-map.json
```

**What this is.** Everything the remote will hand over for **region 0**: the `03 00`
stream, from its 4-byte length header to the last byte it sends before falling silent.
It is *not* an address map of the 8 MiB flash chip: nothing here says where these bytes
live, and the stream ends by itself at them (`reverse-engineering/tools/past_the_window.py`, 2026-12-09:
262,148 bytes, then silence).

**What changed on 2026-12-11.** This window used to be the whole story: operations above
`0x03` do not exist (`04 00`…`07 00` reset the remote - still true,
`reverse-engineering/tools/probe_record.py`), the frame arguments select nothing (**not** true), and so 7.75
MiB of the chip had no known way to be read (**no longer** true). Byte 1 of the frame is a
**region**, and the remote has more than one: `03 02` is an 800-byte favourites block and
`03 06` a 9,324-byte icon index, both measured on the wire, and three more regions that
Philips' own code builds read commands for (`03 01`, `03 04`, `03 05`) have never been
asked of a remote. Ask with `--regions`, read one with `--region N --out file.bin`;
docs/01 §4 and docs/09 §4 say what is known. None of this makes writing acceptable - see
docs/06 §D for why not.

Addresses below are offsets in our `.bin`
captures; the first four bytes are the length header the device sends, so the device's
own numbering starts four bytes later.

**Confidence.** *proven* = a differential or a rule that holds for every device; 
*indicated* = matches a structural rule, meaning not confirmed; *mirror* = a measured
second copy of another region; *unknown* = data we cannot explain.

## The map

| from | to | bytes | what is there | changed since the older reading | confidence |
|---:|---:|---:|---|---:|---|
| 0 | 4 | 4 | payload length header `00 00 04 00` | - | proven |
| 4 | 5 | 1 | device record count (6) | 1 | proven |
| 5 | 105 | 100 | device-type descriptor + name 'UST Projektor' | - | indicated |
| 105 | 2,145 | 2,040 | device records, 107 bytes each (5 numbered slots present) - area reserved up to 2,145, which is room for 19 slots; a record of all FF marks the next free slot | 107 | proven |
| 2,145 | 2,545 | 400 | activity records: name, device assignment, start/stop macros (Fernsehen) - the area is a row of 390-byte slots from 2,145, ended by a slot of ff; slot layout and the seven-activity capture: docs/13 | - | proven |
| 9,946 | 9,997 | 51 | table with one row per stored device (the rows carry the device type ids: Receiver, UPC Box) | - | proven |
| 16,839 | 16,867 | 28 | populated data - unexplained | - | unknown |
| 17,010 | 17,034 | 24 | changed between the two readings - structure unknown | 24 | proven |
| 20,136 | 20,226 | 90 | IR code records (signal header `c2 02 0f`, end marker `7c 03`) | - | indicated |
| 20,227 | 20,248 | 21 | changed between the two readings - structure unknown | 21 | proven |
| 61,080 | 61,097 | 17 | changed between the two readings - structure unknown | 15 | proven |
| 74,799 | 75,488 | 689 | button table of 'UST Projektor': 53 rows x 13 bytes | - | proven |
| 75,735 | 76,255 | 520 | button table of 'Receiver': 40 rows x 13 bytes | - | proven |
| 76,671 | 76,996 | 325 | button table of 'UPC Box': 25 rows x 13 bytes | - | proven |
| 77,607 | 77,958 | 351 | button table of 'Licht': 27 rows x 13 bytes | - | proven |
| 78,543 | 78,946 | 403 | button table of 'PC': 31 rows x 13 bytes | - | proven |
| 79,479 | 80,168 | 689 | button table of 'TV 2': 53 rows x 13 bytes | 689 | proven |
| 93,519 | 93,603 | 84 | table with one row per stored device (the rows carry the device type ids: UST Projektor, Receiver, UPC Box, Licht, PC, TV 2) | 14 | proven |
| 112,642 | 112,669 | 27 | IR bank header (copy 1): 2-byte field 0x656d, signature b3 77 25 c2 ff 3f, counters 09 b2 08 4b | 10 | proven |
| 112,669 | 131,076 | 18,407 | IR signal bank, first copy - timer samples of the stored codes (other copy at 243,714) | 128 | proven |
| 131,076 | 131,225 | 149 | populated data - unexplained | - | unknown |
| 131,226 | 131,277 | 51 | populated data - unexplained | - | unknown |
| 131,278 | 131,511 | 233 | populated data - unexplained | - | unknown |
| 131,512 | 131,580 | 68 | populated data - unexplained | - | unknown |
| 131,581 | 131,847 | 266 | populated data - unexplained | - | unknown |
| 136,076 | 136,903 | 827 | IR code data (entropy 7.8 bits per byte) | - | indicated |
| 141,076 | 141,530 | 454 | IR code data (entropy 7.5 bits per byte) | - | indicated |
| 146,092 | 146,513 | 421 | IR code data (entropy 7.5 bits per byte) | - | indicated |
| 151,077 | 151,333 | 256 | unstructured data (entropy 7.2 bits per byte) | - | indicated |
| 156,076 | 156,847 | 771 | IR code data (entropy 7.7 bits per byte) | 771 | proven |
| 243,714 | 243,741 | 27 | IR bank header (copy 2): 2-byte field 0x73dc, signature b3 77 25 c2 ff 3f, counters 09 b2 08 4b | 10 | proven |
| 243,741 | 262,148 | 18,407 | IR signal bank, second copy - timer samples of the stored codes | 7,379 | proven |

## What each region is built of

* **0 – 4** — payload length header `00 00 04 00`
  *evidence:* always 262144 = the length of the record
* **4 – 5** — device record count (6)
  *evidence:* 05 before the owner created a device, 06 after - it counts the records below
* **5 – 105** — device-type descriptor + name 'UST Projektor'
  *evidence:* the same u16 triple as the user-created TV 2 record (0x001d, 0x0990, 0x3b36): the library page the user's pages are made from
* **105 – 2,145** — device records, 107 bytes each (5 numbered slots present) - area reserved up to 2,145, which is room for 19 slots; a record of all FF marks the next free slot
  *evidence:* the record for the new device appeared here when the owner created it, and its 'buttons' field equals the row count of its button table for all 6 devices; records: slot None 'UST Projektor' (53 buttons), slot 0 'Receiver' (40 buttons), slot 1 'UPC Box' (25 buttons), slot 2 'Licht' (27 buttons), slot 3 'PC' (31 buttons), slot 4 'TV 2' (53 buttons)
* **2,145 – 2,545** — activity records: name, device assignment, start/stop macros (Fernsehen)
  *evidence:* macros decoded to 4 and 7 steps for 'Fernsehen', exactly what the remote's screen shows; step = 6 bytes (device, key, value), device 0 is a delay in 1/1024 s ticks
* **9,946 – 9,997** — table with one row per stored device (the rows carry the device type ids: Receiver, UPC Box)
  *evidence:* u16 values equal to the type ids of the stored devices, one group per device; a row for TV 2 was added here when that device was created
* **16,839 – 16,867** — populated data - unexplained
  *evidence:* first bytes 04 00 1a 25 6d 01 07 00 04 00 1a 25 6c 01 07 00 04 00 1a 25 d1 00 07 00; entropy 2.8
* **17,010 – 17,034** — changed between the two readings - structure unknown
  *evidence:* 24 of these 24 bytes differ from the older reading, so the owner's change was written here; first bytes 04 00 1a 25 6d 01 07 00 04 00 1a 25 6c 01 07 00 04 00 1a 25 d1 00 07 00; CHANGED between the two readings (24 bytes)
* **20,136 – 20,226** — IR code records (signal header `c2 02 0f`, end marker `7c 03`)
  *evidence:* a 21-byte record of this shape appeared right after the existing ones when the owner re-recorded a button
* **20,227 – 20,248** — changed between the two readings - structure unknown
  *evidence:* 21 of these 21 bytes differ from the older reading, so the owner's change was written here; first bytes 02 0f 6a 02 8b c5 20 40 3f 4f af 1c 86 f3 f3 f4 0a 84 e1 7c 03 ff ff ff; CHANGED between the two readings (21 bytes)
* **61,080 – 61,097** — changed between the two readings - structure unknown
  *evidence:* 15 of these 17 bytes differ from the older reading, so the owner's change was written here; first bytes 5b 00 15 00 23 00 37 00 00 00 22 00 03 00 71 00 00 ff ff ff ff ff ff ff; CHANGED between the two readings (15 bytes)
* **74,799 – 75,488** — button table of 'UST Projektor': 53 rows x 13 bytes
  *evidence:* row = u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 zero; TV 2's table arrived complete when the device was created
* **75,735 – 76,255** — button table of 'Receiver': 40 rows x 13 bytes
  *evidence:* row = u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 zero; TV 2's table arrived complete when the device was created
* **76,671 – 76,996** — button table of 'UPC Box': 25 rows x 13 bytes
  *evidence:* row = u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 zero; TV 2's table arrived complete when the device was created
* **77,607 – 77,958** — button table of 'Licht': 27 rows x 13 bytes
  *evidence:* row = u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 zero; TV 2's table arrived complete when the device was created
* **78,543 – 78,946** — button table of 'PC': 31 rows x 13 bytes
  *evidence:* row = u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 zero; TV 2's table arrived complete when the device was created
* **79,479 – 80,168** — button table of 'TV 2': 53 rows x 13 bytes
  *evidence:* row = u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 zero; TV 2's table arrived complete when the device was created
* **93,519 – 93,603** — table with one row per stored device (the rows carry the device type ids: UST Projektor, Receiver, UPC Box, Licht, PC, TV 2)
  *evidence:* u16 values equal to the type ids of the stored devices, one group per device; a row for TV 2 was added here when that device was created
* **112,642 – 112,669** — IR bank header (copy 1): 2-byte field 0x656d, signature b3 77 25 c2 ff 3f, counters 09 b2 08 4b
  *evidence:* the 2-byte field is different in each copy (a checksum or a serial number), and the first byte of the signature changed between the 2026-12-07 and the 2026-12-08 reading; CHANGED between the two readings (10 bytes)
* **112,669 – 131,076** — IR signal bank, first copy - timer samples of the stored codes (other copy at 243,714)
  *evidence:* 99.99 % of these bytes are identical in both copies **in this reading** (100.000 % on 2026-12-08, 66.67 % on 2026-12-07). The second copy can lag behind, so a backup has to keep both. The copy at 243,714 is cut short by the window's end, so the last 18,434 bytes from 131,076 on have no counterpart inside the window - the area continues beyond the 256 KiB this record returns.; CHANGED between the two readings (128 bytes)
* **131,076 – 131,225** — populated data - unexplained
  *evidence:* first bytes 01 03 85 68 81 05 c1 4d 4c 9b 75 1c 07 f0 ef f7 f7 7f 1e aa 16 5c 47 fb; entropy 6.6
* **131,226 – 131,277** — populated data - unexplained
  *evidence:* first bytes 0d 61 2f c4 ad 2d 44 b7 78 89 70 9f 47 4b 12 a1 57 e0 1e c5 fe 31 68 e3; entropy 5.3
* **131,278 – 131,511** — populated data - unexplained
  *evidence:* first bytes bd 8b c4 15 24 f3 88 e4 d9 9f 97 f6 bc f2 e4 35 6f 5e ef ce 37 a8 1c fc; entropy 7.0
* **131,512 – 131,580** — populated data - unexplained
  *evidence:* first bytes 3d 2c 3f a0 f9 11 4e 3c 62 f7 5f b8 ba 87 17 f6 68 3c c0 91 9f e1 f9 09; entropy 5.7
* **131,581 – 131,847** — populated data - unexplained
  *evidence:* first bytes be 83 5f ef f0 9f 15 f4 af d0 be 22 a9 15 65 4c df 30 99 d2 68 4d 33 99; entropy 7.2
* **136,076 – 136,903** — IR code data (entropy 7.8 bits per byte)
  *evidence:* high-entropy block: stored signals, not tables
* **141,076 – 141,530** — IR code data (entropy 7.5 bits per byte)
  *evidence:* high-entropy block: stored signals, not tables
* **146,092 – 146,513** — IR code data (entropy 7.5 bits per byte)
  *evidence:* high-entropy block: stored signals, not tables
* **151,077 – 151,333** — unstructured data (entropy 7.2 bits per byte)
  *evidence:* not tables, not periodic samples; first bytes 00 85 68 81 0d ce bb 2f 03 71 00 c0 f1 ef af ed
* **156,076 – 156,847** — IR code data (entropy 7.7 bits per byte)
  *evidence:* high-entropy block: stored signals, not tables; CHANGED between the two readings (771 bytes)
* **243,714 – 243,741** — IR bank header (copy 2): 2-byte field 0x73dc, signature b3 77 25 c2 ff 3f, counters 09 b2 08 4b
  *evidence:* the 2-byte field is different in each copy (a checksum or a serial number), and the first byte of the signature changed between the 2026-12-07 and the 2026-12-08 reading; CHANGED between the two readings (10 bytes)
* **243,741 – 262,148** — IR signal bank, second copy - timer samples of the stored codes
  *evidence:* 0.00 % of these bytes are identical in both copies **in this reading** (100.000 % on 2026-12-08, 66.67 % on 2026-12-07). The second copy can lag behind, so a backup has to keep both.; CHANGED between the two readings (7,379 bytes)

## Every byte accounted for

The window as a whole, in order. `labelled` = inside one of the regions above;
everything else is stated as it is: erased, zero-filled, or data we cannot explain.

| from | to | bytes | state | what it holds |
|---:|---:|---:|---|---|
| 0 | 2,545 | 2,545 | labelled | payload length header `00 00 04 00`; device record count (6); device-type descriptor + name 'UST Projektor'... |
| 2,545 | 9,946 | 7,401 | erased | - |
| 9,946 | 9,997 | 51 | labelled | table with one row per stored device (the rows carry the device type ids: Receiver, UPC Box) |
| 9,997 | 16,839 | 6,842 | sparse (50 bytes set, no structure found) | - |
| 16,839 | 16,867 | 28 | labelled | populated data - unexplained |
| 16,867 | 17,010 | 143 | sparse (7 bytes set, no structure found) | - |
| 17,010 | 17,034 | 24 | labelled | changed between the two readings - structure unknown |
| 17,034 | 20,136 | 3,102 | erased | - |
| 20,136 | 20,226 | 90 | labelled | IR code records (signal header `c2 02 0f`, end marker `7c 03`) |
| 20,226 | 20,227 | 1 | erased | - |
| 20,227 | 20,248 | 21 | labelled | changed between the two readings - structure unknown |
| 20,248 | 61,080 | 40,832 | erased | - |
| 61,080 | 61,097 | 17 | labelled | changed between the two readings - structure unknown |
| 61,097 | 74,799 | 13,702 | sparse (2 bytes set, no structure found) | - |
| 74,799 | 75,488 | 689 | labelled | button table of 'UST Projektor': 53 rows x 13 bytes |
| 75,488 | 75,735 | 247 | erased | - |
| 75,735 | 76,255 | 520 | labelled | button table of 'Receiver': 40 rows x 13 bytes |
| 76,255 | 76,671 | 416 | erased | - |
| 76,671 | 76,996 | 325 | labelled | button table of 'UPC Box': 25 rows x 13 bytes |
| 76,996 | 77,607 | 611 | erased | - |
| 77,607 | 77,958 | 351 | labelled | button table of 'Licht': 27 rows x 13 bytes |
| 77,958 | 78,543 | 585 | erased | - |
| 78,543 | 78,946 | 403 | labelled | button table of 'PC': 31 rows x 13 bytes |
| 78,946 | 79,479 | 533 | erased | - |
| 79,479 | 80,168 | 689 | labelled | button table of 'TV 2': 53 rows x 13 bytes |
| 80,168 | 93,519 | 13,351 | erased | - |
| 93,519 | 93,603 | 84 | labelled | table with one row per stored device (the rows carry the device type ids: UST Projektor, Receiver, UPC Box,... |
| 93,603 | 112,642 | 19,039 | sparse (16 bytes set, no structure found) | - |
| 112,642 | 131,225 | 18,583 | labelled | IR bank header (copy 1): 2-byte field 0x656d, signature b3 77 25 c2 ff 3f, counters 09 b2 08 4b; IR signal ... |
| 131,225 | 131,226 | 1 | erased | - |
| 131,226 | 131,277 | 51 | labelled | populated data - unexplained |
| 131,277 | 131,278 | 1 | erased | - |
| 131,278 | 131,511 | 233 | labelled | populated data - unexplained |
| 131,511 | 131,512 | 1 | erased | - |
| 131,512 | 131,580 | 68 | labelled | populated data - unexplained |
| 131,580 | 131,581 | 1 | erased | - |
| 131,581 | 131,847 | 266 | labelled | populated data - unexplained |
| 131,847 | 136,076 | 4,229 | erased | - |
| 136,076 | 136,903 | 827 | labelled | IR code data (entropy 7.8 bits per byte) |
| 136,903 | 141,076 | 4,173 | sparse (7 bytes set, no structure found) | - |
| 141,076 | 141,530 | 454 | labelled | IR code data (entropy 7.5 bits per byte) |
| 141,530 | 146,092 | 4,562 | sparse (15 bytes set, no structure found) | - |
| 146,092 | 146,513 | 421 | labelled | IR code data (entropy 7.5 bits per byte) |
| 146,513 | 151,077 | 4,564 | sparse (5 bytes set, no structure found) | - |
| 151,077 | 151,333 | 256 | labelled | unstructured data (entropy 7.2 bits per byte) |
| 151,333 | 156,076 | 4,743 | erased | - |
| 156,076 | 156,847 | 771 | labelled | IR code data (entropy 7.7 bits per byte) |
| 156,847 | 243,714 | 86,867 | erased | - |
| 243,714 | 262,148 | 18,434 | labelled | IR bank header (copy 2): 2-byte field 0x73dc, signature b3 77 25 c2 ff 3f, counters 09 b2 08 4b; IR signal ... |

## How much is understood

| | bytes |
|---|---:|
| window | 262,148 |
| erased (`FF`) | 218,028 |
| populated | 44,120 |
| populated, inside a labelled region | 44,018 |
| populated, in a region marked **unknown** | 795 |
| populated, **not covered by any region at all** | 102 |

Populated bytes per confidence class: indicated 2,142, proven 41,081, unknown 795

## Devices and activities found

| slot | name | type id | buttons | code set | key map | record at | button table at |
|---:|---|---|---:|---|---|---:|---:|
| - | UST Projektor | 0x001d | 53 | 0x0990 | 0x3b36 | 4 | 74,799 |
| 1 | Receiver | 0x0007 | 40 | 0x06bc | 0x251a | 105 | 75,735 |
| 2 | UPC Box | 0x011c | 25 | 0x0c2e | 0x060e | 212 | 76,671 |
| 3 | Licht | 0x1007 | 27 | 0x06bc | 0x26a1 | 319 | 77,607 |
| 4 | PC | 0x0018 | 31 | 0x0722 | 0x0419 | 426 | 78,543 |
| 5 | TV 2 | 0x101d | 53 | 0x0990 | 0x3b36 | 533 | 79,479 |

Activities named: Fernsehen

## What is not in this window

* The general settings the manual shows - language (8 choices), screen brightness,
  backlight time, key backlight, key sound. No language name occurs anywhere in the
  window (searched latin-1 and UTF-16) and none of those values occurs as byte or u16
  pair. They live in memory this record does not expose.
* The button names (key number to word): they come from Philips' `device_library.bin`,
  which is not part of the installer, so the remote does not hold them as text.
* The remote's program code and everything outside the regions the remote hands over. How 
  much that is now depends on the answer to a new question: `--regions` asks the remote for
  the size of each area, and `--region N --out file.bin` reads one. Regions 2 and 6 are
  known (800 and 9,324 bytes), regions 1, 4 and 5 are built by Philips' own code and have
  never been asked (`docs/09` §4).

## How much room there is

The manual (chapter 1) promises **20 devices, 20 activities and 100 favorites**. The
data agrees on the devices:

* the reserved device area runs from 105 to 2,144: **19 slots of 107 bytes**, and in front of it the 105-byte type record - 19 + 1 = 20 records, the number the manual gives;
* a used slot holds a record, the next free slot is present as an all-FF record (slot 6
  here), and beyond that the area is erased;
* activities start immediately at 2,145, so the activity table shares the same leading
  block; the 100 favorites were not found in this window at all. There is now a place to
  look: the vendor's own code names region 2 - 800 bytes, all `FF` here because this remote
  has no favourites - `raw_UploadRawFavorites`. Read `--region 2` on a remote that does have
  favourites and the question is answered. `docs/09` §4. (2026-12-12 evening: the activity
  area was found to be a row of 390-byte slots, and favourites to sit in region 0 on an
  irregular grid - docs/13.)

**The size of what is stored is reported by the remote itself**, in the self-description
record (byte `0x2A`; see docs/01 §9, where the vendor capture proves what the number is):

| reading | what it reported |
|---|---:|
| 2026-12-05 | 1,991,086 bytes |
| 2026-12-07 | 1,990,830 bytes |
| 2026-12-08 (after the owner changed the remote) | 1,965,010 bytes |
| 2026-12-10 (after the vendor software had synced it) | **1,960,884 bytes** |

**This is not free space**, and an older version of this file used it as if it were. The
capture settles it: the field read 1,975,752 before a sync and 1,960,884 ninety seconds
later, which is byte for byte the length of the image that was written down. It is **the
size of the data set** - what Philips' software would upload - and the same 1,960,884 is
what this program has since read back from the remote over USB.

Note what that does to the arithmetic above, because it is the kind of inference that was
wrong here before: between 2026-12-07 and 2026-12-08 the number went **down** by 25,820
while this window gained 2,185 newly filled bytes. As free space that read as "a device with
53 buttons and a re-recorded button cost 25 KB"; as a size it says the opposite direction -
something the data set holds got *smaller* that same day (the owner's changes included
removals), and the window's own gain is a separate matter. Both readings cannot be right,
and the capture says which one to keep.

The consequence for the practical question is worth stating plainly: **no number read so far
says how much room is left.** What `--changes` can still do is show what an edit moved in
this window, and what the reported size did - one clean experiment (change exactly one
thing, read before and after) turns that into a real figure again.

What the window does show about the cost of one particular change:

| operation | evidence in the window | bytes (flash) |
|---|---|---|
| create a device with 53 buttons | record 107 + button table 689 + rows in three tables ~80, and the code area gained a block per button | **~25,000** - the page's codes are copied for the new device (53 × ~490 bytes ≈ 26 KB, which matches the measured total) |
| re-record one button | a 21-byte code record at 20,227, a 771-byte signal block at 156,076, signal samples rewritten at 115–118 K | **~1,000–2,000** (inferred, not yet measured on its own) |

So the window gained a block per button when a 53-button device was created, which is worth about 25 KB of IR code data - but treat that as an observation about where the bytes went, not as a price list: the 25,820-byte figure it was fitted to is the size of the data set (see above), not a consumption of space, and the direction of its movement does not match the window's.

**There is no capacity figure, and there was never one.** The sentence that used to close this section divided 1.9 MB by an assumed free-space number and offered "roughly 75 more devices"; the number it divided was not free space, so the answer was not an answer. What a measurement does give: `--backup before.json`, change exactly one thing on the remote, `--changes before.json`. It prints the changed areas here and the movement of the reported size, and after two or three of those the pattern is yours rather than ours. A learned code (as opposed to a library code) costs more again - the remote has to store the measured signal, not a pointer to it.
