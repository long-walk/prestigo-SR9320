# The channel database: regions 3 and 6 - 2026-12-12

Decoded from `reverse-engineering/backup/prestigo-backup-20261212-1423/` (and re-verified on the
14:50 backup): `icon_data_3.bin` (region 3, 1,960,884 B) and `icon_index_6.bin`
(region 6, 9,264 B), read with `--backup-all` / `--region`. Extractor:
`reverse-engineering/tools/channels.py` (offline, no remote). Confidence tags as in docs/07:
*proven* = holds for every record checked, *indicated* = structural match,
*unknown* = not explained.

## What this data is

The channel list the Philips sync writes into the remote: **772 channels**, each a
name and a variable-length blob. The names are a real-world list - `3sat`,
`A - Atlantic - Halifax`, `Aashta TV`, `ABC`, `BBC News`, `RTBF la Deux` (Belgian),
`Astro …` (Malaysian), `ET TV …` (US), `CICA TV Ontario` (Canadian), … - i.e. the
database the PC software downloads, not something the owner typed. Region 3 is
byte-identical to the download captured from the vendor software on 2026-12-10
(docs/08), and its size is the number the remote reports as its stored data set
(byte 0x2A of the self-description: 1,960,884).

## Region 3 layout (proven)

| from | to | bytes | what | evidence |
|---:|---:|---:|---|---|
| 0 | 64 | 64 | header/directory | see below |
| 64 | 864 | 800 | favourites block | all FF here; **byte-identical to region 2** (`favourites_2.bin`) |
| 864 | 10,128 | 9,264 | icon index | **byte-identical to region 6** (`icon_index_6.bin`) |
| 10,128 | 1,960,884 | 1,950,756 | 772 channel records | the directory's own numbers; the records tile the area exactly - no gaps, no overlaps |

The 64-byte header is a directory of three u32s at odd offsets:

| offset | value here | what |
|---:|---:|---|
| 0x2E | 800 | size of the favourites block that follows |
| 0x32 | 9,264 | size of the icon index that follows |
| 0x36 | 1,950,756 | size of the record area that follows |

`64 + 800 + 9,264 + 1,950,756 = 1,960,884` = the file size exactly, on both backups.
The header's first bytes (`05 02 10 03 01 00 2d 00 37 00 …`) are not decoded (*unknown*).

## Region 6: the index (proven)

772 entries of 12 bytes, `[u32 id][u32 record offset][u32 blob offset]`, all offsets
inside the record area, records stored in index order (offsets ascending).

* `id` - a 32-bit value per channel; **not** the CRC32 of the name (tested on 50).
  What it hashes or counts is *unknown*.
* `record offset` - where the channel's name starts (region-3 coordinates).
* `blob offset` - always `record offset + name length`: the name field is 4..30 bytes,
  NUL-terminated (proven for all 772), and the blob starts immediately after it.

## The records (structure proven, contents unknown)

Each record = `[name field][blob]`, and the blob runs to the next record's start
(the area tiles exactly). Blob sizes: min 776, median 2,472, max 4,950 bytes.

What the blobs hold is **not decoded**. Measured (both backups):

* byte distribution: `ff` 19 %, then `00`, `f7`, `80`, `fe`, `bf` - mostly runs of
  1s and 0s with single bits flipped: the look of **1-bit bitmap data**;
* entropy ~6.1 bits/byte, ~114 distinct byte values;
* rendered as 1bpp at various widths, the bytes show **ordered-dither texture**
  (checkerboard greys, banding) - image-like, but no width/height has been found;
* **no** image magic (PNG/JPEG/BMP/GIF) anywhere in the area, and **no** zlib/lzma/bz2
  stream at any offset (tested on three icons and the whole area);
* the first u16 of each blob is `0x8000..0x8416` for 714 channels and a small value
  (1..0x727) for 58 others; the two families' size ranges overlap (776..4,846 vs
  2,622..4,950), so the split is not "has/hasn't a logo" by size. The 58: includes
  `BBC One`, `BBC News`, `Astro …`, `DirecTV Promo`, `ET TV …` - no obvious pattern
  yet (*unknown*);
* icon bytes do **not** occur verbatim in region 1 or region 5 (searched on a sample);
* autocorrelation is weak (best period scores 0.14-0.26) - no obvious repeating key.

### Leads for the next step

* The vendor binaries: docs/09 maps the icon functions (`raw_UploadRawIconDbIndex` at
  `0x100079fd` in PSInternalLogic.dll, the region-4 builder at `0x10009a50` in
  PSDeviceController.dll). A decoder for these blobs would sit near them - the DLL is
  the only place the format can be read out of.
* Two backups around a sync that changes one channel's icon would show which bytes
  belong to which picture (`reverse-engineering/tools/diff_backup.py` does the diffing).
* The 714/58 first-u16 split is a real classification of some kind - worth one more
  look once the decoder exists.

## Region 4 - still refused

The per-icon read (`03 04 A B V`) answers status 0x63 in every form tried: the plain
two-byte command, and the six-byte form the vendor builder assembles, with
`--region-arg 0,0,0 / 0,0,1 / 0,0,2 / 0,1,1 / 1,0,1` (all tried 2026-12-12). The
backup manifests record it as refused rather than skipping it silently. Region 4 is
an access window, not extra data: everything it would serve is already inside region 3.

## Reproducing

```bash
python3 reverse-engineering/tools/channels.py reverse-engineering/backup/prestigo-backup-20261212-1450
    # verifies the layout above, writes channels.csv, prints the summary
    # --blobs DIR / --records DIR export the raw pieces; --show NAME hexdumps one channel
```