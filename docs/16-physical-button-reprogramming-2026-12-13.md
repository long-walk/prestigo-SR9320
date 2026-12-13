# 16 — Reprogramming a physical button: the directory, the slots, the flags — 2026-12-13

The owner reprogrammed buttons through the remote's **physical buttons**; every earlier
re-recording (docs/12, the MiniDisc page) had been done on the **touchscreen**. The two paths
write different things. The physical path leaves **no mark on any button row**, so `--show` could
not see its records at all — until the learned-record directory was decoded. It decodes cleanly,
it corrects an erratum to docs/12, and the reader (v1.5.0) now lists every learned record — which
button uses it, which button does not — and reads the headerless backup files at the right
coordinates.

Coordinates are **file offsets** (payload only), as in docs/12; the reader's coordinates (what
`--show` prints) are +4. All three backups below are of the test unit, with tool 1.4.0.

## A. What was run

| backup | created | what had happened before it |
|---|---|---|
| `xtestbackup/` | 13:43 | the UPC Box **Info** button had been reprogrammed on a physical button — earlier; the data set had been replaced at some point (docs/15 §B), so the button may have carried a code before that |
| `test_button_overwride/` | 15:39 | the same Info button reprogrammed again (regions 5/6 missing — the run was stopped early) |
| `test_button_overwride2/` | 16:11 | the **down** button reprogrammed — a button the owner is sure had never been overwritten (complete backup) |

`xtestbackup` is byte-identical to `prestigo-backup-20261213_1144/` and to the vendor export
`Test_export.bin` (docs/15 §B), in every region. Every diff below is **region 0 only** — regions
1, 2, 3, 5 and 6 never moved through any of the three.

## B. The two strategies

|  | touchscreen re-recording (docs/12) | physical-button reprogramming (this page) |
|---|---|---|
| the record | appended to the learned area | appended to the learned area |
| the button row | **mark bytes** `NN 00 01` | **nothing — ever** (no row changed in any of the three backups) |
| the directory | entry prepended (newest lowest) | entry at the next free slot; a removed record's slot is **reused** |
| the area | never moved | may be **compacted**: a stale unreferenced record dropped, everything after it shifted |
| after a compaction | — | the moved records' old copies stay behind as **residue**, not erased |

## C. The directory, decoded (proven on six backups)

At file **61,088** sits a `(count, total)` u16 pair; directly below it, `count` entries of 4 bytes
`(offset, length)`, offsets relative to the area's first record at **20,132**. The oldest record's
entry sits nearest the tail; a new record extends the table downward — or takes the slot a removed
record left. `total` is the area's size: every record plus one separator byte after it (docs/12's
"477 including the separator", re-proven: 34+21+76+76+77+76+54+31+24+34 + 10 = 513 in
`test_button_overwride2`).

The reader validates it hard — every entry must point at a `02 0f` record header, every length
sane, `sum(lengths) + count == total` — and **all six backups on disk pass**, including the
200-record vendor-rewritten set (docs/13), whose records reach 278 bytes and end `01 df`: no scan
end marker at all. A record's true end is the directory's; the byte scan cannot know it.

## D. The mark byte is the slot — erratum to docs/12

docs/12 read the first mark byte as "the record's 0-based number in the learned-code area". That
held only while no record had ever been removed: area order and slot order coincided. The
compaction below moved every record, and the marks still resolve to the same records — because the
directory entries were updated in place and the slot numbering survived:

| backup | count | key 0x07 (Play) | keys 0x05/0x06/0x08/0x0a |
|---|---|---|---|
| MiniDisk_2 (12-12) | 8 | slot 3 → D | slots 4–7 → E, F, G, H |
| xtestbackup | 9 | slot 3 → D | slots 4–7 → E, F, G, H |
| test_button_overwride (compacted) | 9 | slot 3 → D | slots 4–7 → E, F, G, H |
| test_button_overwride2 | 10 | slot 3 → D | slots 4–7 → E, F, G, H |

The same five records (D..H, verified byte-identical through the moves) in all four. The remote is
self-consistent; the earlier reading that a compaction "broke" the MiniDisc marks was wrong —
the marks index the **directory slot**, and the device maintains the slots. (Secound's marks work
the same way, and carry a variant the test unit never showed: `ff 00 03` ×5 — slot 255, which the
directory does not hold — and `00 00 03` ×3, which resolves to slot 0. What the third byte means
is *unknown*.)

## E. The compaction (`test_button_overwride`, 438 bytes changed, all region 0)

Between xtestbackup and this backup the Info button was reprogrammed again. The device:

1. **dropped the stale 55-byte record** `02 0f 6c 08 ...` at 20,167 (docs/12's unreferenced
   record B) — its bytes appear nowhere in the new file;
2. **shifted every later record 56 bytes earlier** (byte-identical copies, verified) — C to 20,167,
   D..H to 20,189..20,498, and the Info record I from 20,609 to 20,553;
3. **appended the new record J** at 20,585 (area offset 453, 24 bytes);
4. **left the old copy of I as residue** at 20,609..20,639 — not erased;
5. rewrote the directory: every entry's offset updated, count still 9 (one out, one in), total
   509 → 478 — and **J took B's old slot 1** (`test_button_overwride2` then appended K at slot 9,
   extending the table down to 61,048 — no free slot to reuse).

The residue is a trap for a byte scan: J ends `06 df`, which is not one of the scan's end markers
(`00 df`, `7c 03`), so a scan for markers runs past J into the residue and finds *its* `7c 03` —
one phantom 55-byte record where the truth is a 24-byte record plus 31 stale bytes. The directory
says `(453, 24)`; since v1.5.0 the reader trusts it and keeps the scan only as a fallback.

`test_button_overwride2` then appended K with **no** compaction — the trigger for the rewrite is
*unknown* (both appends landed at the area's declared end; only the first one reclaimed space).

## F. What the physical records look like

```
I  31 B  02 0f 6c 03 84 70 16 40 ab 3f 5f bc 2a 11 01 00 00 11 01 00 00 00 10 10 01 11 01 01 10 7c 03
J  24 B  02 0f 6c 07 82 00 03 0b 04 2b 04 03 59 3f 7f 13 f0 8b 4f 02 01 52 06 df
K  34 B  02 0f 6c 04 83 2a 16 40 14 aa 3f 5f bc f2 6b 31 02 00 00 00 11 11 11 11 02 00 00 01 11 11 11 12 7c 03
```

* J and K end `06 df` / `7c 03`; the vendor-rewritten set holds 278-byte records ending `01 df`.
  The end-marker families of docs/12 are not the whole story — **the directory length is the
  record's end**, full stop.
* **K is byte-identical to record A** — the oldest record, in every backup since 2026-12-11,
  never referenced by a button. A fresh recording of a code wobbles in its jitter bytes (docs/12:
  five recordings of one code, five different payloads), so K is not a fresh recording: **the
  device stored a copy of A**. The owner's context fits: the down button's code is the test
  button's code he uses across devices, and A may be exactly that code from the replaced-data era
  (his own recollection: it "could already have been programmed"). But I and J — two recordings of
  the Info button — differ from each other, so the physical path is not uniformly deterministic.
  Copy-by-dedup or stable encoding: *unknown*, one controlled experiment would settle it (record
  the same physical button twice and compare).
* The header's fourth byte runs 03/07/04 across I/J/K — still no reading (docs/12 left it
  *unknown* for the touchscreen records too).

## G. The `01 00 NN 00` flags — which slots are physical records

In the FF area behind the settings record (file ~16,79x..16,98x) sit scattered 4-byte pairs
`01 00 NN 00`. Across all five test-unit backups the pairs whose NN is a live slot and which are
**FF-surrounded** mark exactly the physically recorded slots — and never a marked (touchscreen)
one:

| flag (file) | slot | record | notes |
|---|---|---|---|
| `01 00 01 00` @16,827 | 1 | B, later J (slot reused) | |
| `01 00 02 00` @16,982 | 2 | C (the 12-08 record) | docs/01 §10.4's "row at 16,986" (reader coords) is this pair |
| `01 00 08 00` @16,894 | 8 | I | appeared with I, unchanged through J (slot 1) and K |
| `01 00 09 00` @16,795 | 9 | K | new in `test_button_overwride2` |
| ~~`01 00 00 00` @16,859~~ | 0 | A? | **ambiguous** — it sits inside the unexplained 28-byte block at 16,835..16,862 (docs/07), not FF-surrounded; the reader excludes it |

Secound shows the same pattern (slots 1, 2, 42, 171*, 177–180), with two cautions the reader now
enforces: the pairs at 16,706/16,710 there are the **settings record's own bytes** (volume,
brightness, keylight, device id) — the flag window starts after the settings record — and only
FF-surrounded pairs count (that excludes Secound's slot-171 pair and the ambiguous test-unit one).
The *positions* of the pairs follow no stride or table shape: *unknown*. docs/07's "16,839..17,010
- structure unknown" and docs/11's sticky bytes 97/311 live in this same neighbourhood.

## H. Side effects, and what did not change

* **No button row, device record or activity changed** in any of the three — the physical path
  touches the learned area, the directory and the flag area, nothing else in region 0's structure.
* Byte **311** (UPC Box record +103, docs/11's "sticky state") went `01 → 00` in
  `test_button_overwride` and stayed 00. Still *unknown*.
* The IR-bank header at **112,638** moved every time (0x6a41 → 0x1e56 → 0xf275 → 0xccde), like
  the checksum-like field docs/11 §D describes.
* The 480-spaced **texture cells** moved in xtestbackup, did **not** move in
  `test_button_overwride` (only the header), and **reverted to the MiniDisk_2 layout** in
  `test_button_overwride2` — while language and key lighting never changed. They are rendered UI
  data (docs/11 §D), so they appear to follow what was on the screen when the device wrote; they
  are not a reliable signal of data changes.
* Regions 1, 2, 3, 5, 6: byte-identical across all three backups.

## I. What the reader does with this (v1.5.0)

* `learned_directory()` — the table of §C, validated as there; `learned_slot_flags()` — the flags
  of §G; `learned_records()` is directory-driven (residue-proof), the byte scan is the fallback.
* `--show` resolves marks through the **slots** (docs/12's area-order reading would show the wrong
  records for any compacted backup), and ends with a **Learned codes**
  section: every slot with its length, offset and status — *used by device+key (marks)*,
  *unreferenced — physical recording (slot flag)*, or *legacy/vendor-written* — plus
  byte-identical-copy notes (§F), dangling marks (Secound's slot 255), and the hex of every
  unreferenced record. Each device section also **lists by default** the unreferenced records —
  slot, size, offset, status — under "learned records no button row references: N - none of them
  is linked to a device in the data": the data carries no device→record link for physical records
  (§J.1), so the honest answer is the list itself, not an attribution. The explanatory comments
  (what the mark bytes mean, what entry/code are) print only with `--comment`. `--info` summarises
  the counts.
* `--changes` grew a **Learned codes** section (new / moved / changed / slot-reused / removed
  records, copy detection, flags) and labels the learned area, the directory and the flag area
  in "Other changed bytes" instead of the generic "IR code and library data area"; the directory's
  own bytes count as explained.
* `--from` / `--changes` put the window header back on a headerless 262,144-byte file (docs/15
  §B): the settings record, favourites, activities and the directory now decode from `--backup-all`
  files and vendor exports — before, every fixed offset read four bytes off ("no settings record
  at the usual offset"), and the origin line says when the header was added.
* Tests 19–21 in `tools/test_reader_timing.py`: the directory/slot/flag semantics on a synthetic
  compaction-with-residue, `reader_coords()`, and `--from` on a headerless file end to end.

## J. What remains open

1. **How a physical button finds its record at play time.** The data carries no button→record link
   for these records — no mark, no row change — and the flag says only "slot NN is physical". The
   link is in the firmware, or the remote plays by recency, or the 16,7xx area holds more than the
   flags. One experiment would say: reprogram two physical buttons, then check which one plays
   which record after a power cycle.
2. **K == A**: dedup-copy or deterministic encoding (§F) — two recordings of one button settle it.
3. **The compaction trigger** (§E): why the first append reclaimed space and the second did not.
4. **The flag positions** and the whole 16,7xx–17,0xx area (docs/07 "unexplained", docs/11's
   sticky bytes): several data points each, no structure yet.
5. The mark's third byte, `01` vs `03` (§D), and the record header's fourth byte (§F).
