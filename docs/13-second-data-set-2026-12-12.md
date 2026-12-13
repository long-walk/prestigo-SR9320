# The second data set - 2026-12-12 evening

The backup `prestigo-backup-Secound_Device/` was taken after the vendor software had
written a new, larger data set into the remote: 13 device records and 7 activities.
The reader of 2026-12-12 showed 2 devices and no activities at all. This document is
what the new capture holds, why the reader missed it, and what is still open.

All offsets are reader coordinates (backup-file offset + 4), as in docs/07.

## A. What the new capture holds

| what | how many | where |
|---|---:|---|
| device records | 13 (12 used, 1 all-FF empty slot) | table at 105, 107 bytes each, ends 1,496 |
| the device-type record ("UST Proiektor") | 1 | 4 .. 105, name at 11 |
| activity slots | 7 used + 1 all-FF terminator | 390 bytes each from 2,145, ends 4,875 |
| favourite records | 4 (3 JVC TH-V70, 1 UPC Box) | 61,225 .. 61,741, irregular spacing |
| settings record | 1 | 16,706 - same offset, same layout as docs/11 |

The 12 devices: Receiver, UPC Box, Blu-Ray-Player, Navibot, Licht, HDMI, Licht 2,
T-R42, JVC TH-V70, TV 2, Projektor hw50es, PC 2 - plus the un-numbered type record.
The 7 activities: Fernsehen old, Radio hören, Internet Radio, KODI, DVD abspielen,
Zuhören, Fernsehen. (The type record is spelled "UST Proiektor" with an **i** in this
data set - that is what the vendor software wrote, not a reader artifact.)

## B. Device records: four header variants, one constant

Every record of the old data set began `30 00 01 00 02 00` - the literal
`PROFILE_HEADER` the reader searched for. The new data set writes four headers:

| header bytes | records |
|---|---|
| `30 00 01 00 02 00` | Navibot, Projektor hw50es, the empty slot |
| `30 00 00 00 02 00` | Receiver, UPC Box, Licht, HDMI, TV 2, PC 2 |
| `00 00 00 00 02 00` | Blu-Ray-Player, Licht 2, JVC TH-V70 |
| `00 00 01 00 02 00` | T-R42 |

What does not vary: **`00 02 00` at +3..+5**, and the field layout (slot byte +6,
references +7/+9/+11, name +13, tail +92/+94/+96/+105 - all as before). What the
first three bytes mean is not known; they are not a count, not a slot bit (the slots
run 0..12 across all four variants) and not the user-page bit either - Navibot is a
page the user made and carries `30 00 01`, while TV 2, also made by the user,
carries `30 00 00`.

The count byte at 4 still counts the table: 13 = 12 used + the empty slot.

**Reader fix:** `find_slot_table()` walks the table from the count byte (105, stride
107) and validates every record by `00 02 00` at +3..+5; `find_profiles()` uses it
and falls back to the literal search when the walk fails (the test simulator's data,
a remote that stores the table elsewhere). The all-FF empty slot passes the walk and
is still reported as empty.

The record in front of the table (the type record) was found by looking 220 bytes
back from the first literal header match. With the table grown to 13 records the
first `30 00 01` match sat at 426, the window stopped in front of the type record,
and the search returned a fragment of a neighbouring name - "Player" from
"Blu-Ray-Player" - as a device of its own. The search is now bounded by what is
really there (`buf[4:table]`).

## C. Activity slots: 390 bytes, fixed fields, UTF-8 names

docs/07 already measured that the activity area starts at 2,145 - the reader simply
never used that. The area is a row of **390-byte slots**; the vendor ends it with a
slot of ff (the 8th slot here is all ff, the byte after 4,871). Inside a slot:

```
+0    3 header bytes: a u16 id and a flag byte - the id follows a rename
+3    the name, NUL-terminated, UTF-8 ("Radio hören", "Zuhören")
+82   u16 device, u16 device, u16 library reference - the devices it works with
+88   u8 count, then count x (u16 dev, u16 key, u16 value)   the start macro
+239  u8 count, then count x (u16 dev, u16 key, u16 value)   the stop macro
```

Confirmed by the rename experiment inside this one backup: "Fernsehen" (old data set,
slot 0, header `01 01 dc`) became "Fernsehen old" in slot 0 with header `07 02 dc`,
and a new "Fernsehen" took slot 6 with header `00 01 dc` - the u16 id `0x01dc` of the
old activity is still there. The step format is the proven one (dev 0 = delay of
`value` ticks at 1/1024 s); the macro counts of "Fernsehen old" (1 and 13) match the
byte diff against the old backup exactly.

Three things the old format did not show:

* **Names are UTF-8** - "Radio hören", "Zuhören" (the old reader decoded latin1 and
  its name regex was ASCII-only, so these could never match). Device names are read
  as UTF-8 now too, with latin1 as the fallback.
* **A rename leaves the tail of the old name** after the NUL: "Radio hören" + "io"
  and "Zuhören" + "(allgemein)" - the vendor software writes the shorter name over
  the longer one without clearing. The name is the first string in the field.
* **One-device activities store the device id twice** (+82: Receiver/Receiver for
  "Radio hören", Licht 2/Licht 2 for "Zuhören"). The old scan required two different
  ids and reported nothing for these; the reader now shows the one device.

The third u16 (+86) behaves as docs/07 and the manual suggest - a library reference:
KODI's is 0x001d, the library type TV 2 is built from; "Fernsehen old" and "DVD
abspielen" carry 0x1025, the id of Projektor hw50es.

KODI, DVD abspielen and Zuhören have no macro steps in their slots (both count bytes
are 0) - what the remote does when it runs them is not in the slot.

**Reader fix:** `parse_activities()` scans the slots from 2,145, stops at the first
unused one, and reads name/assignment/macros from the fixed fields above. The old
`01 01 .` scan is kept as a fallback for data outside the slot area (the test
simulator builds such a window).

## D. Why a live reading stopped too early

`read_target()` returned `max(device table end, 2,600)` - the 2,600 measured on the
one-activity remote of 2026-12-11. The seven activities reach to 4,875, so a legacy
reading would have stopped in front of six of them. `activity_area_end()` now works
the area out from the data: the end is proven when one unused slot's name field is in
hand; until then the target is "at least as far as the next name", which keeps the
legacy read loop (which re-asks `read_target()` after every packet) reading. On this
data set a live reading grows 2,600 -> 2,960 -> ... -> 4,875 and stops; on the old
one-activity data set it still stops at the 2,600 floor, as before.

## E. Favourites: the slots are not on a 130-byte grid any more

docs/11 §A decoded the favourite table from the one record of 2026-12-11 ("Pro"):
a 130-byte slot at 61,092, `01` + device id + `fe ff` + name. The new capture stores
four favourites - **DRS 3, Swiss POP, Rodio 24** (JVC TH-V70, 0x0013) and
**ProSieben HD** (UPC Box, 0x111c) - at 61,225, 61,354, 61,612 and 61,741: 129,
258 and 129 bytes apart, not on the 130-byte grid, so the fixed-slot scan found
none of them and reported "none stored". `parse_favourites()` now checks every
offset of the area around the known table, keeping the strict checks (a device id that
exists, a printable name, zeros behind it).

Two suffixes occur behind the device id: `fe ff` (Swiss POP, Rodio 24 - as in the
"Pro" record) and small numbers (09 00 for DRS 3, 0a 00 for ProSieben HD). What the
number is, is not known.

At 61,097 sits a fifth record that does not fit: `06` + device id 0x0013 + `08 00` +
"DRS Virus". The marker `06` occurs nowhere in any earlier backup and the record is
not reported - the `01` marker is the one proven by experiment.

## F. What is still open

* **The +96 field.** docs/11 §B proved it counted the favourites of 2026-12-11
  (0 -> 1 -> 0 with "Pro"). In the new data set it holds 1,281 (UPC Box) and 5
  (JVC TH-V70) while the stored favourites are 1 and 3 - so the field does not count
  favourites in a vendor-rewritten data set. What it counts is not known; the reader
  shows it as stored and the `--comment` note says so.
* **The `06`-marked "DRS Virus" record** (E above).
* **The activity header u16 id** (476, 732, 986, 1241, 1988, 2245, 32962 in this
  capture; 476 in the old one for "Fernsehen"). It follows the activity, not the
  slot - but what it addresses is not known.
* **The first three bytes of a device record** (B above).
* **Activities without steps** (C above): KODI, DVD abspielen and Zuhören store no
  macro steps in their slots.

## G. How to reproduce

`prestigo-backup-Secound_Device/` is a `--backup-all` capture: the regions as raw
files plus a manifest. To run the reader over the stored window without the remote,
wrap `user_data_0.bin` in the export format `--from` expects - the four bytes
`00 00 04 00` in front of the payload, base64-encoded, together with the manifest's
self-description record - and point `--from` at the result; `--info` and `--show`
then work on exactly what the remote was asked for.

The simulator suite (`tools/test_reader_timing.py`, 14 tests) still passes: its fake
remote packs the records at a 104-byte stride without the `00 02 00` constant, so the
table walk fails validation there and the proven fallbacks run - which is exactly the
path the new code keeps for foreign data.

## H. The headerless transfer that stopped the reader - fixed the same evening

The first live `--info` run after the fix above crashed inside the parser
(`struct.error: not enough data to unpack 2 bytes at offset -1`). The reading before
it said `read 262,144 bytes` and warned that it had stopped before the end of the
block: the remote had delivered the window payload **without the 4-byte frame header** -
the headerless case measured the same day on region 6 (see the comment in
`read_framed()`).

Two things went wrong with such a transfer, and the test suite could see neither:

* The sink takes the payload bytes that rode in the header's packet **before** the head
  itself, so the buffer came out rotated - `[payload[4:64]][payload[0:4]][payload[64:]]`.
  The returned payload was repaired by prepending the head; the sink - which is what
  `--info`/`--show` parse - was not, and the parser walked into the rotated head.
* A headerless transfer carries no length bytes at all, so even in the right order the
  buffer would lack the `00 00 04 00` in front, and the reader's coordinates (find
  (WINDOW_HEADER), the count byte at 4, the table at 105) would not hold.

The headerless test compared only the returned payload with the expected bytes - both
were correct - so a rotated sink passed unnoticed. Fixed: `read_framed()` now tracks
where each frame's bytes start in the sink, puts the head back in front when payload
rode in its packet, and gives a headerless transfer the length header a framed one would
have carried, synthesized from the report's total (`u32(announced)`). The parser no
longer crashes on a malformed head - its `header_values` go through the bounds-checked
helper. The test checks the sink as well: `[u32 announced][payload]`, in wire order.

The same run also showed the remote reporting a stored data set of 1,960,884 bytes - the
2026-12-10 sync size from docs/07 - where the capture of 19:01 that evening reported
1,885,938. Whether the remote was re-synced or a second remote was plugged in is not
known; the fix does not depend on it.