![Philips Prestigo SRT9320/10](./docs/philips_prestigo_400.jpg)


# Philips Prestigo SRT9320/10 — reader

One Python file, `philips_prestigo_srt9320.py`, that reads a Philips Prestigo SRT9320 universal
remote over USB and tells you what is stored in it: the device pages, their buttons, the activities
and their macros, plus the versions and battery level the remote reports about itself.

It is **read-only in the strongest sense**: every frame it can produce asks for data, and the one
operation that would let bytes *into* the remote (operation `0x02`, with the bulk-out pipe) cannot
be produced by any option, any argument combination, or any edit of the options — with one gated
exception, `--upload-user-data`, described below. The ban is enforced inside the code
(`arm_records()` raises on it) and asserted by `tools/test_reader_timing.py`, not left to discipline.

You do not strictly need this program: if you still have **Philips' original PrestigoSync
software** (Windows), it can back up and restore the remote too — its "Backup/Restore user
settings" commands are **not visible in the GUI at all**, they are hidden — but they are still
fully implemented inside the program, and `prestigoSync/postmsg.exe` forces them by posting the
command straight at the window (`prestigoSync/README.md`). It is a 2008-era Windows tool and on
modern Windows may need to run as administrator (UAC). This reader does the same job on Linux,
without the vendor software.

> [!IMPORTANT]
> **AI-assisted project.** The code, tests and documentation in this repository were developed
> with AI assistance — protocol analysis, reverse engineering of the vendor software and the
> implementation. Everything measurable was measured against the real remote, but treat every
> claim here as *tested, not guaranteed*.

> [!WARNING]
> **Use at your own risk.** This program talks to your remote over USB. Reading is safe by
> design — only data-requesting frames are possible, enforced in code and asserted by the test
> suite — but a transfer interrupted halfway leaves the remote answering commands and sending
> no data at all until its battery comes out, and the `--upload-user-data` write path is
> experimental. **No warranty of any kind:** if your remote misbehaves after you used this
> software, you did it at your own risk.

## Needs

* Python 3.9 or newer
* PyUSB (`python3 -m pip install pyusb`) and a working `libusb`
* on Linux, permission to talk to USB devices — `tools/grant-usb-access.sh` installs a udev rule

```bash
./philips_prestigo_srt9320.py --check      # says which of these are in place, and what is missing
```

## How to use

### First: back up and restore your user data

The two commands that matter most:

```bash
./philips_prestigo_srt9320.py --backup-all my-backup/   # BACKUP: every data region, each in its
                                                        #   own file + manifest.json (sizes, sha256)
./philips_prestigo_srt9320.py --upload-user-data my-backup/user_data_0.bin
                                                        # RESTORE: write region 0 back to the remote
```

`--backup my.json` is the lighter, human-readable variant (profiles, exact bytes, checksummed);
`--backup-all` is the one whose output `--upload-user-data` can restore, because the write path
puts a region-0 image back and nothing else.

The write is **gated three ways** and will not start unless all three hold: the file must be
exactly region 0's size, a fresh complete read of the remote's own region 0 must succeed and be
saved first (your rollback point), and the word `UPLOAD` must be typed. The frame and the image
behind it are not a hypothesis: they are the vendor software's own write, captured on 2026-12-13
(`docs/15-write-path-captured-2026-12-13.md`). The alternative restore route is the vendor
software itself — PrestigoSync's hidden Backup/Restore menu via `prestigoSync/postmsg.exe` —
which restores *its own* backup format, not this one.

### Examples, from "is it plugged in" to the full dump

```bash
./philips_prestigo_srt9320.py --check                   # is everything installed that we need?
./philips_prestigo_srt9320.py --device                  # is the supported remote connected?
./philips_prestigo_srt9320.py --info                    # versions, battery, devices, activities
./philips_prestigo_srt9320.py --show "UPC Box"          # one device, including its button table
./philips_prestigo_srt9320.py --show fernsehen          # an activity, macro by macro
./philips_prestigo_srt9320.py --backup my.json          # everything, exact bytes, checksummed
./philips_prestigo_srt9320.py --changes my.json         # what changed on the remote since then
./philips_prestigo_srt9320.py --make-keymap keys.json   # template to fill with button names,
./philips_prestigo_srt9320.py --button-map keys.json --info   # ... then names instead of numbers
./philips_prestigo_srt9320.py --regions                 # every data region, its size, what it holds
./philips_prestigo_srt9320.py --region 6 --out icons.bin # one region, raw, exactly as many bytes
./philips_prestigo_srt9320.py --region 4 --region-arg 0,0,1   # with arguments, for the region that
                                                         # needs them: `03 04 00 00 00 01`
./philips_prestigo_srt9320.py --report                  # the raw answer to each question, in hex
./philips_prestigo_srt9320.py --info --timing           # where the seconds went
./philips_prestigo_srt9320.py --from my.json --show     # work from a saved file, remote untouched
./philips_prestigo_srt9320.py --info --comment          # the data plus the explanations
./philips_prestigo_srt9320.py --show "UPC Box" -v       # every key of the device with its code
./philips_prestigo_srt9320.py --backup-all              # every data region, each in its own file,
                                                         #   + manifest.json (sizes, sha256, battery)
```

## What the program does with what it reads

The output is **the data and the errors** - the values, the counts, the checksums, and what went
wrong. The sentences that explain what a field was read to mean print only with `--comment`, and
the extra detail only with `-v`: `--show` then lists every key of a device with its stored IR code
(`entry`, `code`, `flags`, in hex), where the default lists only the re-recorded keys - the ones
whose entry or code differ from the default page the device was made from - old and new side by
side. A factory page stores no default page to compare with, so it says none of its rows carries
a mark. Every `--show` ends with the **Learned codes** section: the learned-record directory
decoded - which button each record belongs to, and the records no button references, which is
where a physical-button reprogramming lands (docs/16); each device section lists those
unreferenced records itself - slot, size, offset and status - because the data links none of them
to a device.

A reading is kept in memory for the run, so `--info --show "PC" --backup my.json` reads the remote
**once**. Nothing is written to disk unless you name a file: `--backup`, `--backup-all`,
`--make-keymap` and `--region --out` are the only options that produce one, and `--backup` refuses
to write when the reading came back empty, because a 0-byte file that looks like a backup is worse
than no backup at all. If the file exists already, the previous one is kept as `<name>.previous`.
`--backup-all DIR` reads all seven regions in one run and writes each to its own file
(`user_data_0.bin`, `code_builds_1.bin`, `icon_data_3.bin`, …) with a `manifest.json` of sizes,
checksums and the self-description; a region that stops short is not written, and the manifest says
exactly what is on disk.

`--refresh` is about that in-memory reading and nothing else: it drops it and asks the remote again.

## What reading costs, and the one rule to know

The remote stores its user data in one block of 262,144 bytes and states that length before it
starts sending. This program then takes the whole block: **about 4.5 seconds** at the ~60 kB/s the
remote really manages (90 kB/s sustained on the multi-megabyte regions), a moment more if some of
its one-second pauses fall inside the block. A large region (`--region 5`) announces megabytes and
may arrive either as one stream or as frames of 65,536 payload bytes, sometimes differently within
minutes; the reader follows the headers until the announced total is complete either way.

Finishing the block is not politeness, it is the rule that keeps the device usable. A transfer that
is announced and then left half-sending — by `--limit`, by Ctrl+C, by a crash — leaves this remote
in a state where it answers every command perfectly (its self-description, the sizes of all seven
regions) and sends **no data at all**, for any region, until its power is removed. That was measured
on 2026-12-11 after a sync that was interrupted: `CLEAR_FEATURE(ENDPOINT_HALT)` on the pipe did not
mend it, `dev.reset()` did not mend it, and `GET_STATUS(ENDPOINT)` said nothing was even halted. Ten
seconds with the battery out did.

So:

* normal use (`--info`, `--show`, `--backup`, `--regions`) starts nothing it does not finish;
* `--limit BYTES` shortens a reading and prints a warning, because that is exactly what strands a
  transfer;
* `--announce-only` makes `--regions`/`--report` take only each region's length header — a tenth of
  a second per region instead of up to a minute, at the cost of the next read;
* Ctrl+C stops where it is and prints what arrived; it also strands the transfer, and the program
  says so instead of pretending it cleaned up.

## If it answers but sends nothing

You will see this as *"the remote stated it has 262,144 bytes to send and sent none of them"*. The
program prints the causes in the order they have actually happened here; the short version is that
the link is fine, the command is fine, and what is stuck is the device's willingness to start a
transfer. Take its power out for ten seconds — the remote runs on its own supply, so unplugging USB
does not reset it — wait for the screen, and read again. A file you saved earlier still works in the
meantime: `--from my.json --show`.

One cause of that message used to be ours, not the remote's, and it is worth knowing about: from an
**empty data pipe** the remote sometimes leaves the 4-byte frame header out of a transfer and starts
with the payload itself (measured 2026-12-12: five region-6 requests in a row, and region 0 inside
a `--backup-all`). The reader now recognises this — the report's announced length is the
commitment, so it takes the payload at its word and reads to the announced total — and records
`framing: headerless` in a backup manifest when it happens. Stray bytes left on the pipe by an
earlier, interrupted read are consumed and reported, not mistaken for a length.

## What Philips no longer provides — the missing parts

The SRT9320 lost its official support years ago, and everything that used to hang off it is gone.
This is not background colour — it is why this project exists in the form it does
(all evidence in `docs/prestigosync-research.md`, tagged CONFIRMED/SPECULATION, with Wayback links):

* **PrestigoSync, the only software that could talk to this remote, is unobtainable from Philips.**
  The official download (`srt9320_10_pcs_*.exe`, 150.3 MB, published 2010-05-04, in 9 languages)
  now dies with a Cloudflare *origin* error — the server behind it is no longer provisioned — and
  it was **never archived** on archive.org or any known mirror. The live support pages have no
  "Software & drivers" tab at all anymore, manuals only, while the program's own help file still
  says to download it from `www.philips.com/support` or use the supplied CD-ROM. Unless you own
  the installer the way this project does, the software branch is a collecting problem, not a
  research problem.
* **Configo, the successor tool for newer Prestigo models, is gone the same way** — the whole
  `streaming.philips.com` host that served it answers 404/530.
* **There is no firmware path left.** Firmware reached the remote only *via* PrestigoSync/Configo
  pulling it from Philips' servers, and no known-good firmware image exists publicly — so there is
  nothing to reflash a bricked remote with, even in principle.
* **No recovery procedure was ever documented.** Philips' own FAQ lists a boot-loop failure
  ("reboots when pressing a button") and the advice is to re-add devices or contact support — no
  test mode, no factory mode, no recovery or reflash procedure anywhere on the support pages.

The consequence for this repository: the protocol, the region map and the write path had to be
**reconstructed from the owner's own 2010 installer copy and from the device itself** — there was
nothing left to download, and no third-party documentation of the wire protocol to lean on. That
is what `docs/` and `reverse-engineering/` are.

## Where the claims come from

The protocol behind every byte this program prints is documented in `docs`:
`01-protocol.md` (frames, operations, the eight protection rules, the data structures),
`08-vendor-capture.md` (Philips' own software on the wire) and `prestigoSync/09-vendor-binaries.md`
(its code, which is where the region numbers and the download format come from). Where the reader's
output is an interpretation rather than a measured fact, the line says so. The research notes and
reverse-engineering material behind all of it are in `reverse-engineering/` (not part of the repo).
