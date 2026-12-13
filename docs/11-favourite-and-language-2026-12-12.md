# What the remote's settings writes: favourites, language, brightness, keys - 2026-12-12

Three rounds of single-change backups on 2026-12-12 (nine folders, each named for its
change) decoded region 0's settings record and the favourite table completely enough
for the reader to show them (`--info`). This file is the evidence for each byte.

## The first experiment: a favourite and the language, changed together

The owner added the favourite **"Pro" (key number 58)** and
changed the remote's **language from German to English**, then read every region with
`--backup-all` into `prestigo-backup-20261212-1450/`. Diffed against the 14:23 backup
taken before the changes (`reverse-engineering/tools/diff_backup.py`; the reader's `--changes` only diffs
region 0 against a `--backup` JSON).

**Result: every changed byte is in region 0. Regions 1, 2, 3, 5 and 6 are byte-identical
between the two backups** - the channel database and the unknown "code" regions did not
move. 244 bytes in 10 areas of the 262,144-byte window changed. Coordinates are file
offsets (payload only; docs/07's capture coordinates are +4).

## A. The favourite record - offset 61,092 (proven: it is there)

The 130 bytes from 61,092 were `ff` (erased) before and hold now:

```
01 1c 01 fe ff 50 72 6f 00 00 ...            [type?] [1c 01 = 0x011c] [fe ff] "Pro"
00 ... (zeros) ...
00 04 01 00 01 00 06 00 03 07 01 00 01 00    (tail fields, 61,181..61,193)
03                                            (61,226, then ff again)
```

* `1c 01` as a little-endian u16 is **0x011c - the device id of the UPC Box** (the
  record at offset 208), so the favourite is tied to that device (*indicated*).
* **The favourite is not in region 2.** `favourites_2.bin` stayed all-FF, and the
  favourites mirror inside region 3 (bytes 64..864) stayed all-FF too. The "favourites
  block" the vendor code names is evidently something else - or unused by this remote's
  firmware. Favourites live in region 0, in this FF-surrounded table area.
* The byte **58 (0x3a) appears nowhere near the record** - not in the 240 bytes around
  it. "Key number 58" is therefore stored indirectly: as an index, a code number, or a
  bit position (*unknown*). The `fe ff` field (-2 as i16?) is the candidate.
* The area around it already carried data before this experiment: docs/07 marked
  61,080..61,097 (capture coordinates) as "changed between readings - structure
  unknown", first bytes `5b 00 15 00 23 00 37 00 …`. The favourite was written into the
  first free slot of that table, which suggests a **list of records with a fixed slot
  size** (*indicated*). (2026-12-12 evening, docs/13 §E: in the vendor-rewritten data
  set the favourites sit 128 to 258 bytes apart - the fixed grid was an artifact of
  the one record this experiment saw.)

## B. The UPC Box record grew a counter - offset 304 (proven, both directions)

Byte +96 of the device record at 208 (UPC Box, slot 2) went `00 -> 01`. No other
device record changed. The record's known fields are +92 (key count = 25) and +94
(command-table offset = 144) and +105 (IR pointer 0xbb24); +96 was unexplained in
docs/07 and is now a candidate for **"number of favourites stored for this device"**.
The delete-pro backup below settles it both ways: adding "Pro" moved it 00→01,
deleting "Pro" moved it back 01→00, and no other record moved in either experiment.
(2026-12-12 evening, docs/13 §F: in the vendor-rewritten data set the field holds
1,281 and 5 while the stored favourites are 1 and 3 - the counter was a property of
the old data set; what the field counts in a rewritten one is not known.)

## C. A byte next to a UPC-shaped structure - offset 16,702 (settled below: the language)

`03 -> 00` in an FF-surrounded micro-structure:

```
ff ff ff ff ff ff | 03 00 | 04 00 02 00 50 00 01 00 1c 01 00 | ff ...
                    ^ changed                                0x011c = UPC Box, 02 = its slot
```

Two readings were possible and the experiment cannot separate them: this is where the
**language** lives (03 = German, 00 = English in some enumeration), or it is a second
favourite-side table that the new favourite touched. *(The second experiment, below,
settles it: this is the language - de=3, en=0, nl=4.)*

## D. Six texture spots in the IR bank + its header checksum (proven: they changed)

Six areas at **exactly 480 bytes apart** (115,540 / 116,020 / 116,500 / 116,980 /
117,460 / 117,940 - all inside IR-bank copy 1, which docs/07 maps at 112,665..131,072
file coordinates) each had their first three 2-byte pairs replaced:

```
before: 8d 73 8d 73 8d 73 ...   ec 66 ec 66 ...   aa 56 aa 56 ...   (six different textures)
after:  6d 73 6d 73 6d 73 ...   (the same new pattern in all six)
```

At the same time the bank header's two-byte field moved `6d 65 -> 51 51` and its
signature `b3 77 25 c2 -> bb 77 25 c3` - the field docs/07 called "a checksum or a
serial number", which now has a second data point: **it moves when the bank's content
moves**. Copy 2 of the bank (at 243,737) did **not** change and its header did not
move either, so copy 2 is now behind copy 1 - docs/07's "the second copy can lag
behind, a backup has to keep both" got stronger evidence.

What the six spots are is *unknown*. The 480-byte spacing and the dither-like 2-byte
textures suggest per-item bitmap or pattern cells - six of something. The number six
matches the number of stored devices, and the two changes (a favourite label, a
language switch) are both UI-visible, but neither explanation is proven.

## What did NOT change

* regions 1, 2, 3, 5, 6 - byte-identical (docs/10's database is stable across both
  changes; the language is not in the channel database)
* no `Deutsch` / `English` / `Nederlands` / `French` string in any encoding in region 0
  - the UI text itself is not stored here as text (*proven absence in the window*)
* IR code records (docs/07, 20,136 capture) and the button tables: untouched

## The second experiment (15:06): the language alone

The owner set the language to **Nederlands** and changed nothing else, then backed up
to `prestigo-backup-20261212-1506/`. Diffed against 14:50 (English + the favourite):
473 bytes in 17 areas, all in region 0 again. This separates the two changes:

### C is settled: the language byte is at 16,702 (proven)

```
14:23 (German):     03 00 | 04 00 02 00 50 00 01 00 1c 01 00
14:50 (English):    00 00 | 04 00 02 00 50 00 01 00 1c 01 00
15:06 (Dutch):      04 00 | 04 00 02 00 50 00 01 00 1c 01 00
                      ^ the language, a little-endian u16: de=3, en=0, nl=4
```

It moved 03→00 with the first experiment and 00→04 with the second, and in the second
it was the only settings-like change - so C is the language, not a favourite-side byte.
The rest of the record did not move; its other fields (`04 00 02 00 50 00 01 00` … and
the UPC Box's device id `1c 01` again at the end) are not decoded (*unknown*).

### The favourite survived - the diff is clean

The record at 61,092 (`01 1c 01 fe ff "Pro"`) and the UPC record's +96 byte (01) are
untouched by the language change: B's counter really is favourite-specific, and A's
record is stable across languages.

### D is settled (language part): the 480-spaced cells are rendered UI data

Eleven cells of the 480-byte grid (114,788 / 115,268 / … / 119,678) were re-laid out:
where they held a continuous run of one 2-byte texture (`8d 73`, `6d 73`, `6d 6b`,
`4d 6b`, `2c 6b`, …) they now hold `ff ff ff ff` background with the texture in
fragments. Different languages re-lay out different numbers of cells (6 for de→en plus
the favourite, 11 for en→nl), which fits rendered UI strings rather than fixed data.
The bank header's u16 at 112,638 moved again (0x5151 → 0xc317, after 0x656d) - a
checksum-like field over the cells, now with two data points.

*(The third round below adds one more fact: the cells also move when the **key
lighting** is switched, so "language-dependent" is not the whole story - they are
rendered UI data that follows more than one setting.)*

**Copy 2 lags, proven**: the counterpart of the cell area in bank copy 2 (offset
245,864 - the `6d 6b` runs sit exactly 131,072 bytes apart in the two copies) still
holds the 14:50 layout at 15:06. A setting change updates copy 1 and the header
checksum; copy 2 catches up at some later sync. docs/07's "the second copy can lag
behind, a backup has to keep both" now has a direct measurement behind it.

### Two single bytes moved that nothing explains yet (unknown)

* **97**: the last bytes of the UST device-type record's tail (`… 00 08 bc`): `02 → 01`
* **311**: byte +103 of the UPC Box record, in the same mostly-zero tail field as the
  favourite counter at +96: `00 → 01`

Both moved in the language experiment and in neither earlier one. Candidates: state the
menu navigation wrote (changing the language means walking the remote's menus), or
per-device flags nobody has identified. Nothing else in the window behaves like this.

## The third round: six more single-change backups

The owner then ran six more backups, each with one change, the folder names saying
which (`prestigo-backup-set-spain-language/` … `prestigo-backup-sound_volume_from_
50precentage_to_75precentage/`). Diffed as a chain, they finish the settings record
and settle the questions left open above:

| change | byte(s) that moved (file offsets) | what it proves |
|---|---|---|
| language → Spanish | 16,702 `04→02` | **es = 2** in the language u16 |
| language → German, Helligkeit 80→60 % | 16,702 `02→03`, **16,708 `0x50→0x3c`** | de = 3 again; **brightness is stored as the percent itself** (80 → 60) |
| delete favourite "Pro" | 61,092 slot → `00` + `ff`, **304 `01→00`** | a deleted slot keeps a zero marker; **the +96 counter moves both ways** (B settled); the cells did NOT move, so they never carried the favourite's label - experiment 1's cell movement was the language half only |
| backlight time 5 s → 6 s | **16,704 `04→06`** | the field exists, but the code is not the seconds: 5 s was stored as 4 and 6 s as 6 - no consistent 1:1 mapping (an enumeration nobody has seen, or the value really was 4 s). *unknown* |
| key lighting on → off | **16,710 `01→00`** | **on/off flag, proven** - and the six 480-spaced texture spots moved again (115,538…117,969), so the cells follow this setting too |
| sound volume 50→75 % | **16,706 `02→03`** | **a step code, not the percent**: 50 % was 2, 75 % is 3 - consistent with a 0-based index into {0, 25, 50, 75, 100} |

The settings record, complete (file offset 16,702; the reader's reading carries the
4-byte header, so --info and --changes show 16,706):

```
+0  u16  language       0 English, 2 Spanish, 3 German, 4 Dutch   (others unseen)
+2  u16  backlight time code - not the seconds (4 at 5 s, 6 at 6 s); mapping unknown
+4  u16  sound volume   step code - 2 at 50 %, 3 at 75 %
+6  u16  brightness     the percent itself (80, 60 seen)
+8  u16  key lighting   1 on, 0 off
+10 u16  0x011c         the UPC Box's device id - constant through every experiment,
                        what it names here is unknown
+12 u8   00             terminator; the record sits in an FF field
```

The reader decodes all of it since 2026-12-12: `--info` prints the record under
"Settings stored in the remote" and the favourite slots under "Favourites"
(`parse_settings`, `parse_favourites`), and `--changes` labels a diff area that
lands on either as "settings record" / "favourite table".

### The two single bytes are sticky state, not language state

97 (UST record tail) and 311 (UPC record +103) moved `2→1` and `0→1` in the Dutch
experiment - and did **not** flip back when the language returned to German three
backups later. They are state the remote keeps (menu navigation wrote something, or
a monotonic flag nobody has identified), not a mirror of the language setting.
Still *unknown*; nothing else in the window behaves like this.

## What remains open

1. The backlight-time code's mapping to the seconds the menu shows (one more backup
   at a distinctive value, e.g. 10 s or 30 s, would settle it).
2. What the 480-spaced cells hold, exactly - they now follow the language *and* the
   key lighting, and not the favourite, the volume, the brightness or the timer:
   rendered UI elements (a lit/unlit keyboard icon, language labels) fit every fact,
   but the pixel format is the same undecoded family as the channel blobs (docs/10).
3. The channel blobs (docs/10) still wait on the vendor DLL - the decoder for them is
   the only place the format can be read out of (docs/09 maps the icon functions).

`reverse-engineering/tools/diff_backup.py OLD_DIR NEW_DIR` prints every changed area of every region with
before/after bytes; it is what produced the analyses above (exit code 1 when the
backups differ, so it composes in scripts).