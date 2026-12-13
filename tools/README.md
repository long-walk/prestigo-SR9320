# tools — test_reader_timing.py

## Why this exists

`philips_prestigo_srt9320.py` talks to a remote that is easy to hurt: a frame sent while the
device still owes an answer makes it reset itself, and a block read that is stopped half-way
leaves it answering commands but sending no data at all until its battery comes out
(both measured, `docs/01-protocol.md` §6). These are exactly the mistakes a speed optimization
or a refactor can reintroduce without anyone noticing until a real remote is stuck.

So the tests run the reader against a **simulated remote** — no hardware, no PyUSB needed —
that reproduces what the USB capture of 2026-12-10 recorded the real device doing
(`docs/08-vendor-capture.md`), packet for packet in shape. Ten checks hold the program to the
rules that must never regress:

1. never send a frame while the remote still has an answer on its way;
2. operation `0x02` (the only write) goes out **only** through `--upload-user-data`, and only
   behind its gates: exact region-0 size, a fresh complete read first, the word `UPLOAD` typed,
   and the `02 00` acknowledgement before a single image byte (`docs/15-write-path-captured-2026-12-13.md`);
3. read to the **announced** length — the whole block, unless `--limit` explicitly asked for less;
4. keep working when the remote is slow, when it is quick, and with the framed path off
   (`PRESTIGO_FRAMED=0`, the legacy exchange);
5. still find the device records in what it reads.

`grant-usb-access.sh` is the companion for real hardware: it installs the udev rule that lets
an unprivileged user talk to the remote over USB.

## How to run it

From the project root — no remote, no special setup, just Python 3.9+:

```sh
python3 tools/test_reader_timing.py        # or: .venv/bin/python tools/test_reader_timing.py
```

Exit code 0 means all ten checks passed ("all good: …"); anything else prints `FAILED - the
reader would reset a real remote` and exits 1. The simulated remote prints its traffic as it
goes; the run takes a few seconds.

Run it after **any** change to `philips_prestigo_srt9320.py`, before touching a real remote.
