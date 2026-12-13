# What creating a device and re-recording one button writes - 2026-12-12

The owner created a new device, **MiniDisc** (slot 6), and re-recorded its **Play** button
with a learned IR code, then read everything with `--backup-all` into
`reverse-engineering/backup/prestigo-backup-MiniDisk/`. Diffed against the previous backup
(`prestigo-backup-sound_volume_from_50precentage_to_75precentage/`,
`reverse-engineering/tools/diff_backup.py`): **1,209 bytes in 24 areas, all in region 0** - regions 1, 2, 3, 5, 6
byte-identical again. Coordinates are file offsets (payload only; the reader's reading and
docs/07's capture coordinates are +4).

## The device record - slot 6, file 636

Byte 0 of the window went `06 -> 07`: the device count. The old, empty slot-6 record was
filled in place - its marker `30 00 01 00 02 00 05` stayed, everything from +7 on is new:

```
17 00 | b8 05 | fb 16 | "MiniDisc" 00 ...            the three references and the name
... zeros ...
+92: 18 00 = 24 keys      +94: b0 01 = 432 (table entry)
+96: 00 (favourites)      +105: d0 bd = 0xbdd0 (IR pointer)
```

Note the type id **0x0017 carries no 0x1000 bit** - unlike Licht (0x1007) and TV 2 (0x101d),
which are pages the owner created. MiniDisc is a **library device type assigned to a slot**,
and that is why `--show` cannot compare it against a default page: there is no reference to
one. The re-recorded button is therefore not findable by comparison - see the marks below.

## The button table and the mark bytes - file 80,411

24 rows of 13 bytes, written right after TV 2's table (which ends at 80,167):

```
u16 type id (0x0017) | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 mark bytes
```

**Row 7 - key 0x0007, entry 0x0023, code 0x00ea - carries the mark `03 00 01`.** It is the
only row in any of the seven tables that does not end `00 00 00` (checked across all ten
backups on disk). One button was re-recorded, one row is marked: **key 0x0007 is Play**
(*indicated* - the attribution comes from the experiment, not from a name the remote stores;
the button names are not in the data, docs/07).

What the marks mean is *unknown*, with one reading suggested by the data: the learned-code
record area (below) gained a fourth record, and `03` is that record's index (0-based). If
that holds, a marked row points at its learned signal by index - one data point, not proven.
What the tool does with this now: `--show` lists marked keys by default (entry, code and the
mark bytes in hex), `-v` shows them inside the full table, and `--changes` compares the marks
between two backups, so a re-recording that changes nothing else is still caught.

## What the re-recording wrote

1. **A 75-byte signal record at 20,245**, appended to the learned-code record area that
   docs/07 maps at file 20,132..20,226. The area now holds four records:

   | at | header | length | ends | what |
   |---:|---|---:|---|---|
   | 20,132 | `02 0f 6c 04` | 34 B | `7c 03` | older, unreferenced by any current row |
   | 20,166 | `c2 02 0f 6c 08` | 56 B | `00 df` | older, unreferenced |
   | 20,223 | `02 0f 6a 02` | 21 B | `7c 03` | the 12-08 re-recording - docs/07's "21-byte code record at 20,227 (capture)", byte size confirmed |
   | 20,245 | `02 0f 6c 09` | 75 B | `00 df` | **this experiment's Play code** |

   The two `00 df` records share a payload shape (`8b 00 06 0a ... 3f 7f ... 00 bf/b9 ...`),
   the two `7c 03` records another - two record families. The record format itself is not
   decoded (*unknown*); see the second experiment below for what five recordings of one code
   show. Records A, B and C are in every backup on disk, back to 2026-12-12 13:55 - the
   re-recordings of 12-08 and earlier that are still stored.

2. **The mark on the row** (`03 00 01` on key 0x0007 - the only marked row in the reading).

3. **Two entries in the u16 table below the favourite slots** (61,072): the pair `(113, 76)`
   - the new record's offset from the area's first record and its length - and the tail pair
   `(3, 113) -> (4, 190)`, the record count and the area's total size. The whole table is now
   decoded; see the second experiment.

That is all a re-recording writes on its own - the second experiment below shows this on four
re-recordings without a page creation. The sample block and the cell movement of this backup
belong to the page creation, not to the re-recording (the first reading of this experiment
said otherwise; the second experiment corrected it):

## What creating the page wrote

* **A 446-byte sample block at 161,072** - `[u16 444][444 bytes of high-entropy data]`.
  The 12-08 experiment's block sits at 156,072 with the same shape: `[u16 769][769 bytes]`
  (771 total - the "771-byte signal block" docs/07 measured). Two creations, two blocks, one
  format: **the first u16 is the length of what follows** (*proven on two records*). The bytes
  inside are not decoded (*unknown* - not zlib/lzma/bz2 at any offset, no image magic, and
  they do not contain the learned record's bytes). The four re-recordings of the second
  experiment wrote no such block, so it belongs to the page creation. What it is remains
  *unknown*.
* **Both copies of the IR bank moved** - header u16 at 112,638 (`6e 4d -> 8e 58`) and, for
  the first time, the copy-2 header at 243,710 as well: copy 2 caught up. All six
  480-spaced texture cells changed in copy 1 *and* in copy 2 (the six spots of docs/11 §D,
  back to their original textures this time). The four re-recordings of the second experiment
  moved neither the cells nor copy 2, so these follow the page creation (and, per docs/11,
  the language and the key lighting - what the cells hold is still *unknown*).

* **The per-device table at file 93,515** - docs/07 had "one row per stored device", 84 bytes
  for six. Now 98 bytes for seven: **14 bytes per row**, device id at +0 of every row
  (0x001d, 0x0007, 0x011c, 0x1007, 0x0018, 0x101d, 0x0017), then `02 00 18 00 04 00 01 00`
  constant in every row, then one varying u16 (UST 0x001d, Receiver 0x0010, UPC 0x0001,
  Licht 0x0003, PC 0x0007, TV 2 0x001d, MiniDisc 0x0000) and `04 00`. The varying field is
  *unknown*.
* **The 17,000 directory area** (docs/07: "changed between readings - structure unknown")
  gained: `17 00` alone at 17,054, and three 8-byte entries at 17,176 -
  `[09][0x251a][0x016d][07]`, `[09][0x251a][0x016c][07]`, `[09][0x251a][0x00d1][07]` -
  which are the three entries already at 17,006 (`[04][0x251a][same values][07]`) with the
  first u16 changed from 4 to 9. *Unknown* - the area has been accumulating unexplained
  entries through every device experiment.
* **The u16 table in front of the favourite slots** (61,072, docs/07 "structure unknown")
  gained the pair `(113, 76)` at its head and its tail pair moved `(3, 113) -> (4, 190)`.
  This table is the **learned-record directory** - decoded in the second experiment below -
  and it moved with the re-recording, not with the device.

## The second experiment: four more re-recordings of the same code

`prestigo-backup-MiniDisk_2/`: the owner re-recorded four more buttons (keys 0x0005, 0x0006,
0x0008, 0x000a) with the same code as Play, learned over the air. Diffed against the previous
MiniDisk backup: **312 bytes in 4 areas, all in region 0** - and the attribution is now clean,
because only a re-recording happened:

* the four key rows changed **only in their mark bytes** - entry and code stayed exactly as
  they were on the fresh page (`00 00 00 -> 04 00 01`, `05 00 01`, `06 00 01`, `07 00 01`).
  A re-recording does not touch the row's other fields; the mark is the whole reference.
* four new records at 20,322..20,607 (76, 77, 76 and 54 bytes), the area now holding eight.
* the learned-record directory below the favourite slots grew by four pairs.
* the IR-bank header u16 at 112,638 moved again - but **the texture cells did not move and
  copy 2 did not change**: those follow the page creation, not the re-recording.

### The mark is the record number - confirmed (proven, 5 of 5)

The marks are `03 00 01` (key 0x0007, the first experiment's record), `04 00 01` (key 0x0005),
`05 00 01` (key 0x0006), `06 00 01` (key 0x0008), `07 00 01` (key 0x000a) - and the records
sit in the area in exactly that order: record 3 is the first experiment's, records 4..7 are
the four new ones in the order the buttons were recorded. **The first mark byte is the 0-based
number of the record in the learned-code area.** The `00 01` behind it is constant in all five
and its meaning is *unknown*. The reader now resolves it: `--show` prints the record under
each marked key.

*(2026-12-13, erratum - docs/16: the bold reading above is not quite right. The mark byte is the
**directory slot** number - the table at file 61,088, entries running down from the count/total
pair - which coincided with the area order only while no record had ever been removed. The
compaction of 2026-12-13 moved every record 56 bytes, and the marks still resolved to the same
records, because the directory entries were updated in place and a removed record's slot was
reused. The reader resolves marks through the directory since v1.5.0.)*

### The u16 table below the favourite slots is the learned-record directory - decoded

It is a list of `(offset, length)` u16 pairs - the offset from the area's first record
(20,132) - newest first, ending with a `(count, total)` pair. All eight entries verify against
the records the byte scan finds (offsets 0, 35, 91, 113, 190, 267, 345, 422; lengths
34, 55, 21, 76, 76, 77, 76, 54), and the tail reads `(8, 477)`: eight records, 477 bytes
including the separator byte after each. docs/07's "61,080..61,097 - structure unknown" and
docs/11's "moved when a device was added" are both settled: the table lists learned records,
and it moves when a record is added.

### What five recordings of one code show about the record format

The five same-code records (3..7) share a skeleton, and the differences are where the
recording jitter lives:

```
[02 0f 6c XX] [8b] [00 06 0a 05 15 10 1c] [j1] [3f 7f 14 10 32 10 10 52] [j2] [bf b9] [14]
[section 3] [bf b9] [T] [section 4] [df]
```

* `j1` is 1..4 bytes drawn from the small set `04 07 09 0b` in varying orders - timing-scale
  values that wobble between recordings (at 64 us each: 256..704 us).
* `j2`, the 12 bytes after `52`, are completely different in every recording - the same code,
  recorded five times, gives five different `j2`. Either they encode the measured timing in a
  way that amplifies small differences, or they are a checksum over it. *Unknown.*
* `T` (the byte after the second `bf b9`) is `64`, `74` or `84` - three values, 16 apart.
* Section 3 and section 4 are byte-identical in all five records; section 4 is the last 17
  bytes before `df`.
* Record 7 (key 0x000a) is **22 bytes shorter**: it lacks the `10 32 10 10 52 j2 bf b9 14`
  stretch - that recording either captured less of the signal or the sender sent a shorter
  frame. Its tail matches the others byte for byte.
* The header's fourth byte is `09`, `09`, `0a`, `09`, `07` for the five - not a length (the
  records are 76, 76, 77, 76, 54 bytes); *unknown*.

**Pronto HEX is not possible yet.** The payload was tested as runs of mark/space pairs at the
common time bases (26.3, 32, 56, 64 us) from every start offset: nothing produces a plausible
leader (a long mark followed by a roughly half-length space) or a recognisable protocol. The
format has to come from the vendor DLL (docs/09 maps the icon and code functions) or from an
experiment that records a known protocol - a NEC code from a TV would pin the time base down
in one shot. Until then `--show` prints the record exactly as stored, which is what it does.

## The settings went back

In this backup the settings record (file 16,702) reads `03 00 | 04 00 | 02 00 | 50 00 | 01 00`
- language German (unchanged), backlight time 4, volume 2, brightness 80 %, key lighting on:
exactly the pre-experiment values of docs/11. The owner reset the four settings that the
experiments had changed; the reader's `--info` shows them under "Settings stored in the
remote".

## What is still open after both experiments

1. The learned-record format - the five-record comparison above maps exactly which bytes are
   stable and which wobble, but the payload is not a mark/space run in any common unit, so no
   conversion (Pronto HEX included) is possible yet. The vendor DLL (docs/09) or one recorded
   known-protocol code would settle it.
2. The 12-byte `j2` stretch and the `T` byte - timing-dependent or a checksum; one more
   recording of a known code would say which.
3. The bytes inside the sample blocks (`[u16 length][data]`, written at page creation) - not
   compressed with anything standard, and not containing the learned records.
4. The 17,000 directory area and the per-device table's varying field - several data points
   each, still no reading.