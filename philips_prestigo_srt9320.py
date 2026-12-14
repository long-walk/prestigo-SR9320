#!/usr/bin/env python3
"""
Philips Prestigo SRT9320/10 - profile and information reader
============================================================

Reads the remote control over USB and prints what is stored in it: firmware/device
version, battery status and the list of saved profiles (devices) with their settings.
It reads and changes nothing - with one gated exception, --upload-user-data (below),
which writes a region-0 file back and is the only option that can.

  ./philips_prestigo_srt9320.py --check     is everything installed that we need?
  ./philips_prestigo_srt9320.py --device    is the supported remote connected?
  ./philips_prestigo_srt9320.py --info      model, versions, battery, profile list
  ./philips_prestigo_srt9320.py --show      all profiles, interpreted, key = value
  ./philips_prestigo_srt9320.py --show 2    only profile number 2
  ./philips_prestigo_srt9320.py --show fernsehen
                                            one activity, macro step by macro
  ./philips_prestigo_srt9320.py --backup my-backup.json
                                            save everything (exact bytes, checksum)
  ./philips_prestigo_srt9320.py --backup-all
                                            every data region, each in its own file, + manifest
  ./philips_prestigo_srt9320.py --changes my-backup.json
                                            what changed on the remote since that backup
  ./philips_prestigo_srt9320.py --make-keymap keys.json
                                            list every button so you can name them
  ./philips_prestigo_srt9320.py --report    the raw answer to every command, byte by byte
  ./philips_prestigo_srt9320.py --regions   which data regions the remote offers, and how big
  ./philips_prestigo_srt9320.py --region 6 --out icons.bin
                                            read one region and save it
  ./philips_prestigo_srt9320.py --upload-user-data FILE
                                            write a region-0 file back to the remote: the
                                            one command that writes (operation 2, type 2,
                                            the shape captured from the vendor software on
                                            2026-12-13). Gated: the file must be exactly
                                            region 0's size, the remote must answer the
                                            vendor's arming reads in its normal mode, a
                                            fresh rollback read must succeed, and the word
                                            UPLOAD must be typed

The output is the data and the errors. --comment adds the explanations that go with the
values; -v adds the detail (--show then lists every key of a device with its stored IR
code, where the default lists only the re-recorded keys).

Needs: Python 3.9+ and PyUSB (pip install pyusb) on Linux.
Run --check first; it explains what is missing.

Reading takes 4-5 seconds: the remote's data window is one block of 262,144 bytes, its length is
announced before it starts, and the block has to be taken to that end - a read stopped half way is
the one thing that makes this remote answer commands and send no data at all until its power is
cycled (docs/01-protocol.md §6 rule 8). Every read here uses operations 0, 1 and 3 only. Operation
2, the download, leaves this program through exactly one door - --upload-user-data - and that door
has four locks: the file must be exactly region 0's size, the remote must answer the vendor's
arming reads (status, icon index, info, favourites, status) and report device mode 0x00, a fresh
complete read of the remote's own region 0 must succeed and be saved (the rollback point), and the
word UPLOAD must be typed. The frame, the image, the arming and the zero-length packet that ends
the image are not a hypothesis: they are the vendor software's own write, captured on 2026-12-13
(docs/15-write-path-captured-2026-12-13.md and docs/17-the-write-that-did-not-land-2026-12-13.md)
- and on that same evening the remote proved that a write without the arming and the ZLP is
applied only partially, which is why all of it is in the door now.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import errno
import hashlib
import json
import os
import pathlib
import re
import select
import shutil
import signal
import struct
import sys
import textwrap
import time

TOOL_VERSION = "1.6.0"          # bump when the output or the backup format changes
VENDOR_ID = 0x0471
PRODUCT_ID = 0x2067
PRODUCT_NAME = "Philips Prestigo SRT9320/10"

EP_INT_OUT, EP_INT_IN = 0x01, 0x81        # command channel (interrupt, 16-byte packets)
EP_BULK_OUT, EP_BULK_IN = 0x02, 0x82      # data channel (bulk, 64-byte packets)

# What the vendor software really does on the wire, recorded 2026-12-10 by capturing the USB bus
# while it deleted four channel icons and synchronised the remote (resources/pcap/philips-usb-
# capture.pcap, analysed in docs/08-vendor-capture.md). Everything between here and the next
# comment block is measured from that capture, not guessed.
#
# The frame it writes is 64 bytes, and the SECOND byte is an argument: the first byte selects an
# operation and the second the region inside it. That is why --regions works: the remote answers
# for one region at a time, and the 262,144-byte window this program has always read is only
# region 0 of operation 3. Sending a 16-byte frame still works (the remote takes it), but the
# remaining 48 bytes of its command buffer then hold whatever the last frame left there.
FRAME_BYTES = 64
TRIGGER = b"\x00"              # the vendor software does not send a zero-length packet to execute
                               # a frame, it writes ONE zero byte: both are a short packet, which
                               # is what the remote watches for. Sixteen zero bytes are not - that
                               # is a new frame, which is why "16 zero bytes instead of a ZLP gets
                               # no reply" (docs/01-protocol.md §2) looked like a ZLP rule.
TRIGGER_ALT = b""              # ... and the zero-length version, which this program used for
                               # weeks and which the remote also accepts. Kept as the fallback.
TRIGGER_DELAY = 0.08           # frame, then 85-93 ms, then the trigger byte: the vendor's own
                               # spacing. It works with no delay at all, but this is the spacing
                               # the remote has actually been seen to be asked with.
OP_STATUS, OP_INFO, OP_PREPARE, OP_READ = 0x00, 0x01, 0x02, 0x03
                               # 0 = status report, 1 = version block, 2 = "a download of N bytes
                               # is coming" (write: sent only by --upload-user-data, docs/15),
                               # 3 = read a region
REGION_WINDOW = 0              # the 256 KiB user data window - what --info and --backup read
REGION_BLOCK_800 = 2           # an 800-byte block, erased (all FF) on this remote
REGION_ICON_INDEX = 6          # the channel icon index: 12 bytes per entry, 9.3 kB in all
# Which regions exist is no longer a guess: PSDeviceController.dll assembles exactly six read
# commands, and they are `03 00`, `03 01`, `03 02`, `03 04`, `03 05` and `03 06` (the wrappers are at
# 0x100099f0, 0x100099c0, inside raw_UploadRawFavorites at 0x100078bd, 0x10009a50, 0x10009a20 and
# inside raw_UploadRawIconDbIndex at 0x100079fd - tools/ps_dis.py). Region 3 is never referenced,
# and nothing above 6 is. Two of the six are named by the function that builds them and confirmed by
# their size in the vendor's own capture (docs/08-vendor-capture.md); the region-4 wrapper is the
# only read command with arguments - six bytes, `03 04`, two more bytes and a 16-bit number in
# byte order big-endian, which suits "give me one icon's data" and has never been on the wire.
# Regions 1 and 5 are unnamed anywhere in the vendor's code, and interestingly the sync engine never
# calls the reads of regions 0, 1 or 5 at all: those three slots are in the controller's vtable but
# no call to them exists in PSInternalLogic.dll (docs/09-vendor-binaries.md §4).
VENDOR_REGIONS = (0, 1, 2, 4, 5, 6)
# ... and the remote has now answered for all of them, on 2026-12-11, which filled in the two
# Philips never named and added the one region its code does not build a command for. Sizes in
# bytes, as the report announced them; `--regions` prints them straight from the remote.
REGION_SIZES = {
    0: 262_144,          # 0x40000 - the user data window
    1: 2_293_760,        # 0x230000 - 2.19 MiB, unnamed anywhere in the vendor's code
    2: 800,              # the favourites block, all FF on this remote
    3: 1_960_884,        # the whole data set the vendor software writes down, header included
    4: 0,                # answers status 0x63 and no length: it needs its two extra arguments
    5: 3_145_728,        # 0x300000 - 3 MiB, unnamed anywhere in the vendor's code
    6: 9_264,            # 772 icon index entries of 12 bytes (777 before the sync of 2026-12-10)
}
REGION_MEANING = {
    0: "the user data window: device pages, activities, IR codes - what --info and --backup read",
    1: "2.19 MiB, read in full on 2026-12-11: a dense table, no text, 38 % erased; the vendor's code "
       "builds the command and never says what it is",
    2: "the 800-byte favourites block (raw_UploadRawFavorites)",
    3: "the data set Philips' software writes down: the 64-byte header, the favourites, the icon "
       "index and the icon bitmaps - read back on 2026-12-11 byte for byte identical to the captured "
       "download, and the same number as byte 0x2A of the self-description",
    4: "the icon bitmaps, one at a time: this command carries two extra bytes and a 16-bit number, "
       "and the remote refuses it even in that six-byte form (status 0x63, tried 2026-12-11)",
    5: "3 MiB, read in full on 2026-12-11 - and the region that showed a large answer can arrive as "
       "frames of 65,536 bytes; dense, no text, not the icon bitmaps, not the window's IR bank",
    6: "the channel icon index, 12 bytes per channel (raw_UploadRawIconDbIndex)",
}
# What the capture of 2026-12-10 saw, so a changed number is visible instead of silently new.
REGION_CAPTURED = {0: 262_144, 2: 800, 6: 9_324}
CLEAR_HALT_ENDPOINTS = (EP_INT_IN, EP_INT_OUT)     # CLEAR_FEATURE(ENDPOINT_HALT) is the deepest
                                                   # recovery the vendor software can do: its WinUSB
                                                   # wrapper has no control-transfer import, so it
                                                   # cannot reset the device at all - and it is
                                                   # quicker than the reset this program had to fall back
                                                   # on (see clear_pipes())
PACKET_SECONDS = 0.00207       # one 64-byte packet every 2.07 ms, in both directions, so about
                               # 31 kB/s; the 2 ms is the vendor program's own overhead, the
                               # remote accepted every packet in 0.1 ms (docs/08 §6)
# The write, as captured from the vendor software on 2026-12-13 (docs/15): operation 0x02, the
# length as a little-endian dword in bytes 1-4, the data-set type in bytes 5-8, a `02 00`
# acknowledgement, then the image on EP2 OUT as 64-byte packets at the vendor's own spacing.
# Type 2 is the user-data set: the image is the region-0 file itself, no header, no trailer.
TYPE_USER_DATA = 2             # ... and the only type this program will ever send
WRITE_PACKET = 64              # the image packet size the capture shows (4,096 of them)
WRITE_ATTEMPTS = 5             # per-packet retries; giving up mid-image strands the remote, so
                               # the caller says so loudly rather than leaving silently
UPLOAD_SPACING = PACKET_SECONDS  # between image packets - the vendor's own overhead (docs/08 §6);
                               # the simulator shrinks this to zero, nothing else may
UPLOAD_CONFIRM = "UPLOAD"      # the word that must be typed before the write frame leaves
# The vendor's own write rhythm, captured three times on 2026-12-13 (docs/17 §D): the image goes
# at ~2.08 ms per packet with a 0.5-1.0 s pause after packet 33 and every 1,023 packets after
# that - the pause is the remote committing the 64 KiB chunk it just took (flash erase + program)
# - and the stream ends with a zero-length packet, because 262,144 is a multiple of the 64-byte
# packet size and without it the remote is left guessing whether the transfer is over. All three
# captures carry the same pause positions and the ZLP; this tool's first live write (2026-12-13
# 20:55) had neither the arming reads nor the ZLP and was applied only partially (docs/17 §B).
CHUNK_PAUSE_AFTER = 33         # 1-based packet number of the first pause, then every ...
CHUNK_PAUSE_EVERY = 1023       # ... packets (the captures pause at 33, 1056, 2079, 3102)
CHUNK_PAUSE_SECONDS = 0.7      # the captures' pauses run 493-974 ms, median ~550 ms
REPLY_WAIT = 3.0               # a command is answered 0.13-0.23 s after the trigger byte, and
                               # 1.34 s when the remote has just finished a long download
REPLY_LIMIT = 1024             # the longest report the remote has ever been seen to send: the
                               # self-description is 142 bytes, everything else 64, so a "length"
                               # above this is a packet out of place and not an answer
QUIET_AFTER_DOWNLOAD = 1.5     # how long it stays busy after a download before it answers again
COMMITTED_START = 30.0         # once a report has committed to a block of bytes ("announced
                                # 2,293,760"), this long for the first of them to arrive.
                                # FIRST_REPLY is for "will anything answer at all"; a remote that
                                # has just spent minutes sending one region can take longer to
                                # start the next, and giving up too early reports a merely slow
                                # start as the stuck state of docs/01 §6 rule 8 - which makes
                                # "announced and sent none" after a big read untrustworthy.
TRAILING_QUIET = 1.2           # how long the data pipe must be silent after a finished read
                                # before its tail is considered done with (see drain_trailing())
IDENTITY_MAX = 142             # the self-description report is 142 bytes when the remote is idle
IDENTITY_SHORT = 64            # ... and 64 while it is busy (docs/01-protocol.md §7); behind the
                               # end of the short answer there is only 0x66 padding
BLOCK_CHUNK = 4096             # bytes per bulk transfer while the announced length is known
# The framed exchange (report(), read_region(), read_framed()) is new as of 2026-12-10 and has
# not been through the whole year of field behaviour the patient path has. If a remote ever
# answers it badly, this switch sends every program back to the proven sequence at once:
#
#     PRESTIGO_FRAMED=0 ./philips_prestigo_srt9320.py --info
#
FRAMED = not os.environ.get("PRESTIGO_FRAMED", "").startswith("0")

PROFILE_HEADER = bytes.fromhex("300001000200")     # one variant of the record marker - see
                                                   # find_slot_table for why the literal match
                                                   # is not enough any more
PROFILE_SIZE = 107                                 # bytes per profile record
DEVICE_TABLE_AT = 105        # reader coords: the numbered device table starts where the window
                             # head ends (the "UST Projektor" device-type record runs up to it)
DEVICE_COUNT_MAX = 40        # a count byte above this is not a count we trust
DEVICES_IN_MANUAL = 20        # "bis zu 20 verschiedene Geräte" (manual, chapter 1); the remote
                              # stores one 107-byte record per device and the reserved area in
                              # front of the activity table holds room for 19 numbered slots
READ_LIMIT_DEFAULT = 24576                         # bytes we are willing to read
DETAIL_LIMIT = 98_304                              # ... up to here when the button tables are
                                                   # wanted (they sit around 75,000)
FAST_ENOUGH = 512.0                                # B/s: only read deeper while it goes quickly
WINDOW_BYTES = 262_144       # the payload of record 3: one 256 KiB block, announced as 0x40000
STREAM_BYTES = WINDOW_BYTES + 4   # ... plus the four header bytes that come in front of it on
                                  # the wire, which is where the counting in this file starts
READ_LIMIT_MAX = STREAM_BYTES
REGION_LIMIT_MAX = 2_000_000       # ... but a region read may honestly be that big: the icon
                                   # database has been announced as 1,950,756 bytes


# The remote sends its data in two clearly different speeds: about 66 packets a second when it
# has rested, and exactly one packet per second after it has been read often the same day. Both
# are its own behaviour; what we can control is how long we wait for it, so this program waits
# for quiet instead of for a fixed number of seconds.
TYPICAL_SECONDS_PER_PROFILE = 2                     # profiles sit in the first ~2 kB

# What one run of the program has already learned. Lives in memory only: nothing is ever written
# to disk unless you ask for it with --backup or --make-keymap, and it is gone when the program
# ends. It exists so that asking for two things at once ("--info --show 2") reads the remote
# once instead of twice.
SESSION = {"key": None, "data": None, "phases": {}, "bytes": 0, "identity_shown": False,
           "origin": {"kind": "live"}, "detail": False, "announced": 0}


STOP = {"reason": ""}          # why the last read ended, for the message that follows it

CANCEL = {"asked": ""}         # "q" or "Ctrl+C" once the user has had enough: every read loop
                               # looks at this and stops where it is, keeping what arrived


def debug(msg):
    """A line for PRESTIGO_DEBUG=1 - decisions that are otherwise invisible."""
    if os.environ.get("PRESTIGO_DEBUG"):
        print(f"    [debug] {msg}", flush=True)


def phase(name, seconds):
    """Remember how long a step took, for --timing."""
    SESSION["phases"][name] = seconds

# Errors that mean "the remote has dropped off the bus" (it resets itself, see below).
GONE = {errno.ENODEV, errno.EPIPE, errno.ESHUTDOWN, errno.ENOTCONN, errno.EIO, errno.EINTR}


class DeviceGone(Exception):
    """Raised when the remote disappears during a transfer.

    Observed behaviour: the very first command frame sent to a remote that has been idle for
    a long time makes it reset and enumerate again about one second later. That is not
    damaging (nothing is ever written to its flash) and after the reset the same command
    sequence works - so the reader simply waits and tries again.
    """


# --------------------------------------------------------------------- helpers
# Since 2026-12-12 the default output is the data and the errors, and nothing else: the
# explanations that go with the values print only with --comment, and the extra detail
# (a device's every key, the raw table holes, ...) only with -v. Set from the arguments in
# main(); the command functions ask these two flags and never look at args themselves.
SHOW = {"comment": False, "verbose": False}


def say(msg=""):
    print(msg, flush=True)


def note(msg=""):
    """An explanation that goes with the data: printed with --comment, left out by default."""
    if SHOW["comment"]:
        say(msg)


def verb(msg=""):
    """Detail beyond what was asked for: printed with -v only."""
    if SHOW["verbose"]:
        say(msg)


def title(msg):
    say()
    say(msg)
    say("-" * len(msg))


def fail(msg, hint=""):
    say(f"  !! {msg}")
    if hint:
        say(f"     {hint}")
    return 1


def on_a_terminal():
    """Can we redraw one line in place? Only on a terminal - a pipe or a file gets plain lines."""
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


class Progress:
    """One line that updates itself: `reading 12,288 / 262,144 B  [##-------]  5%  48 kB/s  q`.

    What it replaces is the old `... 0 of 24,576 bytes`: printed on every pass of the loop, it
    filled the screen with the same line sixty times when a read answers nothing at all, and
    printed sixty lines for a two-second transfer when it answers normally. On a terminal this is
    the same information in one line that moves; redirected to a file or a pipe it degrades to a
    plain line every tenth of the way or every five seconds, so a log still shows what happened.

    It also listens for `q`, which stops the reading where it is and keeps the bytes that did
    arrive. Since 2026-12-11 that is a thing to warn about rather than advertise - a stopped
    transfer leaves the remote unable to send the next one - but a stuck 3 MiB read is worth
    stopping anyway, and `q`/Ctrl+C is how the user says so.
    """

    def __init__(self, what, total=0, quiet=False):
        self.what = what
        self.total = int(total or 0)
        self.got = 0
        self.started = time.monotonic()
        self.drawn_at = 0.0
        self.percent_at = -20
        self.line = ""
        self.quiet = quiet
        self.tty = on_a_terminal() and not quiet

    def __call__(self, got, total=None):
        self.update(got, total)

    def update(self, got, total=None):
        """Show where the reading is; returns True when the user has asked to stop."""
        self.got = int(got)
        if total:
            self.total = int(total)
        if self.tty:
            if self.key_pressed():
                CANCEL["asked"] = CANCEL["asked"] or "q"
            now = time.monotonic()
            if now - self.drawn_at >= 0.1:            # ten redraws a second is plenty
                self.draw()
        elif not self.quiet:
            pct = self.percentage()
            if (pct - self.percent_at >= 10 or time.monotonic() - self.drawn_at >= 5.0) \
                    and self.got:
                self.percent_at, self.drawn_at = pct, time.monotonic()
                left = f" of {self.total:,} bytes" if self.total else ""
                say(f"  {self.what}: {self.got:,} bytes{left}  ({self.rate() / 1024:.0f} kB/s)")
        return bool(CANCEL["asked"])

    def percentage(self):
        return 100.0 * self.got / self.total if self.total else 0.0

    def rate(self):
        return self.got / max(time.monotonic() - self.started, 0.001)

    def bar(self, width):
        """The bar itself, including when the total is not known yet."""
        if not self.total:
            return f"{self.got:,} bytes at {self.rate() / 1024:,.0f} kB/s"
        filled = int(round(width * min(self.percentage(), 100.0) / 100.0))
        return (f"{self.got:,} / {self.total:,} B  [{ '#' * filled }{'-' * (width - filled)}]"
                f" {self.percentage():3.0f}%  {self.rate() / 1024:,.1f} kB/s")

    def draw(self):
        try:
            columns = shutil.get_terminal_size((80, 24)).columns
        except Exception:
            columns = 80
        room = max(8, min(30, columns - len(self.what) - 42))
        text = f"  {self.what}  {self.bar(room)}"[:max(40, columns - 1)]
        print(f"\r{text}{' ' * max(0, columns - 1 - len(text))}", end="", flush=True)
        self.line = text

    def key_pressed(self):
        """`q` (or ESC) on the keyboard, without ever waiting for it."""
        try:
            if not sys.stdin or not sys.stdin.isatty():
                return False
            ready, _, _ = select.select([sys.stdin], [], [], 0)
            if not ready:
                return False
            ch = sys.stdin.read(1)
            return ch in ("q", "Q", "\x1b")
        except Exception:
            return False

    def finish(self, note=""):
        """End the line: the bar is replaced by what it came to."""
        if self.tty:
            print("\r" + " " * 79 + "\r", end="", flush=True)
        if note and not self.quiet:
            say(f"  {note}")


def pyusb():
    """Import the USB stack lazily so that --check and --help work without it."""
    import usb.core                                     # noqa: F401
    import usb.util                                     # noqa: F401
    import usb.backend.libusb1 as lusb1
    return usb, lusb1


# ----------------------------------------------------------------------- check
def cmd_check(_args):
    """Report whether the prerequisites are available."""
    say(f"Checking what is needed for the {PRODUCT_NAME} reader")
    say()
    ok = True

    v = sys.version_info
    good = (v.major, v.minor) >= (3, 9)
    mark = lambda g: "[ ok ]" if g else "[ -  ]"
    say(f"  {mark(good)} Python 3.9 or newer          (found {v.major}.{v.minor}.{v.micro})")
    ok &= good

    try:
        usb, lusb1 = pyusb()
        import importlib.metadata as md
        try:
            ver = md.version("pyusb")
        except Exception:
            ver = "?"
        say(f"  [ ok ] PyUSB library                   (version {ver})")
    except ImportError as e:
        say("  [ -  ] PyUSB library")
        say("            install it with:   python3 -m pip install pyusb")
        say(f"            (import error: {e})")
        return fail("PyUSB is required for --device, --info, --show and --backup")

    try:
        backend = lusb1.get_backend()
        if backend is None:
            raise OSError("libusb-1.0.so.0 not found")
        say("  [ ok ] libusb 1.0 backend              (the system USB library)")
    except Exception as e:
        say(f"  [ -  ] libusb 1.0 backend - {e}")
        say("            install it, on Fedora/RHEL:  sudo dnf install libusb1")
        say("            on Debian/Ubuntu:            sudo apt install libusb-1.0-0")
        ok = False

    present = find_device_path()
    if present:
        say(f"  [ ok ] {PRODUCT_NAME} is connected  ({VENDOR_ID:04x}:{PRODUCT_ID:04x} at {present})")
        if not can_open():
            say("  [NOTE] the device cannot be opened by this user account yet.")
            say("         One-time setup (as root):")
            rule = f'SUBSYSTEM=="usb", ATTR{{idVendor}}=="{VENDOR_ID:04x}", ATTR{{idProduct}}=="{PRODUCT_ID:04x}", MODE="0666"'
            say(f'           echo \'{rule}\' | sudo tee /etc/udev/rules.d/99-prestigo.rules')
            say("           sudo udevadm control --reload && sudo udevadm trigger")
            say("         ... or run once with sudo, or replug after the rule was added.")
    else:
        say(f"  [ -  ] no {PRODUCT_NAME} on the USB bus (plug it in to read it)")

    say()
    say("  All good - you can run --device, --info, --show and --backup." if ok and present else
        "  Fix the items above first, then run --check again.")
    return 0 if ok else 1


def find_device_path():
    """Look for the device in sysfs: no USB traffic, works without permissions."""
    for node in sorted(pathlib.Path("/sys/bus/usb/devices").glob("*/idVendor")):
        try:
            if node.read_text().strip() != f"{VENDOR_ID:04x}":
                continue
            if (node.parent / "idProduct").read_text().strip() != f"{PRODUCT_ID:04x}":
                continue
        except OSError:
            continue
        return node.parent.name
    return None


def can_open():
    """Can this user account open the device? Opens it and gives it straight back."""
    try:
        dev = open_device()
    except Exception:
        return False
    try:
        dev.get_active_configuration()
    except Exception:
        pass
    finally:
        close_device(dev)      # ... and release the interface again, or the next open
                                # in the same run finds it already claimed
    return True


def sysfs(attr):
    node = find_device_path()
    if not node:
        return None
    try:
        return (pathlib.Path("/sys/bus/usb/devices") / node / attr).read_text().strip()
    except OSError:
        return None


def sysfs_attrs(*attrs):
    """Read several attributes of the remote in one pass over sysfs, instead of one per call."""
    node = find_device_path()
    if not node:
        return [None] * len(attrs)
    base = pathlib.Path("/sys/bus/usb/devices") / node
    out = []
    for attr in attrs:
        try:
            out.append((base / attr).read_text().strip())
        except OSError:
            out.append(None)
    return out


# ------------------------------------------------------------------ USB access
def open_device(wait=0.0):
    usb, lusb1 = pyusb()
    end = time.monotonic() + wait
    while True:
        dev = usb.core.find(idVendor=VENDOR_ID, idProduct=PRODUCT_ID, backend=lusb1.get_backend())
        if dev is not None:
            break
        if time.monotonic() > end:
            raise LookupError(f"{PRODUCT_NAME} ({VENDOR_ID:04x}:{PRODUCT_ID:04x}) is not connected")
        time.sleep(0.4)
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except (NotImplementedError, usb.core.USBError):
        pass
    try:
        dev.set_interface_altsetting(interface=0, alternate_setting=0)
    except usb.core.USBError:
        pass
    usb.util.claim_interface(dev, 0)
    return dev


def close_device(dev):
    try:
        import usb.util
        usb.util.release_interface(dev, 0)
        usb.util.dispose_resources(dev)
    except Exception:
        pass


def device_is_streaming(dev, seconds=3.0):
    """Is the remote still sending profile data from an earlier read?

    Sending a command while it does that resets it, so we listen first; this sends nothing. The
    data channel answers the question - two packets means a stream, one quiet interval means it
    is idle - and we return as soon as either is true instead of always spending `seconds`.
    """
    packets = 0
    start = time.monotonic()
    last = prev = start
    wait = bulk_quiet()
    while time.monotonic() - start < seconds:
        try:
            data = dev.read(EP_BULK_IN, 64, timeout=IDLE_WAIT)
            if data:
                packets += 1
                last = time.monotonic()
                _note_spacing(last, prev)
                prev = last
                if packets >= 2:
                    return True
        except Exception as e:
            if getattr(e, "errno", None) in GONE:
                raise DeviceGone(str(e)) from None
            if getattr(e, "errno", None) not in (errno.ETIMEDOUT, errno.EAGAIN):
                break
        if time.monotonic() - last > wait:
            return False
    return packets >= 2


# Milliseconds an empty read may wait. This pyusb hands the number straight to libusb, so 150
# means 150 ms; the dev.timeout attribute it ignores, and a fraction like 0.15 becomes 0, which
# libusb reads as "wait forever" - that hung a read indefinitely and is worth remembering.
IDLE_WAIT = 50               # an empty read costs this long; every real wait is decided by the
                             # time limits below, not by this number
STREAM_WAIT = 20             # tighter still while a stream is running, on both channels


def try_read(dev, ep, size, timeout=None):
    """One non-fatal read: returns bytes, or None on 'nothing right now'.

    The timeout has to be handed to read() explicitly, in milliseconds: this version of pyusb
    ignores the dev.timeout attribute, which made every empty read a whole second long. Most of
    the waiting time of every command in this program was that second, and it also made the
    remote look slower than it is - much of the famous "one packet per second" is the PC
    hesitating, not the device. See also IDLE_WAIT: too small a number is read as "forever".

    Raises DeviceGone only when the remote has really left the bus.
    """
    try:
        return bytes(dev.read(ep, size, timeout=IDLE_WAIT if timeout is None else timeout))
    except Exception as e:
        if getattr(e, "errno", None) in GONE:
            raise DeviceGone(str(e)) from None
        return None


def frame(index, region=0, args=b""):
    """A command frame: byte 0 is the operation, byte 1 the region inside that operation.

    Measured 2026-12-10 on the vendor software (docs/08-vendor-capture.md): it always writes the
    whole 64 bytes, and it uses the second byte - region 6 for the icon index, region 2 for an
    800-byte block, region 0 for the window this program reads. A 16-byte frame is accepted too,
    which is all this program ever sent, but then byte 1 is always zero and the other 48 bytes of
    the remote's command buffer keep whatever the previous frame left in them.

    `args` are the bytes a region needs beyond its number. Exactly one region is known to want
    them: region 4, whose builder in `PSDeviceController.dll` (`0x10009a50`, vtable slot +0x80)
    puts six bytes on the stack -

        03 04 <A> <B> <V_hi> <V_lo>       two byte arguments and a 16-bit value, big-endian

    - and hands that to `UploadFile`, which is the same read path as every other region. The
    remote answers the plain two-byte form of `03 04` with status 0x63 and no length, which is how
    the arguments were shown to be required rather than merely optional (docs/09 §4).
    """
    body = bytes([index, region]) + bytes(args)
    if len(body) > FRAME_BYTES:
        raise ValueError(f"a frame holds {FRAME_BYTES} bytes, got {len(body)}")
    return body + b"\x00" * (FRAME_BYTES - len(body))


def send(dev, payload):
    """One command frame, or a trigger packet (which means 'execute')."""
    try:
        dev.write(EP_INT_OUT, payload if payload else [], 2000)
    except Exception as e:
        if getattr(e, "errno", None) in GONE:
            raise DeviceGone(str(e)) from None
        raise


def wait_for_quiet(seconds):
    """Wait until the remote has been silent on USB for a moment before we touch it again.

    Returns False if it is still streaming when the time is up - the caller then stops rather
    than writing into a running transfer, which is what resets the remote.
    """
    end = time.monotonic() + seconds
    quiet_since = None
    while time.monotonic() < end:
        time.sleep(0.5)
        try:
            dev = open_device(wait=2)
        except Exception:
            quiet_since = None
            continue
        data = try_read(dev, EP_BULK_IN, 64)
        close_device(dev)
        if data:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= 1.5:
            return True
    return quiet_since is not None


def restart_and_wait(dev, tries=3):
    """Stop a leftover data stream: clear the pipes first, reset the remote if that did not.

    The stream would otherwise run for a very long time (the exported area is large and the
    remote sends one packet per second), and writing commands while it runs resets the remote
    anyway. CLEAR_FEATURE(ENDPOINT_HALT) is what the vendor software does and it leaves the remote
    enumerated and quick; a reset is the controlled version of the reset the remote would give
    itself - it re-enumerates, and a freshly enumerated remote is idle and answers commands. The
    vendor software cannot choose the reset at all: its WinUSB wrapper has no control-transfer
    import (docs/01 §6 rule 1).
    """
    clear_pipes(dev, (EP_BULK_IN, EP_INT_IN, EP_INT_OUT))
    if not device_is_streaming(dev, 1.0):
        return dev
    for _ in range(tries):
        try:
            dev.reset()
        except Exception:
            pass
        close_device(dev)
        if not wait_for_return():
            return False
        try:
            dev = open_device(wait=10)
        except Exception:
            return False
        if not device_is_streaming(dev, 4.0):
            return dev
        say("    still streaming, resetting again ...")
    return False


def wait_for_return(seconds=30.0):
    """Wait until the remote has enumerated again after a reset."""
    end = time.monotonic() + seconds
    time.sleep(1.0)
    while time.monotonic() < end:
        if find_device_path() and can_open():
            time.sleep(1.0)                      # let it settle
            return True
        time.sleep(0.5)
    return False


def settle(dev, quiet=False):
    """Make sure the remote is idle before a command writes its first frame. Returns the handle.

    load_or_read() - the --info/--show/--backup path - has always done this; the --region,
    --regions and --report commands did not, and that is the one asymmetry between "every region
    after another in one run" (which works) and "one region per run" (which sometimes comes back
    empty): a frame written while the device is still producing the previous answer is what makes
    it reset (docs/01-protocol.md §6), and a transfer stopped by the host at its announced total
    can still have the device's tail in flight. Returns False when it would not settle.
    """
    try:
        if not device_is_streaming(dev):
            return dev
    except DeviceGone:
        return dev                          # it reset itself while we looked: the caller's
                                            # retry paths (or the next command) deal with that
    if not quiet:
        say("  The remote is still sending data from an earlier read - stopping that first.")
    fresh = restart_and_wait(dev)
    if not fresh:
        return False
    close_device(dev)
    return fresh


def collect_pending(dev, seconds=1.2):
    """Read what the device wants to send, both channels, until it is quiet."""
    out = bytearray()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        data = try_read(dev, EP_INT_IN, 16)
        if data:
            out += data
    return bytes(out)


def ask_identity(dev, sink):
    """Ask the remote for its self-description (operation 0): model, versions, battery.

    The framed exchange (see "framed exchanges" below) asks for it the way the vendor software
    does and reads the answer by its announced length: one round trip, 0.2 s. What used to be
    the whole procedure - select the record, execute it, search the endpoint for the model name,
    up to three times - is still there as the fallback, because a remote that has just been left
    mid-stream answers the *previous* selection first and needs the patient version.
    """
    body = report(dev, sink, OP_STATUS)
    rec = find_identity(bytes(body)) if body else None
    if rec:
        return rec
    for attempt in range(3):
        send_frame(dev, frame(OP_STATUS), sink)       # select record 0 = self-description
        send_frame(dev, b"", sink)                    # only now does it answer, so execute
        # and now wait for the record itself - by content, not by clock
        drain(dev, sink, 7.0 + 3.0 * attempt,
              until=lambda s: find_identity(bytes(s["int"])) is not None)
        rec = find_identity(bytes(sink["int"]))
        if rec:
            return rec
        if len(sink["bulk"]) > 128:
            return None                          # the remote started a data stream instead
    return find_identity(bytes(sink["int"]))


def find_identity(buf):
    """Locate the self-description record.

    The model string always sits four bytes into that record, so the record start is four
    bytes in front of the name - anchoring on the name itself avoids matching the end of the
    length header that precedes it.

    The record is NOT a fixed 64 bytes: the remote answers 142 bytes when it is idle and 64
    while it is busy (docs/01-protocol.md §7), and the fields behind byte 64 - the last storage
    counter and the vendor fingerprint - are only there in the long one. Cutting it at 64 was
    what made those fields read as filler.
    """
    i = buf.find(b"SRT9320")
    if i < 4 or i + 60 > len(buf):
        return None
    return buf[i - 4:min(len(buf), i - 4 + IDENTITY_MAX)]


# What we know about this remote's speed. "spacing" is the interval between packets on either
# channel, whichever we last watched; "bulk" is the data channel alone, which is the one that
# matters for reading and it is faster: the report channel is an interrupt endpoint the PC polls
# fifty times a second, so its 50 ms says more about USB than about the remote.
PACE = {"spacing": 0.0, "bulk": 0.0, "heard": False}
GATE = {"outstanding": False}  # whether a frame we sent is still waiting to be answered

FIRST_REPLY = 6.0              # the remote may take this long for its very first packet
FIRST_GATE = 0.8               # frame spacing to keep while it has not answered the last frame
IDLE_GATE = 0.4                # ... and this when nothing is outstanding and it was just quiet

BULK_QUIET = 1.2               # the remote is "idle" when EP2 has been silent this long
MAX_BULK_QUIET = 1.2
INT_QUIET = 0.35               # ... and has taken its report away when EP1 has been this long


def stream_end_after():
    """How long silence means 'that was the last packet'.

    It has to be longer than the remote's own packet interval, which is around a millisecond
    when it streams fast and about a second when it is in its slow mood, so the threshold
    follows what we measured instead of being a fixed count of reads.
    """
    return max(2.5, 4.0 * (PACE["bulk"] or PACE["spacing"] or 0.25))


def bulk_quiet():
    """How long EP2 must be silent before we dare to send a frame.

    It has to be longer than one packet interval, or a stream that is running at one packet per
    second would look idle and the frame we then send would reset the remote. The first time we
    cannot know that yet, so the first gate waits the full second and a half; once the speed is
    measured, a quick remote is not held up by it.
    """
    spacing = PACE["bulk"] or PACE["spacing"]
    if not spacing:
        return MAX_BULK_QUIET
    return min(MAX_BULK_QUIET, max(0.25, 3.0 * spacing))


def quiet_window():
    """How long to wait for data that may still come, while draining.

    The remote sends about 66 packets a second when it feels like it and exactly one packet per
    second after it has been read often, so a fixed pause is either a waste of time or too short
    to be safe. Three packet intervals, never less than 0.6 s, never more than 2.5 s.
    """
    spacing = PACE["bulk"] or PACE["spacing"]
    if not spacing:
        return 1.20                             # not measured yet: be cautious the first time
    return min(2.5, max(0.6, 3.0 * spacing))


def _note_spacing(now, then, bulk=False):
    """Remember how fast the remote is sending, so the next pause fits this particular reading.

    Only ever call this with the times of two packets that actually arrived: the interval between
    two failed reads says something about us, not about the remote, and using that made the remote
    look like it sent one packet per 53 ms when it really sends one every 22.
    """
    PACE["heard"] = True
    GATE["outstanding"] = False             # it answered whatever we had asked it for
    gap = now - then
    if not (0.002 < gap < 2.0):
        return
    key = "bulk" if bulk else "spacing"
    old = PACE[key]
    PACE[key] = gap if not old else 0.6 * old + 0.4 * gap
    if bulk and not PACE["spacing"]:
        PACE["spacing"] = gap


def read_round(dev, sink, watch, bulk_wait, int_wait, stop=None):
    """One round of reading: everything the data channel has to give, then one look at EP1.

    The order is the whole point and it is measured, not stylistic. Taking a single packet from
    each channel in turn means every 64 data bytes cost the wait for a report that is not coming,
    which held the window to 2.9 kB/s. Draining the data channel first delivers the same window in
    5.4 s (48 kB/s, near what full-speed USB allows), and the report channel, which has nothing to
    send during a transfer anyway, is looked at once per round - the remote never notices.
    """
    got_bulk = False
    if EP_BULK_IN in watch:
        while True:
            data = try_read(dev, EP_BULK_IN, 64, timeout=bulk_wait)
            if not data:
                break
            sink["bulk"] += data
            got_bulk = True
            if stop is not None and stop():
                break                           # we have what we came for; leave the rest queued
    got_int = False
    if EP_INT_IN in watch:
        data = try_read(dev, EP_INT_IN, 16, timeout=int_wait)
        if data:
            sink["int"] += data
            got_int = True
    return got_bulk, got_int


def drain(dev, sink, seconds, watch=(EP_BULK_IN, EP_INT_IN), until=None, first=False,
          patience=FIRST_REPLY, int_wait=IDLE_WAIT):
    """Read the endpoints, keep everything that arrives, and leave as early as is safe.

    `until` is how we wait for the answer we asked for instead of for a fixed number of seconds:
    it is called with the sink and, once it says yes, we return. `first` returns after a single
    packet, which is all a record selection ever answers with. Everything received is kept,
    because the first kilobytes are where the device table lives.

    Leaving early is only allowed after the queue is empty again: a reply we found in the first
    bytes can still have the rest of itself on its way, and writing the next frame while that is
    still queued is what resets the remote. So an early exit is always followed by a flush.
    """
    start = time.monotonic()
    last = start
    seen = 0
    early = False
    int_at_start = len(sink["int"])
    while time.monotonic() - start < seconds:
        bulk_before = len(sink["bulk"])
        # "first" means one report packet is the whole answer, so that is what ends the round -
        # not "any data at all", which would already be true of the window from an earlier record
        stop = (lambda: len(sink["int"]) > int_at_start) if first else \
            (lambda: until(sink) if until else False)
        got_bulk, got_int = read_round(dev, sink, watch, IDLE_WAIT, int_wait, stop=stop)
        now = time.monotonic()
        if got_bulk or got_int:
            if got_bulk:
                seen += (len(sink["bulk"]) - bulk_before + 63) // 64
            if got_int:
                seen += 1
            _note_spacing(now, last, bulk=got_bulk)
            last = now
        if (first and seen) or (until is not None and until(sink)):
            early = True
            break
        if not (got_bulk or got_int):
            if not seen and now - start > patience:
                break                           # it never started answering this one
            if seen and now - last > quiet_window():
                break                           # it answered and has stopped
    if early:
        # only the report channel is flushed: the data channel is the stream we are reading on
        # purpose, and emptying it here would swallow the very bytes the reader is after
        flush_pending(dev, sink, (EP_INT_IN,))
    return seen


def flush_pending(dev, sink, watch=(EP_INT_IN,), cap=2.5):
    """Take whatever of the report is still on its way, before anything else is sent."""
    quiet = max(0.45, 1.6 * (PACE["bulk"] or PACE["spacing"] or 0.2))
    start = time.monotonic()
    last = start
    while time.monotonic() - start < cap:
        busy = False
        for ep, size, key in ((EP_BULK_IN, 64, "bulk"), (EP_INT_IN, 16, "int")):
            if ep in watch:
                data = try_read(dev, ep, size)
                if data:
                    sink[key] += data
                    busy = True
        now = time.monotonic()
        if busy:
            _note_spacing(now, last)
            last = now
        elif now - last > quiet:
            return


def drain_trailing(dev, sink, seconds=TRAILING_QUIET + 0.5, cap=1 << 16):
    """After a committed transfer is complete, take anything the data pipe still has coming.

    The reader stops at the announced total, but the remote may still have a packet or two in
    flight - and bytes left in the pipe are the FIRST thing the next command reads on it, where
    they are not its answer: they land in the next read's length header and make a healthy
    transfer look like the stuck state of docs/01 §6 rule 8. Consuming them here keeps the next
    command clean, and reporting what was found turns an invisible anomaly into a number: stray
    bytes after a complete transfer are the fingerprint of the state that blocks the next one.
    """
    stray = 0
    start = last = time.monotonic()
    quiet = min(seconds, TRAILING_QUIET)
    while time.monotonic() - start < seconds:
        got = try_read(dev, EP_BULK_IN, 64)
        now = time.monotonic()
        if got:
            stray += len(got)
            sink["bulk"] += got
            last = now
            if stray >= cap:
                break
        elif now - last > quiet:
            break
    SESSION["trailing"] = stray
    if stray:
        debug(f"drain_trailing: {stray} bytes arrived after the announced total")
    return stray


POWER_CYCLE = ("take its power out for 10 seconds: this remote runs on its own supply, so a USB "
               "replug does not reset its CPU")


def stop_stream(dev, announced, got=0, leave_it=False):
    """End a region read that is not going to be finished - and admit what that costs.

    Measured on the remote on 2026-12-11, in one sitting, in this order:

      * three announced blocks read to their end: all three arrived, back to back (262,144 bytes
        at 60 kB/s, then 9,264, then 800);
      * one block stopped 2,000 bytes into its announced 262,144: from then on the remote answered
        every command on the report channel and sent no data at all, for any region;
      * `GET_STATUS(ENDPOINT)` on all four endpoints: nothing halted, on either side - the pipe
        you can see is fine, which is what makes the refusal so confusing;
      * `CLEAR_FEATURE(ENDPOINT_HALT)` on the data pipe, the deepest recovery the vendor software
        has (its WinUSB wrapper imports no control transfer, so it cannot reset the device at all:
        docs/01 §6 rule 1): the next read still returned 0 bytes;
      * `dev.reset()`, SET_CONFIGURATION and a fresh command sequence: still 0 bytes. The remote
        keeps answering operation 0 with its self-description, so it is alive and talking;
      * the owner taking the battery out for ten seconds: everything reads again, first try.

    What that points to is the bulk IN data toggle being out of step, or the device's own send
    task waiting for a host that already went away - either way a state a host-side reset does not
    reach, because the remote's firmware keeps it across a USB reset and only a power-on clears it.

    So this function no longer pretends there is a recovery to perform. It reports what is running
    and says what will actually mend it; the honest answer is that the program must not get here,
    which is why a region read now always takes its announced block to the end.

    Returns (words, dev). `dev` is the handle to use afterwards, unchanged - nothing here can
    change it any more.
    """
    if not announced or got >= announced:
        return "", dev                          # nothing was announced, or we took it all
    clear_pipes(dev, (EP_BULK_IN,))              # measured useless; it is still what the vendor does
    if leave_it:
        return ("leaving the transfer running: it is the reading that was stopped, not the pipe"), dev
    return (f"nothing that can be done over USB: {got:,} of {announced:,} bytes arrived and the "
            f"remote will not start another transfer until its power is cycled ({POWER_CYCLE})",
            dev)


def stop_leftover_stream(dev, buf):
    """If we stopped reading the data window early, the remote is left unable to send anything.

    `buf` starts with the announced window length, so it says how much was on its way; four of
    those bytes are the length itself, which is why the comparison is against len(buf) - 4.
    """
    if len(buf) < 4 or not buf.startswith(WINDOW_HEADER):
        return "", dev                          # no window, nothing running
    return stop_stream(dev, struct.unpack_from("<I", buf, 0)[0], max(0, len(buf) - 4))


def wait_before_write(dev, sink):
    """Hold back until the remote is quiet enough to be written to, and keep what arrives.

    This is the one place the protection rules of docs/01-protocol.md §6 live: a frame written
    while the remote is still producing the previous answer is what makes it reset itself, so
    both ways of asking (send_frame() and report()) come through here and neither decides on its
    own how long "quiet" is.
    """
    wait = bulk_quiet()
    # A frame sent while the remote is busy producing the previous answer is what resets it, so
    # how long we hold back depends on whether an answer is still owed to us. Nothing owed, and
    # the channels were just quiet, means there is nothing to collide with.
    floor = FIRST_GATE if GATE["outstanding"] and not PACE["heard"] else \
        (wait if GATE["outstanding"] else IDLE_GATE)
    start = time.monotonic()
    last_bulk, last_int = start, start
    while True:
        data = try_read(dev, EP_BULK_IN, 64)
        now = time.monotonic()
        if data:
            sink["bulk"] += data
            if last_bulk > start:
                _note_spacing(now, last_bulk)
            last_bulk = now
        if take_reports(dev, sink):
            now = time.monotonic()
            if last_int > start:
                _note_spacing(now, last_int)
            last_int = now
        if (now - last_bulk > wait and now - last_int > INT_QUIET and now - start >= floor):
            break
        if now - start > 4 * max(wait, floor):
            break                                # bounded, whatever it does


def send_frame(dev, payload, sink):
    """The one place that writes to the remote, and the reason it does not reset.

    Writing a frame while the remote is still sending its data stream is what makes it reset, so
    before every write we wait until the data channel (EP2) has been quiet and the command
    channel (EP1) has been taken empty. Waiting for EP1 alone would be far too cautious: a report
    there is exactly what we are waiting for between the frames.
    """
    wait_before_write(dev, sink)
    GATE["outstanding"] = True                   # from here it owes us an answer
    send(dev, payload)


# ------------------------------------------------------------ framed exchanges
#
# The code above answers "did the report arrive?" by looking at the bytes that came in, because
# for a long time that was all we had. The capture of the vendor software
# (docs/08-vendor-capture.md) shows what the remote actually says, and it is plainer: every
# answer starts with a packet of four bytes holding the length of what follows. A command is:
#
#     clear the two command pipes          CLEAR_FEATURE(ENDPOINT_HALT) - its own recovery
#     write the 64-byte frame              operation in byte 0, region inside it in byte 1
#     wait a moment, write one 0x00 byte   a short packet: "execute"
#     read 4 bytes                         a short packet: how long the answer is
#     read that many bytes                 the answer, padded out to the packet with 0x66
#     (operation 3 then does the same on EP2 again, with the block the report just announced)
#
# That is worth more than the speed, though the speed is welcome - 0.2 s for the self-description
# where the search loop needed 3.4 s. It answers the hardest question in this file, "is it still
# thinking or is it finished", with a number instead of a guess, and every self-reset on
# 2026-12-09 came from getting that guess wrong (docs/01-protocol.md §6, rule 6).


def clear_pipes(dev, endpoints=CLEAR_HALT_ENDPOINTS):
    """CLEAR_FEATURE(ENDPOINT_HALT) on the endpoints: the deepest recovery the vendor software has.

    `WinUsbWrapper.dll` imports `WinUsb_ResetPipe` and `WinUsb_AbortPipe` and no
    `WinUsb_ControlTransfer` at all, so a pipe reset is the strongest thing the shipped program can
    do to a stuck transfer - it has no way to reset the device (docs/01 §6 rule 1). That costs about
    7 ms here, and it repairs the data-toggle state a transfer we stopped half way through leaves
    behind - which is the state this program used to answer with a full USB reset, a
    re-enumeration of about a second and a half after which the remote answers in its "just
    plugged in" mood. Try this before reset(): the reset is the last move, not the first one.

    Measured on 2026-12-11, both of those claims about stuck transfers are too generous: on a
    remote that had been left mid-block, `clear_halt(0x82)` returned without complaint,
    `GET_STATUS(ENDPOINT)` said "not halted" before and after, and the next read still delivered
    0 bytes - and `dev.reset()` did not do better either (docs/01 §6.3). Keep calling it, because
    it is what the vendor does before a command and it is free; do not expect it to rescue a
    strangled read, because nothing can (docs/01 §6 rule 8).
    """
    cleared = []
    for ep in endpoints:
        try:
            dev.clear_halt(ep)
            cleared.append(ep)
        except Exception as e:                    # a simulated device may not implement it at all
            debug(f"clear_halt({ep:#04x}) did nothing: {e.__class__.__name__}")
    return cleared


def transfer_wait(size, spacing=None):
    """How long one transfer of `size` bytes may take, in the milliseconds libusb wants.

    libusb finishes a transfer as soon as the buffer is full or the device sends a short packet,
    so this number only decides how long we wait when the device has fallen silent - which is
    exactly when it should not be reached too early: eight times the packet interval we have
    measured, whatever that interval turned out to be.
    """
    spacing = spacing or PACE["bulk"] or PACKET_SECONDS
    packets = max(1, (size + 63) // 64)
    return int(min(60_000.0, max(500.0, 8.0 * spacing * packets * 1000)))


def read_framed(dev, sink, key, ep, wait=REPLY_WAIT, max_length=1 << 20, chunk=BLOCK_CHUNK,
                cap=0, stop=None, progress=None, header=True, up_to=0, first_wait=None):
    """Take one or more [u32 length][payload] frames off `ep`, keeping every byte in sink[key].

    Returns (promised, payload, complete). `promised` is the total that was announced: the frame's
    own length, or `up_to` when the caller knew beforehand how big the whole answer is. The length
    bytes land in the sink as well, because the window's own first four bytes are what
    `read_target()` looks for. `complete` is False when the reading stopped early - cancelled,
    capped, or left quiet by the device - and the difference to `promised` is then what it still
    owes us. That difference is the difference between a finished transfer and a stranded one,
    which on this device is the difference that matters (docs/01 §6 rule 8).

    Three things this had wrong until it was measured against the remote on 2026-12-11, each of
    which read a live transfer as an empty one:

      * the frame is taken from the pipe in units of one full packet (64 bytes here, the
        endpoint's own maximum). Asked for four bytes, the host controller takes the first four
        of a packet and throws the other sixty away - the packet is not a queue we can sip
        from, it is the unit a transfer is delivered in. `header` says whether this endpoint
        frames its answers at all: the reports on the interrupt pipe are announced by a
        separate four-byte packet first.
      * a return that is shorter than what was asked for is not the end of the payload. It only
        means this one transfer could not be filled; libusb ends a bulk transfer at the buffer
        limit just as happily as at a short packet. Only an empty read means the device stopped.
      * **a big region is not one frame.** `03 05` announces 3,145,728 bytes in its report and
        delivered a bulk frame headed 65,536. A reader that stops at the end of the first frame
        has stopped 3 MiB short of what the remote committed to, mid-transfer - the one thing it
        never recovers from without a power cycle. `up_to` is the total from the report: while it
        is not reached, another header is read and its payload appended.

    With `header=False` nothing is announced and the answer is whatever arrives before it falls
    silent; the returned length is then simply what did arrive.
    """
    packet = 64
    silence = stream_end_after() if ep == EP_BULK_IN else max(0.5, 8 * (PACE["spacing"] or 0.02))
    # between frames - and at the end of an answer - the remote may take the same pause it takes
    # every 1,023 packets (docs/08 §6). Ending on a shorter one strands a block.
    frame_wait = max(8.0, 4 * silence)
    promised = 0
    length = 0                              # what the last frame header announced; 0 until one
                                            # has actually been read (see the return at the end)
    headerless = False                      # set when a committed transfer arrives without frame
                                            # headers - then the report's total is the only length
                                            # that matters and the rest is read raw (see below)
    body = bytearray()
    now = time.monotonic()
    last = began = waited = now     # last byte seen / whole reading / this frame's waiting budget
    # An answer is expected to be exactly what was announced and then stop. Following a second
    # header can only go on while the device really is sending, so the whole reading also gets a
    # wall-clock bound of its own: twenty times the packet interval per announced byte, floor 30 s,
    # ceiling 10 min. Without it, a pipe that keeps handing over bytes - a simulated device that
    # repeats, or a remote stuck in a loop - never lets the reading end.
    overall = min(600.0, max(30.0, (up_to or max_length) * PACKET_SECONDS * 20))
    while True:
        if CANCEL["asked"]:
            STOP["reason"] = f"you stopped it ({CANCEL['asked']})"
            break
        if time.monotonic() - began > overall:
            STOP["reason"] = (f"it was still sending {(time.monotonic() - began):.0f} s after "
                              f"{promised or up_to:,} announced bytes")
            debug(f"read_framed stopped at the overall bound: {len(body):,} of {up_to or promised:,}")
            break
        length = max_length
        if header and not headerless:
            head = b""
            seen = now
            sink_mark = len(sink[key])     # where this frame's bytes start in the sink
            while len(head) < 4:
                now = time.monotonic()
                # Three waits, because there are three different questions:
                #   `first_wait` - "is an answer on this pipe at all?" One unanswered question
                #                  should cost half a second, not wait x attempts x trigger forms
                #                  (which is how a --regions run could sit for 14 seconds);
                #   `wait`       - "finish what has started": a report arrives as a length packet
                #                  and a payload packet about 100 ms apart, and each of those gets
                #                  its own patience, measured from the last byte of this header;
                #   `frame_wait` - "is the *next* frame of a framed block coming?", which has to
                #                  outlive the remote's one-second pauses (docs/08 §6).
                if now - last > frame_wait or (now - seen > wait) \
                        or (not head and now - waited > (wait if first_wait is None else first_wait)):
                    return promised, bytes(body), False
                got = try_read(dev, ep, packet)
                now = time.monotonic()
                if got:
                    need = 4 - len(head)
                    head += got[:need]
                    if len(got) > need:
                        body += got[need:]        # payload bytes riding in the header's packet
                        sink[key] += got[need:]
                    last = seen = now
                    if len(got) < packet and len(head) >= 4:
                        break                     # that packet closed itself; the header is complete
                elif head:
                    break                         # part of a length, and nothing further coming
            if len(head) != 4:
                if head:
                    sink[key] += head
                return promised, bytes(body), False
            sink[key] += head
            if len(sink[key]) > sink_mark + 4:
                # Payload rode in the header's packet: the sink took those bytes BEFORE the
                # head, but on the wire the head came first. Put it back in front, so the sink
                # holds the transfer in the order it arrived - the headerless branch below
                # relies on that, and a window that arrives rotated parses to nothing.
                s = sink[key]
                del s[len(s) - 4:]
                s[sink_mark:sink_mark] = head
            length = struct.unpack_from("<I", head, 0)[0]
            if not 0 < length <= max_length:
                if up_to and ep == EP_BULK_IN and len(body) < up_to:
                    # The remote sometimes leaves the frame header out of a transfer altogether:
                    # the payload simply starts (measured 2026-12-12 - region 6, five requests in
                    # a row from an empty pipe: the report announced 9,264 and the pipe delivered
                    # exactly 9,264 payload bytes with no header before them). The report is the
                    # commitment, so its total is the only length that matters: take the four
                    # bytes that looked like a length - and the rest of that packet - as payload,
                    # and read the remainder raw until the announced total is in.
                    debug(f"{ep:#04x} started a transfer with no frame header (first bytes are "
                          f"not a length: {length:,}); reading to the report's {up_to:,} instead")
                    body[0:0] = head                 # those four bytes are payload - and they
                                                     # came FIRST on the wire, before the bytes
                                                     # that rode in the same packet: prepend
                    # The sink holds the payload now, in wire order - but the reader's
                    # coordinates (find(WINDOW_HEADER), the count byte at 4, the table at 105)
                    # assume the length header a framed transfer would have put in front. A
                    # headerless transfer gets that header here, synthesized from the report's
                    # total, so both framings read identically downstream.
                    sink[key][sink_mark:sink_mark] = struct.pack("<I", up_to)
                    headerless = True
                    SESSION["framing"] = "headerless"
                    promised = up_to
                else:
                    # a report we never finished reading can land here; keep the bytes for the
                    # search
                    debug(f"{ep:#04x} sent {length:,} where a length belongs, which is not one")
                    return promised, bytes(body), False
            else:
                if body:
                    debug(f"{ep:#04x} announced another frame, {length:,} bytes")
                promised += length
        if headerless:
            length = max(0, up_to - len(body))    # the whole remainder is one raw frame
            if not length:
                break
        # What this frame may take: its own announced length, but never past the total the report
        # committed to - `up_to` is the WHOLE region, and a region that arrives as several frames
        # (region 5: 48 frames of 65,536) must be followed frame by frame until that total is in -
        # and never past `cap`, the total the caller named with --limit, if it named one.
        want = length if not up_to else min(length, up_to - len(body))
        if cap:
            want = min(want, cap - len(body))
        stop_at = len(body) + want                # payload bytes at the end of this frame
        now = time.monotonic()
        last = waited = now                       # fresh budget for each frame of the answer
        while len(body) < stop_at:
            if CANCEL["asked"]:
                STOP["reason"] = f"you stopped it ({CANCEL['asked']})"
                break
            if time.monotonic() - last > silence:
                break                             # it stopped sending before its announced length
            size = max(packet, min(chunk, stop_at - len(body))) if header else chunk
            got = try_read(dev, ep, size, timeout=transfer_wait(size))
            now = time.monotonic()
            if progress:
                # every pass, not only when something arrived: that is what keeps a stalled
                # transfer visibly stalled, and what notices a `q` while nothing is coming
                if progress(len(body), up_to or length):
                    CANCEL["asked"] = CANCEL["asked"] or "q"
            if not got:
                if not header:
                    break                         # an unannounced read ends when it goes quiet
                continue                          # `silence` is what decides when enough is enough
            body += got
            sink[key] += got
            if ep == EP_BULK_IN and len(got) > packet:
                _note_spacing(now, last, bulk=True)      # per packet, not per transfer
            last = now
            if len(got) < size and len(got) < packet:
                break                        # a short packet: this transfer is over
            if stop is not None and stop():
                break
        if not header:
            return len(body), bytes(body), True
        if stop is not None and stop():
            break
        if CANCEL["asked"]:
            break
        # Is this the end? The frame must be complete (body at stop_at), AND whatever this
        # reading is after must be in: the whole region when `up_to` says how big it is, or the
        # --limit the caller named (`cap`, which is the one deliberate exception to finishing a
        # block - what it leaves behind is reported by stop_stream(), not read on as garbage
        # frames). With `up_to` and no cap, a complete frame is NOT the end: the next header
        # follows until the announced total is in.
        target = cap or up_to or stop_at
        if len(body) >= stop_at and len(body) >= target:
            break
        if time.monotonic() - last > frame_wait:
            break                            # the next frame of the answer never started
    if not header:
        return len(body), bytes(body), True
    if up_to:                       # the report knew the real size; frames were a detail of the pipe
        return promised, bytes(body), len(body) >= up_to
    # `length` is 0 when no frame header was ever read (cancelled before the first one): then
    # nothing arrived, and "complete" would be a lie.
    return promised, bytes(body), bool(length) and len(body) >= min(length, cap or length)


def take_reports(dev, sink, wait=0):
    """Take every report that is already on its way, whole, so the channel stays in step.

    Reading a report in 16-byte pieces is what the interrupt endpoint asks for, but it leaves the
    rest of it in the pipe - and the next thing we read there is the four-byte length of the
    answer, which then looks like payload. So the framed path drains whole reports here instead.
    """
    took = 0
    while True:
        # first_wait=0: this is a drain, not a question. It performs exactly one read per pass and
        # comes back if the pipe is empty - the patience for an answer that has not started at all
        # belongs to report(), which is the one that asked for it.
        length, payload, done = read_framed(dev, sink, "int", EP_INT_IN, wait=wait,
                                            max_length=REPLY_LIMIT, first_wait=0)
        if not payload:
            return took
        took += 1
        wait = 0                                  # after the first one, only what is queued


def report(dev, sink, opcode, region=0, wait=REPLY_WAIT, tries=2, args=b"", first_wait=None):
    """One command and its answer, framed the way the vendor software frames it.

    Returns the report payload, or None when the remote did not answer this way at all - the
    caller then falls back to the patient content search above. Nothing here writes into the
    remote's memory: operation 0x02 is refused at the door of this function. The program's one
    writer is cmd_upload_user_data (docs/15), which does not come through here.
    With PRESTIGO_FRAMED=0 in the environment this returns at once and the whole program uses the
    sequence it used before the capture was analysed. `args` are the extra command bytes a region
    may need (frame()); region 4 is the one that does.
    """
    if opcode == OP_PREPARE:
        raise ValueError(f"refusing to send operation {OP_PREPARE:#04x}: that writes to the remote")
    if not FRAMED:
        return None
    for attempt in range(tries):
        wait_before_write(dev, sink)
        clear_pipes(dev)
        send(dev, frame(opcode, region, args))
        time.sleep(TRIGGER_DELAY)
        GATE["outstanding"] = True
        for trigger in (TRIGGER, TRIGGER_ALT):    # one zero byte, or the zero-length packet
            length, payload, done = _trigger_and_read(dev, sink, trigger, opcode, wait, first_wait)
            if payload and done:
                GATE["outstanding"] = False
                if payload[0] != opcode:
                    debug(f"asked for operation {opcode:#04x} and it answered {payload[0]:#04x}"
                          f" - that is the answer to what we asked for before it")
                return payload
            if payload:
                debug(f"operation {opcode:#04x} region {region} answered {len(payload)} of "
                      f"{length} bytes")
        debug(f"operation {opcode:#04x} region {region} stayed silent")
    return None


def _trigger_and_read(dev, sink, trigger, opcode, wait, first_wait=None):
    try:
        send(dev, trigger)
    except DeviceGone:
        raise                                    # the remote reset itself: the caller knows best
    except Exception as e:
        debug(f"the trigger {trigger!r} was refused ({e}); trying the other one")
        return 0, b"", False
    return read_framed(dev, sink, "int", EP_INT_IN, wait, first_wait=first_wait,
                       max_length=REPLY_LIMIT)


def read_region(dev, sink, region=REGION_WINDOW, limit=0, progress=True, stop=None,
                wait=REPLY_WAIT, meter=None, cap_at_limit=False, args=b""):
    """Read one data region: ask for it, take the length the report announces, read that.

    Returns (announced, bytes, complete) or None when the remote did not answer the command.
    `limit` is only applied when `cap_at_limit` is set, which is the caller saying "the user named
    this number": stopping a transfer short is not a free saving any more, because an unfinished
    block leaves the remote unable to send the next one until it is reset (stop_stream()).

    The report of the last call is kept in SESSION["last_report"], because the status byte in it
    is the only answer the remote gives when it *refuses* a region: region 4, for instance,
    replies `03 63 00 00 00 00` to the two-byte command and expects the four extra bytes the
    vendor's own builder puts on them (docs/09-vendor-binaries.md §4).
    """
    body = report(dev, sink, OP_READ, region, wait=wait, args=args)
    SESSION["last_report"] = body
    if not body or len(body) < 6 or body[0] != OP_READ:
        return None
    status = body[1]
    announced = struct.unpack_from("<I", body, 2)[0]
    SESSION["last_status"] = status
    if not announced:
        debug(f"region {region} announced nothing (status {status:#04x})")
        if status:
            STOP["reason"] = f"the remote refused region {region} with status {status:#04x}"
        return announced, b"", True
    SESSION["announced"] = announced
    SESSION["framing"] = "framed"
    own = meter is None
    if own and progress:
        meter = Progress(f"region {region}")
    cap = limit if cap_at_limit else 0
    try:
        # `up_to=announced`: the report states the size of the WHOLE region, and a large region
        # arrives as several length-headed frames (region 5 announced 3,145,728 and sent frames of
        # 65,536). Stopping at the end of the first frame would leave 3 MiB owing. And a transfer
        # may also arrive WITHOUT its frame header at all (measured 2026-12-12): read_framed then
        # reads to the report's total raw - the report is the commitment either way.
        length, payload, done = read_framed(dev, sink, "bulk", EP_BULK_IN, wait=COMMITTED_START,
                                            max_length=announced, cap=cap, stop=stop,
                                            progress=meter if progress else None,
                                            up_to=announced)
    finally:
        if own and meter:
            meter.finish()
    if not length:
        return None
    if not done and len(payload) < length and not STOP["reason"]:
        STOP["reason"] = f"it announced {length:,} bytes and sent {len(payload):,}"
    if done and not cap:
        # Bytes arriving after the announced total are stray (drain_trailing): consume them now,
        # so the next command on this pipe starts clean instead of reading them as a length.
        drain_trailing(dev, sink)
    return length, payload, done


def region_sizes(body):
    """The length a read report announces, or 0 when the report is not a read answer."""
    if not body or len(body) < 6 or body[0] != OP_READ:
        return 0
    return struct.unpack_from("<I", body, 2)[0]


def region_header(dev, sink, region, wait=1.5, drain=True, meter=None, args=b""):
    """Ask for one region, and either take the whole block or leave with only the announcement.

    A read is answered twice: first with a report that names the region and states how many bytes
    are coming, then with the bytes themselves. `drain` decides what happens to the second answer.

    It defaults to True, and that is not politeness: a block that is announced and then left
    half-sending puts the bulk pipe's data toggle out of step, after which the remote answers every
    command and sends no data at all until its power has been cycled (measured on
    2026-12-11, see stop_stream()). A listing that drains what it asked for therefore costs time
    and nothing else, and a listing that does not costs the next read of the day.

    Returns (announced length, the raw report, the bytes this command delivered, the handle to use
    afterwards), with announced 0 and body None when it stayed silent. The byte count is this
    command's own answer rather than the sink's growth: bytes from a transfer somebody else left
    running arrive on the same pipe and also land in the sink, and counting them made a listing of
    a refusing remote look like a successful read.
    """
    body = report(dev, sink, OP_READ, region, wait=wait, tries=1, args=args)
    if not body:
        return 0, None, 0, dev
    announced = region_sizes(body)
    taken = 0
    if announced and drain:
        _, payload, done = read_framed(dev, sink, "bulk", EP_BULK_IN, wait=COMMITTED_START,
                                       max_length=announced, progress=meter, up_to=announced)
        taken = len(payload)
        if done:
            drain_trailing(dev, sink)      # stray bytes after a complete transfer poison the
                                           # next read's length header; consume them here
    elif announced:
        _, dev = stop_stream(dev, announced, 0)
    return announced, body, taken, dev


def hex_dump(data, per_line=16, at=0):
    """The bytes as lines an adult can compare by eye: offset, hex, and the printable version."""
    out = []
    for off in range(0, len(data), per_line):
        row = data[off:off + per_line]
        text = "".join(chr(c) if 32 <= c < 127 else "." for c in row)
        out.append(f"      {at + off:06x}  {' '.join(f'{c:02x}' for c in row):<{per_line * 3 - 1}}"
                   f"  {text}")
    return out



def arm_records(dev, sink, indexes):
    """Ask the remote for the data window, and report whether it started sending.

    Measured 2026-12-09: after the self-description record the remote starts the window when it
    is asked for record 3 straight away - walking records 1 and 2 first is not needed, and it
    costs about three seconds of patience. The long way round is still what we fall back on,
    because it is the sequence every version of this program has used successfully.

    Operation 2 is not one of the records, whatever the number says: it is the command that
    announces a download, and the reason this program has a rule about it (docs/01-protocol.md
    §6). Asking for a "record 2" therefore means asking for the write operation, so it is refused
    here rather than filtered by the caller - the record walk must never produce the write,
    whatever a caller lists. (The one sanctioned writer, --upload-user-data, does not go through
    this function; docs/15.)
    """
    if OP_PREPARE in indexes:
        raise ValueError(f"refusing to send operation {OP_PREPARE:#04x}: that writes to the remote")
    for index in indexes:
        send_frame(dev, frame(index), sink)                       # select record: no answer yet
        send_frame(dev, b"", sink)                                # the zero-length packet executes
        if index < 3:
            drain(dev, sink, 3.0, first=True)                     # its report
        else:
            drain(dev, sink, 6.0, until=lambda s: len(s["bulk"]) > 128)
    return len(sink["bulk"]) > 128


def read_profile_area(dev, limit=READ_LIMIT_DEFAULT, progress=True, min_bytes=0, sink=None,
                      deep_limit=0, hard_target=0, walk_first=False, meter=None):
    """Get the data stream and keep EVERYTHING from the first packet.

    Two details decide whether this works:
      * the device table sits in the very first kilobytes, so nothing may be discarded while
        the command sequence is being sent;
      * one frame at a time with the endpoints drained in between, and never a frame while a
        stream is already running (that resets the remote) - send_frame() enforces that.

    It stops as soon as the structures that were asked for are complete (read_target), which for
    the overview is the records plus as far as the activity area reaches instead of the whole
    256 KiB window - but never before `hard_target`, because a --limit above the default means
    the user asked for more.
    """
    sink = sink if sink is not None else {"bulk": bytearray(), "int": bytearray()}
    STOP["reason"] = ""
    t0 = time.monotonic()

    def n():
        return len(sink["bulk"])

    debug(f"read_profile_area starts: limit {limit:,}, hard {hard_target:,}, deep "
          f"{deep_limit:,}, floor {min_bytes:,}, walk_first {walk_first}, "
          f"already {n():,} bytes")

    def enough():
        if CANCEL["asked"]:
            STOP["reason"] = f"you stopped it ({CANCEL['asked']})"
            return True
        if n() >= limit:
            STOP["reason"] = f"it reached the {limit:,} byte limit"
            return True
        target = max(read_target(bytes(sink["bulk"]), floor=min_bytes), hard_target)
        if n() < target:
            return False
        if not deep_limit or n() >= deep_limit:
            debug(f"enough: {n():,} bytes, target {target:,}, limit {limit:,}, deep {deep_limit:,}")
            return True
        if hard_target:
            # the user named a --limit: read that much, however long the remote takes
            debug(f"enough: reading on to the {hard_target:,} bytes that were asked for")
            return False
        # the button tables are far behind the records. Reading that far is only worth waiting
        # for while the remote is quick; when it crawls, stop at the records instead of sitting
        # there for half an hour.
        rate = n() / max(time.monotonic() - t0, 1)
        debug(f"enough: {n():,} bytes after {time.monotonic() - t0:.1f} s = {rate:.0f} B/s "
              f"(needs {FAST_ENOUGH:.0f} to be worth reading on)")
        return rate < FAST_ENOUGH

    armed_ok = False
    if n() <= 128 and FRAMED and not walk_first:
        # The way the vendor software does it (capture 2026-12-10): ask for region 0 and take the
        # whole block its report announces. Everything the patient path below has to guess - when
        # the answer began, whether this pause is the end of it - is a number there.
        #
        # Note what is NOT passed down: `enough`, the predicate that stops a reading when the
        # structures we wanted are complete. It is the right thing on the legacy path, where the
        # length was never announced and stopping early saved an hour of one-packet-per-second.
        # On the framed path it is a trap: the remote has already committed to the whole 256 KiB,
        # and a transfer it is not allowed to finish puts its bulk toggle out of step, after which
        # it answers every command and sends no data until it is reset (stop_stream() has the
        # measurement). The full window is 4.3 s at the 60 kB/s it actually manages, so reading it
        # all is cheaper than the recovery, and `limit` now only bites when --limit named a number.
        t_arm = time.monotonic()
        got = read_region(dev, sink, REGION_WINDOW, progress=progress, meter=meter,
                          cap_at_limit=bool(hard_target))
        phase("start the data stream", time.monotonic() - t_arm)
        if got is not None:
            announced, payload, done = got
            armed_ok = announced > 0
            if not done and not STOP["reason"]:
                STOP["reason"] = (f"it announced {announced:,} bytes and sent {len(payload):,}"
                                  if len(payload) < announced else
                                  f"we stopped at {n():,} of the {announced:,} it announced")
            debug(f"framed reading: announced {announced:,}, sink {n():,}, complete={done}")
            return bytes(sink["bulk"]), bytes(sink["int"]), time.monotonic() - t0, armed_ok

    if n() <= 128:                                        # nothing running yet -> arm it
        t_arm = time.monotonic()
        # The long way round, as it was measured in 2026-12-09: ask the harmless questions in
        # order and the window last. Note the gap where "record 2" used to be - in 2026-12-10 the
        # capture showed that byte 0 is an OPERATION, and operation 2 is the download, so the old
        # sequence asked the remote to get ready for an image. It answered and nothing more
        # happened, but this program has no business sending it: see arm_records().
        armed_ok = arm_records(dev, sink,
                               (OP_STATUS, OP_INFO, OP_READ) if walk_first else (OP_READ,))
        phase("start the data stream", time.monotonic() - t_arm)

    last_packet = time.monotonic()
    while not enough() and time.monotonic() - t0 < 900:
        # read_round() rather than one packet per channel: see its comment, it is a 17x difference
        got_bulk, got_int = read_round(dev, sink, (EP_BULK_IN, EP_INT_IN), STREAM_WAIT,
                                       STREAM_WAIT, stop=enough)
        if got_bulk or got_int:
            now = time.monotonic()
            if got_bulk and last_packet:
                _note_spacing(now, last_packet, bulk=True)
            last_packet = now
        gap = time.monotonic() - last_packet
        if gap > stream_end_after():
            STOP["reason"] = f"it went silent for {gap:.1f} s"
            debug(f"stream went silent for {gap:.1f} s at {n():,} bytes")
            break                                         # the stream really stopped
        if progress:
            # once per pass, whatever happened: the line has to move while nothing arrives too,
            # or a stalled transfer looks exactly like a finished one
            target = min(limit, deep_limit) if deep_limit and n() > min_bytes else limit
            if meter is not None:
                meter.update(n(), target)
            else:
                say(f"  ... {n():,} of {target:,} bytes")
    if not STOP["reason"]:
        STOP["reason"] = "it read everything that was asked for"
    return bytes(sink["bulk"]), bytes(sink["int"]), time.monotonic() - t0, armed_ok


WINDOW_HEADER = bytes.fromhex("00000400")     # the payload length of the data window
ACTIVITY_AREA_END = 2_600        # measured on the one-activity remote of 2026-12-11: the area
                                 # ended just past here. It grows with the number of activities,
                                 # so this is only the floor - activity_area_end() extends it
                                 # from the data (the seven activities of 2026-12-12 reach
                                 # past 4,870, where this constant stopped).
ACTIVITY_AREA_START = 2_145      # reader coords: the activity slots begin here at a fixed
                                 # offset - the reserved device-table area in front of it holds
                                 # room for 19 numbered slots (DEVICES_IN_MANUAL), whatever
                                 # number of records the remote actually stores
ACTIVITY_SLOT_SIZE = 390         # bytes per activity slot, used or not; the vendor ends the
                                 # area with a slot of ff
ACTIVITY_ASSIGN_AT = 82          # inside a slot: u16 device, u16 device, u16 library reference
ACTIVITY_MACRO_AT = (88, 239)    # inside a slot: u8 step counts - start macro, stop macro

# Region 0's settings record and favourite table, decoded 2026-12-12 by changing one setting
# at a time and diffing whole backups (docs/11-favourite-and-language-2026-12-12.md). The
# offsets are in this program's reading, which carries the 4-byte length header the --backup-all
# files leave out: a --backup-all file offset is 4 lower than these.
SETTINGS_OFFSET = 16_706         # six u16s and a zero byte, surrounded by ff
SETTINGS_LANGUAGES = {0: "English", 2: "Spanish", 3: "German", 4: "Dutch"}   # seen 2026-12-12
FAV_SLOT_OFFSET = 61_096         # first 130-byte favourite slot (a 16-byte u16 table sits before)
FAV_SLOT_SIZE = 130              # bytes per slot: the "Pro" record spanned exactly this many
FAV_SCAN_SLOTS = 16              # slots around the known one to look at, in both directions


def read_target(buf, floor=0):
    """How many bytes a reading needs - worked out from the data, not from a guessed constant.

    The byte behind the length header counts the device records, each record is 107 bytes and
    the table starts at 105, so the table ends at 105 + 107 x count. The activity slots follow
    at their own fixed offset and reach as far as the area scan can see, and the overview names
    those too, so a reading is complete at whichever end comes later. Waiting for a fixed 3 KiB
    instead (which this program did) reads too much from a remote that needs a second per
    packet, and too little from one that holds more: the old 2,600 stopped in front of the
    seven activities of 2026-12-12, which reach past 4,870.
    """
    at = buf.find(WINDOW_HEADER)
    count = buf[at + 4] if at >= 0 and len(buf) > at + 4 else 0
    if not 0 < count <= DEVICE_COUNT_MAX:
        return max(floor, 1024)                          # cannot tell yet: stay cautious
    end_of_devices = DEVICE_TABLE_AT + PROFILE_SIZE * count
    return max(floor, end_of_devices, ACTIVITY_AREA_END, activity_area_end(buf))


def activity_area_end(buf):
    """How far the activity slots reach - the bytes a reading needs to have seen them all.

    The slots are 390 bytes from ACTIVITY_AREA_START and the vendor ends the area with a slot
    of ff, so the end is proven only when one unused slot's name field (32 bytes at slot+3) is
    in hand. Until then the answer is "at least as far as that next name", which is always more
    than is in hand, and the legacy read loop - which asks read_target() again after every
    packet - reads on. This is what the fixed 2,600 could not do: the seven activities of
    2026-12-12 reach past 4,870, and a reading that stopped at the floor saw one of them.
    """
    k = 0
    while True:
        s = ACTIVITY_AREA_START + k * ACTIVITY_SLOT_SIZE
        if s + 35 > len(buf):
            return s + 35                        # the next slot's name is not in hand yet
        if _activity_name(buf, s) is None:
            return s                             # the ff slot that ends the area
        k += 1


# ------------------------------------------------------------------ decoding
def parse_identity(p):
    """The 'all info' record the remote reports about itself.

    It comes in two lengths (see find_identity): the long 142-byte answer holds everything, the
    64-byte one stops after the storage counters, and what lies behind its end is 0x66 padding.
    A field is therefore only reported when the record we got is long enough to really hold it -
    reading `0x37` in a short answer used to print 1,717,986,918, which is 0x66666666, i.e. filler,
    and nothing else.
    """
    def triple(o):
        return f"{p[o]}.{p[o + 1]}.{p[o + 2]}"

    def u32(o):
        return struct.unpack_from("<I", p, o)[0]

    def holds(o, size=4):
        # The 64-byte answer stops after the battery byte at 0x36 - from 0x37 on it is 0x66
        # padding, so a counter read there is the padding itself (it printed 1,717,986,918 that
        # way, which is 0x66666666). Only the 142-byte answer carries those last fields.
        if len(p) < o + size:
            return False
        return not (len(p) == IDENTITY_SHORT and o >= 0x37)

    battery = p[0x36] if holds(0x36, 1) else None
    out = {
        "model": p[4:12].split(b"\x00")[0].decode("latin1").strip(),
        "protocol_raw": p[0:4].hex(" "),
        "versions": {f"field at 0x{o:02X}": triple(o) for o in (0x0D, 0x11, 0x15) if holds(o, 3)},
        "battery_level": battery,
        "battery_text": {0: "empty", 1: "low", 2: "medium", 3: "good", 4: "full"}.get(
            battery, f"code {battery}" if battery is not None else "not in this answer"),
        "device_mode": p[0x0C] if holds(0x0C, 1) else None,
        # The counter at 0x2A is NOT free space. In the capture of 2026-12-10 it was 1,975,752
        # before the owner deleted four channel icons and 1,964,980 in the command that uploaded
        # the new data set - which was 1,960,884 bytes on the wire, and the remote reports
        # 1,960,884 today. It counts the data set the vendor software keeps in the remote, so it
        # goes UP when data is added and DOWN when something is deleted. Free space is not
        # reported anywhere we have read (docs/08-vendor-capture.md §7).
        "data_set_size": u32(0x2A) if holds(0x2A) else None,
        "other_counters": {f"0x{o:02X}": u32(o) for o in (0x24, 0x30, 0x37) if holds(o)},
        "fingerprint": p[0x47:0x4B].decode("latin1") if holds(0x47, 4) else None,
        "record_bytes": len(p),
        "raw": p.hex(" "),
    }
    return out


def _decode_name(raw):
    """A stored name: the vendor software of 2026-12 writes UTF-8 ("Radio hören", "Zuhören"),
    the older data is plain ASCII - UTF-8 reads both, latin1 is the fallback for anything that
    is not valid UTF-8."""
    try:
        return raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw.decode("latin1", "ignore").strip()


def parse_profile(record, offset):
    """One 107-byte profile record -> key/value pairs.

    Confirmed by comparison of several profiles: the header, the slot number, the name and
    three groups of reference values. Groups marked (inferred) are candidates, derived from
    the structure of the data, not from documentation.
    """
    index = record[6]
    name = _decode_name(re.split(rb"\x00", record[13:45])[0])
    # an unused slot is stored as all FF. Never judge by the slot number: a fifth device
    # lives in slot 4 and is not empty (that assumption once hid a real device).
    empty = record[7:13] == b"\xff" * 6 or (not name and record[7] == 0xFF)
    refs = [struct.unpack_from("<H", record, o)[0] for o in (7, 9, 11)]
    tail_a = struct.unpack_from("<H", record, 92)[0]
    tail_b = struct.unpack_from("<H", record, 94)[0]
    pointer = struct.unpack_from("<H", record, 105)[0]
    return {
        "offset": offset,
        "slot": index,
        "name": name,
        "empty": empty,
        "ir_references": refs,                        # 3 x u16 at +7,+9,+11
        "device_id": refs[0],
        # 0x1000 in the type id marks a page the user created: Licht is a variant of the
        # Receiver type (0x1007 -> 0x0007), TV 2 of library type 0x1d (0x101d -> 0x001d)
        "base_type_id": (refs[0] & 0x0FFF) if refs[0] & 0x1000 else None,
        "key_count": tail_a,                  # +92: verified, it is the number of rows in
                                              # the device's button table
        "command_table_offset": tail_b,               # +94 (inferred: 72 * n)
        # +96: it went 0 -> 1 when the favourite "Pro" was added to this device's page and
        # 1 -> 0 when that favourite was deleted, and no other record moved (docs/11 §B):
        # the number of favourites stored for this device - indicated, one experiment only.
        "favourite_count": struct.unpack_from("<H", record, 96)[0],
        "ir_db_pointer": pointer,                     # +105 (inferred)
        "raw": record.hex(" "),
    }


def find_profiles(buf):
    """All profile records: the numbered slot table when it can be walked, else the literal search.

    The literal PROFILE_HEADER search is not enough any more: in the backup of 2026-12-12 the
    vendor software wrote `30 00 00`, `00 00 00` and `00 00 01` headers next to the `30 00 01`
    one, and the search found three of thirteen records. What does not vary is +3..+5 (`00 02 00`)
    and the layout: the count byte behind the window header, PROFILE_SIZE per record, the table
    at DEVICE_TABLE_AT. So walk that and validate every record; fall back to the literal search
    when the walk does not hold (a remote that stores the table elsewhere, or data shaped like
    the test simulator's).
    """
    table = find_slot_table(buf)
    if table is not None:
        return table
    out = []
    for m in re.finditer(re.escape(PROFILE_HEADER), buf):
        rec = buf[m.start():m.start() + PROFILE_SIZE]
        if len(rec) == PROFILE_SIZE:
            out.append(parse_profile(rec, m.start()))
    return out


def find_slot_table(buf):
    """The device table walked from the count byte, or None when the walk does not validate.

    All 20 records of both 2026-12 backups - including the all-ff empty slot - carry `00 02 00`
    at +3..+5, whatever their header bytes are; that is the check a wrong offset or a wrong
    count fails, and it keeps a miscounted table from printing the bytes behind it as records.
    """
    at = buf.find(WINDOW_HEADER)
    count = buf[at + 4] if at >= 0 and len(buf) > at + 4 else 0
    if not 0 < count <= DEVICE_COUNT_MAX:
        return None
    out = []
    for k in range(count):
        off = DEVICE_TABLE_AT + PROFILE_SIZE * k
        rec = buf[off:off + PROFILE_SIZE]
        if len(rec) != PROFILE_SIZE or rec[3:6] != bytes.fromhex("000200"):
            return None
        out.append(parse_profile(rec, off))
    return out


def parse_device_records(buf):
    """Every device record, not only the numbered slots.

    The numbered slots (header 30 00 01 00 02 00) are what the remote shows as its device
    list, but the record right in front of them is a device record too - that is where
    'UST Projektor' lives, and it carries the same trailing fields. Records are read as
    [header 7 bytes][name ...][14 bytes of trailing fields], back to back.
    """
    recs = find_profiles(buf)                       # numbered slots, already decoded
    out = list(recs)
    for p in recs:
        p["kind"] = "device slot"
    if not recs:
        return out
    first = min(p["offset"] for p in recs)
    # the record that ends where the slot table starts
    name = last_name_before(buf, first)
    if name:
        out.append(parse_device_record(buf, name, first))
    return sorted(out, key=lambda p: p["offset"])


def last_name_before(buf, end):
    """Offset of the name field of the record that ends at `end`.

    The record sits in front of the table, in the window head, so the search is bounded by what
    is really there (buf[4:end]) and not by a fixed 220 bytes: in the backup of 2026-12-12 the
    first `30 00 01 00 02 00` match moved behind a longer device table, the old window stopped
    in front of the record it was looking for, and the search returned a fragment of a
    neighbouring name ('Player' from 'Blu-Ray-Player') instead.
    """
    window = buf[4:end] if end > 4 else b""
    hits = list(re.finditer(rb"[A-Za-z][A-Za-z0-9 -]{3,24}\x00{4,}", window))
    if not hits:
        return None
    return 4 + hits[-1].start()


def parse_device_record(buf, name_offset, end):
    """The record in front of the slot table: the device type the user's pages are made from.

    It is the same structure as a slot record, only without the 7-byte marker and slot number,
    so its fields sit six to two bytes in front of the name: type id, IR library reference,
    key-map reference. Its button table (see key_rows) is the library's default page, which is
    what a user page is compared against to find re-recorded buttons.
    """
    name = _decode_name(re.split(rb"\x00", buf[name_offset:name_offset + 32])[0])

    def u16(o):
        return struct.unpack_from("<H", buf, o)[0] if 0 <= o < len(buf) - 1 else 0

    head = [u16(name_offset - 6), u16(name_offset - 4), u16(name_offset - 2)]
    tail = [u16(end - 15), u16(end - 13), u16(end - 2)]
    return {
        "kind": "device type record", "offset": name_offset - 7, "slot": None, "name": name,
        "empty": False, "ir_references": head, "device_id": head[0] or None,
        "base_type_id": None,
        "key_count": tail[0], "command_table_offset": tail[1], "ir_db_pointer": tail[2],
        "favourite_count": None,      # the +96 field belongs to the slot records, not to this one
        "header": buf[name_offset - 7:name_offset].hex(" "),
        "header_values": [u16(name_offset - 7 + i) for i in (0, 2, 4)],
        "raw": buf[name_offset - 7:end].hex(" "),
        "name_offset": name_offset,
    }


def library_default(buf, devices, device):
    """The button table this page was copied from, when it is in the data we read.

    A user-created page stores `0x1000 | library type id` as its type id (Licht 0x1007 is a
    variant of the Receiver type 0x0007, TV 2 0x101d of type 0x001d), so the table whose type id
    is the bare number is the factory default for that page.
    """
    base = device.get("base_type_id")
    if base is None:
        return None, None
    for other in devices:
        if other.get("device_id") == base and other is not device:
            rows = key_rows(buf, base, other.get("key_count") or 0)
            if rows:
                return other, {r["key"]: r for r in rows}
    return None, None


def overridden_buttons(buf, devices, device):
    """Buttons of this page whose entry differs from the library default page.

    Returns None when there is no default to compare with (the page came from the factory, or
    its library table is in a part of the memory we cannot read), otherwise the list of buttons
    that differ plus the number of buttons compared.
    """
    source, defaults = library_default(buf, devices, device)
    if not defaults:
        return None
    rows = key_rows(buf, device["device_id"], device.get("key_count") or 0)
    out = []
    for r in rows:
        d = defaults.get(r["key"])
        if d is None:
            out.append({"key": r["key"], "row": r, "default": None})
        elif (d["entry"], d["code"], d["flags"]) != (r["entry"], r["code"], r["flags"]):
            out.append({"key": r["key"], "row": r, "default": d})
    return {"source": source["name"], "differs": out, "compared": len(rows)}


def parse_settings(buf):
    """The settings record at SETTINGS_OFFSET, or None when it is not there.

    Decoded 2026-12-12 by changing one setting at a time and diffing whole backups (docs/11):
    language, backlight time, sound volume, screen brightness and key lighting each moved
    exactly one u16 when that setting moved, and nothing else in the settings area did. The
    record is six little-endian u16s and a zero byte, surrounded by ff; the checks below keep
    a wrong offset from printing nonsense on a remote that stores things differently.
    """
    o = SETTINGS_OFFSET
    if len(buf) < o + 14:
        return None
    lang, bl_time, volume, brightness, keylight, devid, tail = struct.unpack_from("<HHHHHHH", buf, o)
    if buf[o + 12] != 0 or buf[o:o + 13] in (b"\x00" * 13, b"\xff" * 13):
        return None
    if brightness > 100 or keylight > 1 or lang > 0x20:
        return None
    return {"offset": o, "language": lang, "backlight_time": bl_time, "volume": volume,
            "brightness": brightness, "key_light": keylight, "device_id": devid,
            "raw": buf[o:o + 13].hex(" ")}


def parse_favourites(buf, devices):
    """The favourite records around the slot table at FAV_SLOT_OFFSET (docs/11 section A).

    A slot in use starts with 01, then the u16 device id of the device the favourite belongs
    to, then two bytes (ff fe in the records of 2026-12-11 and in two of 2026-12-12, other
    small values in the rest), then the name, NUL-terminated, then zeros; a deleted slot starts
    with 00 and is ff behind it. Only slots whose device id is one of the stored devices are
    reported - that is what keeps the scan away from look-alike data elsewhere in the window.
    The vendor software does not keep the records on a fixed stride: the backup of 2026-12-12
    spaces them 128 to 258 bytes apart, so every offset of the area around the known table is
    checked, not only the 130-byte grid the one record of 2026-12-11 sat on.
    """
    names = {}
    for d in devices:
        did = d.get("device_id")
        if did not in (None, 0xFFFF) and did not in names:
            names[did] = d["name"]
    out = []
    lo = max(0, FAV_SLOT_OFFSET - (FAV_SCAN_SLOTS + 2) * FAV_SLOT_SIZE)
    hi = min(len(buf) - 40, FAV_SLOT_OFFSET + (FAV_SCAN_SLOTS + 2) * FAV_SLOT_SIZE)
    for o in range(lo, hi):
        if buf[o] != 0x01:
            continue
        devid = struct.unpack_from("<H", buf, o + 1)[0]
        if devid not in names:
            continue
        end = buf.find(b"\x00", o + 5, o + 36)
        if end < 0 or end == o + 5:
            continue
        name = _decode_name(buf[o + 5:end])
        if not name or not name.isprintable() or any(buf[end + 1:end + 17]):
            continue
        out.append({"offset": o, "device_id": devid, "device": names[devid], "name": name,
                    "raw": buf[o:o + 16].hex(" ")})
    return sorted(out, key=lambda f: f["offset"])


LEARNED_SCAN_CAP = 220                        # a learned record is at most this long - for the
                                              # byte scan only; the directory knows longer ones
LEARNED_ENDS = (b"\x00\xdf", b"\x7c\x03")     # the two record-end markers (docs/12)
LEARNED_AREA_START = 20_136    # reader coords: the first learned record (file 20,132 - docs/12);
                               # the directory's offsets count from here
LEARNED_DIR_TAIL = 61_092      # reader coords: the directory's (count, total) u16 pair (file
                               # 61,088 - docs/16); its (offset, length) entries run below it
LEARNED_DIR_MAX = 4_096        # sanity bound on the count - the table grows down from the tail
LEARNED_RECORD_MAX = 4_096     # sanity bound on one record's length: the vendor-rewritten set
                               # holds 278-byte records (docs/16), past the scan's cap
LEARNED_FLAG_WINDOW = (16_720, 17_014)  # reader coords: the FF area behind the settings record
                               # where the `01 00 NN 00` physical-record flags live (docs/16)


def learned_directory(buf):
    """The learned-record directory, or None when it does not validate (docs/12, docs/16).

    The table at LEARNED_DIR_TAIL is a (count, total) u16 pair with `count` (offset, length)
    entries directly below it: slot 0 is the entry nearest the tail, and a new record takes the
    slot of a removed one or extends the table downward. Offsets count from LEARNED_AREA_START.
    `total` is the area's size in bytes: every record plus one separator byte after it (docs/12's
    "477 including the separator", proven again 2026-12-13).

    A re-recorded button's first mark byte is this slot number - docs/12 read it as "the record's
    number in the area", which held only while no record was ever removed; docs/16 proved the
    slot reading across the compaction of 2026-12-13, which moved records in the area without
    moving them between slots and reused a removed record's slot for the next recording. The
    directory is therefore the source of truth for what exists and where: the byte scan cannot
    see a record a compaction left stale bytes behind, and cannot know a slot at all.

    Validation, passed by every backup of 2026-12-12/13 including the 200-record vendor-rewritten
    one: every entry points at a `02 0f` record header inside the buffer, every length is sane,
    and sum(lengths) + count == total. Anything else returns None.
    """
    if len(buf) < LEARNED_DIR_TAIL + 4:
        return None
    count, total = struct.unpack_from("<HH", buf, LEARNED_DIR_TAIL)
    if not 0 < count <= LEARNED_DIR_MAX:
        return None
    slots, o = [], LEARNED_DIR_TAIL - 4
    for slot in range(count):
        if o < 0:
            return None
        off, length = struct.unpack_from("<HH", buf, o)
        at = LEARNED_AREA_START + off
        if not 0 < length <= LEARNED_RECORD_MAX or at + 2 > len(buf):
            return None
        if buf[at:at + 2] != b"\x02\x0f":
            return None                       # the entry does not point at a record header
        slots.append({"slot": slot, "entry_at": o, "offset": off, "length": length, "at": at})
        o -= 4
    if sum(s["length"] for s in slots) + count != total:
        return None
    return {"count": count, "total": total, "slots": slots}


def learned_slot_flags(buf, count=None):
    """The slot numbers a `01 00 NN 00` flag marks as physically recorded (docs/16).

    Reprogramming a physical button writes no button mark - its record sits unreferenced in the
    learned area - and the remote says which slots hold such records with a 4-byte flag in the FF
    area behind the settings record. Verified on every backup of 2026-12-13: the flags match the
    physical records exactly and never a marked (touchscreen) one. Only FF-surrounded pairs count:
    the same bytes inside the unexplained block at file 16,835 are that block's data, not flags.
    `count` bounds the slot when a directory is known.
    """
    lo = max(1, LEARNED_FLAG_WINDOW[0])
    hi = LEARNED_FLAG_WINDOW[1]
    out = set()
    for m in re.finditer(rb"\x01\x00(.)\x00", buf[lo:hi], re.DOTALL):
        o = lo + m.start()
        slot = m.group(1)[0]
        if count is not None and slot >= count:
            continue
        if buf[o - 1] == 0xFF and o + 4 < len(buf) and buf[o + 4] == 0xFF:
            out.add(slot)
    return out


def learned_records(buf):
    """The learned-code records of region 0 - what re-recording a button writes (docs/12, docs/16).

    The directory (learned_directory) is the source of truth when it validates: it gives every
    record its slot, exact offset and length, and it is immune to the stale bytes a compaction
    leaves behind - on 2026-12-13 a moved record's old copy sat directly behind the new one, and
    an end-marker scan merged the two into a record that does not exist (docs/16).

    Without a directory - a shallow read, or data the table does not validate on - the byte scan
    below still finds the records, in area order and without slot numbers. A record starts with
    `02 0f`, holds the recorded signal in a format that is not decoded (docs/12), and ends with
    `00 df` or `7c 03`; records follow each other separated by one byte. The scan has no false
    positive on the backups it was built on, but it cannot know a record whose true end only the
    directory gives (the 278-byte records of the vendor-rewritten set end `df`, docs/16), and it
    merges a record with stale bytes sitting behind it.

    Returns [{"offset", "bytes", "slot", "directory"}, ...] ordered by offset in the area; in
    scan mode "slot" is None and "directory" is False.
    """
    d = learned_directory(buf)
    if d is not None:
        return [{"offset": s["at"], "bytes": buf[s["at"]:s["at"] + s["length"]],
                 "slot": s["slot"], "directory": True}
                for s in sorted(d["slots"], key=lambda s: s["offset"])]
    recs, p = [], 0
    while p < len(buf) - 4:
        if buf[p:p + 2] != b"\x02\x0f":
            p += 1
            continue
        q, end = p + 2, None
        while q < min(len(buf) - 1, p + LEARNED_SCAN_CAP):
            if buf[q:q + 2] in LEARNED_ENDS:
                end = q + 2
                break
            q += 1
        if end is None:
            p += 1
            continue
        if buf[end] != 0xFF and buf[end:end + 2] != b"\xc2\x02":
            p += 1                            # not a run of records: skip this false start
            continue
        recs.append({"offset": p, "bytes": buf[p:end], "slot": None, "directory": False})
        p = end + 1
    return recs


def learned_view(buf):
    """(records, {slot: record}, directory or None, physical-record flags) in one pass (docs/16).

    With no directory the slot map is empty and a caller falls back to the scan order - the
    docs/12 reading, which only held before the first compaction.
    """
    d = learned_directory(buf)
    recs = learned_records(buf)
    by_slot = {r["slot"]: r for r in recs if r["slot"] is not None}
    flags = learned_slot_flags(buf, d["count"] if d else None)
    return recs, by_slot, d, flags


def learned_refs(tables):
    """{slot: [(device, key, marks), ...]} - which button rows point at which directory slot."""
    refs = {}
    for name, rows in (tables or {}).items():
        for r in rows:
            m = r.get("marks") or b"\x00\x00\x00"
            if m != b"\x00\x00\x00":
                refs.setdefault(m[0], []).append((name, r["key"], m))
    return refs


def learned_status(r, flags):
    """What a record no button row references is, in short (docs/16): a physical-button
    reprogramming leaves it flagged `01 00 NN 00`, everything else is legacy or vendor data."""
    if r["slot"] is not None and r["slot"] in flags:
        return "physical recording (slot flag, docs/16)"
    return "legacy or vendor-written (no mark, no slot flag)"


def render_learned_section(recs, by_slot, directory, flags, refs, names=None):
    """The "Learned codes" section of --show: every record, what points at it, and the bytes of
    the ones no button references (docs/16).

    A physically reprogrammed button shows up here: that path writes no mark, so its record is
    unreferenced - and the `01 00 NN 00` flag is what says the remote considers it a physical
    recording rather than legacy data. A record byte-identical to another one is a copy the
    device stored, not a fresh recording: fresh recordings of one code still wobble in their
    jitter bytes (docs/12, docs/16).
    """
    title("Learned codes (region 0's learned-record area)")
    if not recs:
        say("  none found in the part that was read")
        return
    if directory:
        say(f"  {directory['count']} records, {directory['total']} bytes - the area at offset "
            f"{LEARNED_AREA_START:,}, the directory at {LEARNED_DIR_TAIL:,} (docs/12, docs/16)")
    else:
        say(f"  {len(recs)} records found by scan; the directory at {LEARNED_DIR_TAIL:,} does not")
        say("  validate in this reading, so slot numbers are unknown (a shallow read, or data")
        say("  this tool has not seen before)")
    by_bytes = {}
    for r in recs:
        by_bytes.setdefault(r["bytes"], []).append(r)
    order = sorted(recs, key=lambda r: (r["slot"] is None, r["slot"] or 0, r["offset"]))
    unreferenced = []
    for r in order:
        slot = r["slot"]
        lab = f"slot {slot:>3}" if slot is not None else "scan  ?  "
        who = refs.get(slot) if slot is not None else None
        if who:
            status = "used by " + ", ".join(
                f"{n} key {k:#06x} (marks {m.hex(' ')})" for n, k, m in who)
        else:
            unreferenced.append(r)
            status = "unreferenced - " + learned_status(r, flags)
        say(f"  {lab}  {len(r['bytes']):>4} B  at {r['offset']:,}   {status}")
        dupes = [x for x in by_bytes[r["bytes"]] if x is not r]
        if dupes:
            ds = ", ".join(f"slot {x['slot']}" if x["slot"] is not None
                           else f"offset {x['offset']:,}" for x in dupes)
            say(f"             byte-identical to {ds}: the device stored a copy, not a fresh "
                f"recording (docs/16)")
    dangling = sorted(s for s in refs if s not in by_slot) if directory else []
    for s in dangling:
        who = ", ".join(f"{n} key {k:#06x}" for n, k, _ in refs[s][:4])
        say(f"  marks naming slot {s}, which the directory does not hold: {who}"
            + (" ..." if len(refs[s]) > 4 else ""))
    for r in unreferenced[:24]:
        lab = f"slot {r['slot']}" if r["slot"] is not None else f"offset {r['offset']:,}"
        say(f"  {lab}, as stored ({len(r['bytes'])} bytes):")
        hx = r["bytes"].hex(" ")
        for i in range(0, len(hx), 72):
            say(f"      {hx[i:i + 72]}")
    if len(unreferenced) > 24:
        say(f"  ... and {len(unreferenced) - 24} more unreferenced record(s) not printed")
    note("  (docs/16: a touchscreen re-recording marks the button row and the mark is the slot")
    note("   number; a physical-button reprogramming marks nothing and leaves its record here,")
    note("   flagged `01 00 NN 00` in the FF area behind the settings record. The record bytes")
    note("   are the IR code exactly as the remote stored it - the format is not decoded.)")


def parse_extra_profiles(buf, known_offsets):
    """Older name-only listing, kept for compatibility: names outside the slot table."""
    out = []
    for m in re.finditer(rb"[A-Za-z][A-Za-z ]{3,24}\x00{6,}", buf):
        name = m.group().split(b"\x00")[0].decode("latin1")
        inside = [p for p in known_offsets if "name_offset" in p]
        if any(p["name_offset"] == m.start() for p in inside):
            continue
        if any(p["offset"] <= m.start() < p["offset"] + PROFILE_SIZE for p in known_offsets):
            continue
        out.append({"name": name, "offset": m.start(), "kind": "name",
                    "raw": buf[max(0, m.start() - 16):m.start() + 96].hex(" ")})
    return out

ACTIVITY_HEADER = re.compile(rb"\x01\x01.")
KEY_ID_LIMIT = 0x0100   # a device page has far fewer than 256 buttons
TICKS_PER_SECOND = 1024          # 256 ticks = 0.25 s, exactly what the remote displays


def parse_activities(buf, devices):
    """Activities ("Aktivitaeten"): a start macro and a stop macro, each a list of steps.

    The area is a row of ACTIVITY_SLOT_SIZE-byte slots from ACTIVITY_AREA_START, the vendor
    ending it with a slot of ff. Seven of them in the backup of 2026-12-12, and the format was
    established by comparing the bytes with what the remote shows on screen:

        +0    three header bytes: a u16 id that follows a rename, and a flag byte
        +3    the name, NUL-terminated and UTF-8 ("Radio hören", "Zuhören"); a rename that
              shortens the name leaves the tail of the old one after the NUL
        +82   u16 device, u16 device, u16 library reference - the devices it works with
              (both entries name the one device for a one-device activity)
        +88   u8 count, then count x (u16 dev, u16 key, u16 value)     the start macro
        +239  u8 count, then count x (u16 dev, u16 key, u16 value)     the stop macro
                                                      dev 0 means a delay of `value` ticks
    """
    ids = {d["device_id"]: d["name"] for d in devices if d.get("device_id") is not None}
    out = []
    k = 0
    while ACTIVITY_AREA_START + (k + 1) * ACTIVITY_SLOT_SIZE <= len(buf):
        slot = ACTIVITY_AREA_START + k * ACTIVITY_SLOT_SIZE
        name = _activity_name(buf, slot)
        if name is None:
            break                              # the ff slot that ends the area
        macros = []
        for off in ACTIVITY_MACRO_AT:
            steps = _read_macro(buf, slot + off + 1, buf[slot + off], ids)
            if steps:
                macros.append(steps)
        steps_all = [st for macro in macros for st in macro]
        out.append({"name": name, "offset": slot, "macros": macros, "steps": steps_all,
                    "assignment": _activity_assignment(buf, slot, ids),
                    "device_names": sorted({st["device"] for st in steps_all
                                            if st["device"]})})
        k += 1
    if not out:
        out = _parse_activities_scanned(buf, ids)   # the older format, outside the slot area
    return out


def _activity_name(buf, slot):
    """The name of one activity slot, or None when the slot is not used.

    The unused slots are ff and the scan stops at the first one; a rename that shortens the name
    leaves the tail of the old name after the NUL ('Radio hören' + 'io'), so the name is the
    first string in the field.
    """
    field = buf[slot + 3:slot + 35]
    end = field.find(b"\x00")
    if not 0 < end or not all(0x20 <= c or c >= 0x80 for c in field[:end]):
        return None
    return _decode_name(field[:end]) or None


def _activity_assignment(buf, slot, ids):
    """The three u16s at +82 that name the devices this activity works with, or None.

    Both device entries hold the same id for a one-device activity ('Radio hören' belongs to
    the Receiver alone); the third is a library reference - 0x001d for KODI, the library type
    TV 2 was built from.
    """
    a, b, x = struct.unpack_from("<HHH", buf, slot + ACTIVITY_ASSIGN_AT)
    if a in ids and b in ids:
        return {"first": ids[a], "second": ids[b], "first_id": a, "second_id": b,
                "extra": x, "offset": slot + ACTIVITY_ASSIGN_AT}
    return None


def _parse_activities_scanned(buf, ids):
    """Activities found by the older scan: a `01 01 xx` header and the name behind it.

    Kept for data outside the slot area - the test simulator builds such a window - and for
    whatever a future remote stores there.
    """
    out = []
    for m in re.finditer(ACTIVITY_HEADER, buf):
        name_bytes = re.match(rb"[\x20-\x7e]{4,28}(?=\x00)", buf[m.end():m.end() + 40])
        if not name_bytes:
            continue
        name = name_bytes.group().decode("latin1")
        end = min(len(buf), m.start() + 1024)
        pos = m.end() + name_bytes.end()
        assignment = _find_assignment(buf, pos, end, ids)
        if assignment:
            pos = assignment["offset"] + 6
        macros = []
        while len(macros) < 2:
            q = pos
            while q < end - 7:
                steps = _read_macro(buf, q, buf[q - 1], ids)
                if steps:
                    macros.append(steps)
                    pos = q + len(steps) * 6
                    break
                q += 1        # one byte at a time: a two-byte step can step right over the
                              # count byte, and then the whole macro is invisible
            else:
                break
            if q == pos - len(macros[-1]) * 6 and q == pos:
                break
        steps = [s for macro in macros for s in macro]
        out.append({"name": name, "offset": m.start(), "macros": macros, "steps": steps,
                    "assignment": assignment,
                    "device_names": sorted({s["device"] for s in steps if s["device"]})})
    return out


def _find_assignment(buf, pos, end, ids):
    """The record naming the two devices this activity works with."""
    for q in range(pos, end - 6, 2):
        a, b, x = struct.unpack_from("<HHH", buf, q)
        if a in ids and b in ids and a != b:
            return {"first": ids[a], "second": ids[b], "first_id": a, "second_id": b,
                    "extra": x, "offset": q}
    return None


def _read_macro(buf, pos, count, ids):
    """Read `count` six-byte steps, announced by the count byte in front of them."""
    if not 1 <= count <= 24 or pos + count * 6 > len(buf):
        return None
    steps, presses = [], 0
    for i in range(count):
        o = pos + i * 6
        dev, key, value = struct.unpack_from("<HHH", buf, o)
        if dev == 0:
            if not 0 < value <= 0x4000:
                return None
            steps.append({"offset": o, "delay": value / TICKS_PER_SECOND, "device": None,
                          "device_id": 0, "key": None, "value": value})
            continue
        if dev not in ids or key > KEY_ID_LIMIT:
            return None
        presses += 1
        steps.append({"offset": o, "delay": None, "device": ids[dev], "device_id": dev,
                      "key": key, "value": value})
    return steps if presses else None


# ------------------------------------------------------------------ key tables
KEY_ROW_SIZE = 13                      # one row per button of a device

# (buffer identity, device id, wanted rows) -> rows, so the same table is not scanned for again
# in one run (--show asks for every device's table several times: for the count line, for the
# listing and again for the comparison with its library default). The buffer itself is kept in
# the cache entry, so its id() cannot be reused by a later buffer underneath a stale answer.
_KEY_ROWS_CACHE = {}


def key_rows(buf, device_id, want=0):
    """The button table of one device: 13 bytes per button (see _key_rows_scan)."""
    cache_key = (id(buf), device_id, want)
    cached = _KEY_ROWS_CACHE.get(cache_key)
    if cached is not None and cached[0] is buf:
        return cached[1]
    rows = _key_rows_scan(buf, device_id, want)
    _KEY_ROWS_CACHE[cache_key] = (buf, rows)
    return rows


def _key_rows_scan(buf, device_id, want=0):
    """The button table of one device: 13 bytes per button.

    Verified on this remote (2026-12-08): the number of rows is exactly the "keys on its page"
    field of the device record, for every device - Receiver 40, UPC Box 25, Licht 27, PC 31,
    TV 2 53.  A row is

        u16 type id | u8 button | u8 0 | u16 flags | u16 entry | u16 code | 3 mark bytes

    `entry` counts up through the device's own list and `code` is a number in the IR code area.
    Which of the two addresses the IR signal is not determined, so both are shown.

    The 3 mark bytes are 00 for a button that still carries the device type's own code. A
    re-recorded button keeps its row but gets marks instead (2026-12-12, the MiniDisc page:
    exactly one row in all seven tables carries them - the one button that was re-recorded,
    docs/12). They are data, not corruption, so a row with marks is still a row - the strict
    version of this scan used to drop it, and with it the one row the owner cared about.
    """
    if device_id is None:
        return []
    pat = struct.pack("<H", device_id)

    def row_at(p):
        if p + KEY_ROW_SIZE > len(buf) or buf[p:p + 2] != pat:
            return None
        if buf[p + 3] != 0 or buf[p + 2] > KEY_ID_LIMIT:
            return None
        flags, entry, code = struct.unpack_from("<HHH", buf, p + 4)
        return {"offset": p, "key": buf[p + 2], "flags": flags, "entry": entry, "code": code,
                "marks": buf[p + 10:p + 13], "raw": buf[p:p + KEY_ROW_SIZE].hex(" ")}

    hits = [p for p in range(len(buf) - KEY_ROW_SIZE) if row_at(p)]
    if not hits:
        return []
    if not want:
        want = len(hits)
    # The table is exactly `want` rows in a row, so score every candidate start by how many of
    # the `want` slots at 13-byte steps hold a valid entry, and keep the best start. Counting
    # fixed slots (instead of "as many matches as fit") is what keeps a neighbouring table of
    # another device out of the result.
    best, best_score = hits[0], -1
    for p in hits:
        score = sum(1 for i in range(want) if row_at(p + i * KEY_ROW_SIZE))
        if score > best_score:
            best, best_score = p, score
    rows = [row_at(best + i * KEY_ROW_SIZE) for i in range(want)]
    rows = [r for r in rows if r]
    return rows if len(rows) >= 4 else []


# ---------------------------------------------------------------------- output
BATTERY_BARS = {0: "[  ]", 1: "[# ]", 2: "[##]", 3: "[##]", 4: "[##]"}


def device_revision():
    bcd = sysfs("bcdDevice")
    if bcd and len(bcd) == 4:
        return f"{int(bcd[:2])}.{bcd[2:]}"
    return bcd or "unknown"


def cmd_device(_args):
    say(f"Looking for {PRODUCT_NAME}")
    say()
    node = find_device_path()
    if not node:
        return fail("no Philips Prestigo remote found on USB.",
                    "Plug it in (the screen should light up) and try again.")
    say(f"  found            yes, on bus/port {node}")
    say(f"  usb id           {VENDOR_ID:04x}:{PRODUCT_ID:04x}")
    speed, power, attrs, cls, sub, proto = sysfs_attrs(
        "speed", "bMaxPower", "bmAttributes", "bDeviceClass", "bDeviceSubClass", "bDeviceProtocol")
    say(f"  device revision  {device_revision()}")
    say(f"  usb speed        {speed or '?'} Mbit/s (full speed)")
    power = power or '?'
    attrs = attrs or ''
    self_powered = bool(int(attrs, 16) & 0x40) if attrs else False
    say(f"  power            {power} from the USB bus; runs on its own power: "
        f"{'yes' if self_powered else 'no'}")
    say(f"  device class     {cls or '?'}/{sub or '?'}/{proto or '?'} (vendor specific)")
    say("  text labels      none")
    note("  (the remote does not send name strings)")
    if not can_open():
        say()
        return fail("this user may not open the device yet.",
                    "run --check for the one-time udev setup")
    say()
    note("  Ready. Next: --info")
    return 0


def load_button_map(args):
    """Optional button-name table (see --button-map and --make-keymap).

    Key numbers belong to a device - 0x0026 is "OK" on the UPC Box and "Power Off" on the
    Receiver - so the file is keyed "Device Name/0026". A key without a device name is used for
    every device that has no own entry.
    """
    path = args.button_map or pathlib.Path(__file__).with_name("button-names.json")
    if not pathlib.Path(path).exists():
        return {}
    try:
        doc = json.loads(pathlib.Path(path).read_text())
    except json.JSONDecodeError:
        say(f"  (ignoring unreadable button map: {path})")
        return {}
    table = doc.get("keys") if isinstance(doc, dict) else None
    table = table or doc or {}
    out = {}
    for key, value in table.items():
        if not isinstance(key, str) or key.startswith("_") or not isinstance(value, str):
            continue
        device, _, number = key.rpartition("/")
        try:
            num = int(number, 16)
        except ValueError:
            continue
        out[(device.strip().lower() if device.strip() else None, num)] = value.strip()
    return out


def key_label(device, key, names):
    """The button name for this device and key number, or "" when it is not known."""
    if not names or key is None:
        return ""
    dev = (device or "").strip().lower()
    return names.get((dev, key)) or names.get((None, key)) or ""


def identity_lines(identity):
    """Everything the remote says about itself, as lines. One command, a quarter of a second.

    Data only since 2026-12-12: the words that say what a field was read to mean print with
    --comment, not by default.
    """
    out = []
    if not identity:
        out.append("  the remote did not answer the request for its self-description record")
        out.append(f"  usb device revision    {device_revision()}")
        return out
    info = parse_identity(identity)
    out.append(f"  model                  {info['model']}")
    out.append("  versions reported by the remote")
    labels = ["firmware", "device library", "data format"]
    for (k, v), lab in zip(info["versions"].items(), labels):
        out.append((f"      {k.split('at ')[-1]:<18} {v:<10}"
                    + (f"   (our reading: {lab})" if SHOW["comment"] else "")).rstrip())
    if info["battery_level"] is None:
        out.append("  battery                not in this answer")
        if SHOW["comment"]:
            out.append("                         the remote keeps the battery byte out of the short")
            out.append("                         form of its self-description, which is what it sends")
            out.append("                         while it is busy; wait a moment and run it again")
    else:
        out.append(f"  battery                {BATTERY_BARS.get(info['battery_level'], '[?]')} "
                   f"{info['battery_text']}"
                   + ("   (value confirmed; the words are our reading of it)"
                      if SHOW["comment"] else ""))
    rev = device_revision()
    if rev != "unknown":
        out.append(f"  usb device revision    {rev}")
    else:
        out.append("  usb device revision    -")
        if SHOW["comment"]:
            out.append("                         known only when the remote is on the bus")
    if info["data_set_size"] is not None:
        out.append(f"  stored data set        {info['data_set_size']:,} bytes")
        if SHOW["comment"]:
            out.append("                         the size of the data the vendor software writes into")
            out.append("                         the remote; it shrinks when something is deleted. It")
            out.append("                         is not free space - the remote does not report how")
            out.append("                         much room is left.")
    if info["other_counters"]:
        out.append("  other counters         " +
                   " / ".join(f"{v:,}" for v in info["other_counters"].values())
                   + (f"   ({len(info['other_counters'])} further fields at "
                      + ", ".join(info["other_counters"]) + "; what they count is not known)"
                      if SHOW["comment"] else ""))
    if info["fingerprint"]:
        out.append(f"  fingerprint            {info['fingerprint']!r}"
                   + ("   (only in the long answer; it differs between sessions, so it is not a"
                      " version)" if SHOW["comment"] else ""))
    if info["record_bytes"] < IDENTITY_MAX and SHOW["comment"]:
        out.append(f"  ({info['record_bytes']} of the {IDENTITY_MAX} bytes it can report: that is the")
        out.append("   short form the remote answers in when it is busy, so the fields behind")
        out.append("   these were not in this answer; the long form appears once it is idle)")
    return out


def cmd_info(args):
    def show_identity(identity):
        if SESSION["identity_shown"]:
            return                          # several commands in one run: the record is printed once
        SESSION["identity_shown"] = True
        title(f"{PRODUCT_NAME}")
        for line in identity_lines(identity):
            say(line)

    code, data = load_or_read(args, on_identity=show_identity)
    if code:
        return code
    identity, buf, source = data

    devices = [d for d in parse_device_records(buf)]
    activities = parse_activities(buf, devices)
    show_identity(identity)                 # --from files and cached readings arrive here

    title("Devices stored in the remote")
    used = [d for d in devices if not d["empty"]]
    if used:
        say(f"  {'name':<18} {'slot':<6} {'id':<8} {'keys':<6} {'favs':<6} {'table':<7} pointer")
        for d in used:
            slot = "-" if d["slot"] is None else str(d["slot"] + 1)
            did = d.get("device_id")
            favs = d.get("favourite_count")
            say(f"  {d['name']:<18} {slot:<6} {('0x%04x' % did) if did is not None else '-':<8} "
                f"{d['key_count']:<6} {('-' if favs is None else str(favs)):<6} "
                f"{d['command_table_offset']:<7} 0x{d['ir_db_pointer']:04x}")
        slots_in_use = len([d for d in used if d["slot"] is not None])
        if SHOW["comment"]:
            extra = ""
            if slots_in_use > DEVICES_IN_MANUAL:
                extra = (f" - more than the {DEVICES_IN_MANUAL} devices the manual mentions, which "
                         f"is fine, the program does not assume a limit")
            say(f"  ({slots_in_use} of the {DEVICES_IN_MANUAL} device records the manual speaks of are "
                f"in use; the un-numbered record is the device type a page is made from{extra})")
            say("  (favs: byte +96 of the device record - it moved with the favourite experiment")
            say("   of 2026-12-12, docs/11 §B; '-' is a record without that field. A vendor-")
            say("   rewritten data set stores other values there - 1281 and 5 in the backup of")
            say("   2026-12-12 evening - so what the field counts in one is not known)")
        pages = [d for d in used if d.get("base_type_id") is not None]
        for d in pages:
            ovr = overridden_buttons(buf, devices, d)
            if ovr is None:
                continue
            say(f"  {d['name']!r} was made from {ovr['source']!r}: "
                f"{len(ovr['differs'])} of {ovr['compared']} buttons differ from its default")
    else:
        say("  none found in the bytes we read.")
        note("  The remote does not return the device table in every reading session; try")
        note(f"  --limit {READ_LIMIT_DEFAULT * 4:,}, or read a stored backup with --from FILE.")

    title("Activities")
    if activities:
        for a in activities:
            presses = [st for st in a["steps"] if st["device"]]
            delays = [st for st in a["steps"] if st["delay"] is not None]
            devs = []
            for st in a["steps"]:
                if st["device"] and st["device"] not in devs:
                    devs.append(st["device"])
            if not devs and a.get("assignment"):
                # an activity whose steps are stored elsewhere still names its devices
                asg = a["assignment"]
                devs = [asg["first"]]
                if asg["second"] not in devs and asg["first_id"] != asg["second_id"]:
                    devs.append(asg["second"])
            say(f"  {a['name']:<18} {len(presses)} key press(es) and {len(delays)} delay(s) "
                f"in {len(a['macros'])} macro(s)")
            say(f"  {'':<18} switches: {', '.join(devs) if devs else '-'}")
    else:
        say("  none found in the bytes we read.")

    # the settings record and the favourite table, decoded 2026-12-12 from single-change
    # backups (docs/11-favourite-and-language-2026-12-12.md)
    settings = parse_settings(buf)
    favourites = parse_favourites(buf, devices)
    title("Settings stored in the remote")
    if settings is None:
        say("  no settings record at the usual offset in this reading")
        note(f"  (looked for six u16s at offset {SETTINGS_OFFSET:,}; the remote may store them")
        note("   elsewhere - a fresh --backup-all and a diff against an older one would find it)")
    else:
        lang = SETTINGS_LANGUAGES.get(settings["language"])
        say(f"  language               {lang if lang else 'code ' + str(settings['language'])}")
        say(f"  screen brightness      {settings['brightness']} %")
        say(f"  sound volume           step {settings['volume']}")
        say(f"  backlight time         code {settings['backlight_time']}")
        say(f"  key lighting           {'on' if settings['key_light'] else 'off'}")
        devname = next((d["name"] for d in devices
                        if d.get("device_id") == settings["device_id"]), None)
        say(f"  device reference       0x{settings['device_id']:04x}"
            + (f" ({devname})" if devname else ""))
        if SHOW["comment"]:
            say("  (language codes seen: 0 English, 2 Spanish, 3 German, 4 Dutch. Brightness and")
            say("   key lighting are stored as they are shown - percent, and 1/0. Backlight time")
            say("   was 4 at 5 s and 6 at 6 s, volume 2 at 50 % and 3 at 75 %, so those two are")
            say("   step codes, not the values themselves. What the device reference names here")
            say("   is not known - it stayed on the UPC Box through every experiment.)")

    title("Favourites")
    if not favourites:
        say("  none stored")
    else:
        for f in favourites:
            say(f"  {f['name']:<22} ->  {f['device']}  (device 0x{f['device_id']:04x})")
        note("  (a favourite is a 130-byte record in region 0's slot table - 01, the device id,")
        note("   the name - not the all-FF 'favourites block' of region 2; docs/11 §A)")

    recs, _by_slot, directory, flags = learned_view(buf)
    if recs or directory:
        title("Learned codes")
        if directory:
            n_phys = sum(1 for r in recs if r["slot"] in flags)
            say(f"  {directory['count']} records, {directory['total']} bytes - {n_phys} of them")
            say("  flagged as physically recorded; --show lists every record and the buttons")
            say("  that use it, and the bytes of the ones no button references (docs/16)")
        else:
            say(f"  {len(recs)} record(s) found by scan; the directory does not validate in this")
            say("  reading - --show explains what that means (docs/16)")

    say()
    say(f"  {origin_line(buf)}")
    note("  Tip: --make-keymap keys.json writes a file you can fill with the button names,")
    note("       then --button-map keys.json shows names instead of key numbers.")
    note("  One device in detail: --show <name|number>     Save everything: --backup file.json")
    return 0


def activity_steps_for(activities, device, names):
    """Which of the device's buttons are used by an activity, and where."""
    out = []
    for a in activities:
        for n, macro in enumerate(a["macros"]):
            kind = ("start" if n == 0 else "stop" if n == 1 else f"macro {n + 1}")
            for i, st in enumerate(macro, 1):
                if st["device"] == device["name"]:
                    label = key_label(st["device"], st["key"], names)
                    out.append(f"{a['name']} - {kind} macro, step {i}"
                               + (f": {label}" if label else f": key 0x{st['key']:04x}"))
    return out


def cmd_show(args):
    code, data = load_or_read(args)
    if code:
        return code
    _identity, buf, source = data
    names = load_button_map(args)

    devices = parse_device_records(buf)
    activities = parse_activities(buf, devices)
    usable = [d for d in devices if not d["empty"]]

    # each device's own button table, used both by the device view and by the
    # activity view (to show which IR signal a pressed button uses)
    tables = {d["name"]: key_rows(buf, d["device_id"], d["key_count"])
              for d in devices if d.get("device_id") not in (None, 0xFFFF)}

    # the learned codes, once for the whole run (docs/16): the records, the slot map a mark
    # resolves through, the directory when it validates, the physical-record flags, and which
    # button rows point at which slot - the "Learned codes" section and every device's own
    # listing of the records no button references both read from these
    lview = learned_view(buf)
    refs = learned_refs(tables)
    unreferenced = [r for r in lview[0] if r["slot"] is None or r["slot"] not in refs]
    by_bytes = {}
    for r in lview[0]:
        by_bytes.setdefault(r["bytes"], []).append(r)

    def code_of(device_name, key):
        """The number of the IR signal this button uses, from that device's own table."""
        for r in tables.get(device_name) or []:
            if r["key"] == key:
                return r["code"]
        return None

    want = (args.show or "all").strip()
    if want in ("all", ""):
        picked_devices, picked_activities = usable, activities
    else:
        picked_devices = [d for d in usable
                          if d["name"].lower() == want.lower() or str(_slot_no(d)) == want]
        picked_activities = [a for a in activities if a["name"].lower() == want.lower()]
        if not picked_devices and not picked_activities:
            avail = ", ".join(d["name"] for d in usable) or "none"
            return fail(f"no device or activity called '{want}'. Available: {avail}")

    for d in picked_devices:
        title(f"Device: {d['name']}")
        label = "slot in remote" if d["slot"] is not None else "record type"
        value = (f"slot number {d['slot'] + 1}") if d["slot"] is not None else "device type record"
        say(f"  {label:<26} {value}")
        say(f"  stored at                 offset {d['offset']:,} in the exported data")
        say()
        say("  Interpreted fields")
        dev_id = d.get("device_id")
        if dev_id is None:
            say("      device type id            not stored in this record")
            say("      record header values      " + ", ".join(f"0x{v:04x}" for v in d.get("header_values", [])))
            note("      (unresolved)")
        else:
            code_set, sequence = d["ir_references"][1], d["ir_references"][2]
            if d.get("base_type_id") is not None:
                say(f"      device type id            0x{dev_id:04x} ({dev_id:>5})"
                    f"   based on library type 0x{d['base_type_id']:04x}")
                note("                                a page you created, from that library type")
            else:
                say(f"      device type id            0x{dev_id:04x} ({dev_id:>5})")
                note("                                from the device library")
            say(f"      second reference          0x{code_set:04x} ({code_set:>5})")
            say(f"      third reference           0x{sequence:04x} ({sequence:>5})")
            note("      (the two references point into the IR library; what exactly they select")
            note("       is not determined)")
        row_count = len(tables.get(d["name"]) or [])
        say(f"      keys on its page          {d['key_count']:>5}"
            f"   (its table holds {row_count}"
            f" {'entry' if row_count == 1 else 'entries'})")
        say(f"      key table entry           {d['command_table_offset']:>5}")
        note(f"                                (72-byte entries -> entry #{d['command_table_offset'] // 72})")
        if d.get("favourite_count"):
            say(f"      favourites for it         {d['favourite_count']:>5}")
        used_by = activity_steps_for(activities, d, names)
        if used_by:
            say()
            say("  Used by these activities")
            for entry in used_by:
                say(f"      {entry}")
        say()
        rows = tables.get(d["name"]) or []          # computed once above, for every device
        ovr = overridden_buttons(buf, devices, d)
        marked = [r for r in rows if r.get("marks") != b"\x00\x00\x00"]
        say("  Buttons of this device")
        if not rows:
            say("      not present in the part that was read")
            verb("      the button tables sit further into the memory (around 75,000), so read")
            verb("      deeper and save it:   --limit 131072 --backup deep.json")
            note("      (a reading stopped half way leaves the remote sending nothing until its")
            note("       power is cycled, so the whole window is the safe amount to read)")
        else:
            counted = d.get("key_count")
            agree = "match" if len(rows) == counted else "do NOT match"
            say(f"      {len(rows)} rows; the record says {counted} buttons - the counts {agree}")
            if SHOW["verbose"]:
                for r in rows:
                    label = key_label(d["name"], r["key"], names) or "(button name unknown)"
                    say(f"      key 0x{r['key']:04x} ({r['key']:>3})  {label:<22}"
                        f"entry 0x{r['entry']:04x}  code 0x{r['code']:04x}  flags 0x{r['flags']:04x}"
                        + (f"  marks {r['marks'].hex(' ')}" if r.get("marks") != b"\x00\x00\x00"
                           else ""))
                listed = {r["key"] for r in rows}
                gap = [k for k in range(max(listed) + 2) if k not in listed]
                if gap:
                    say(f"      {len(gap)} button numbers have no row "
                        f"({', '.join(hex(g) for g in gap[:8])}{'...' if len(gap) > 8 else ''})")
                note("      (a page can have buttons that carry no IR code of their own -")
                note("       navigation keys and such - so an activity may name a button number")
                note("       that is not in this table; that is normal, not a reading error)")
            if marked:
                recs, by_slot = lview[0], lview[1]
                say(f"      re-recorded keys: {len(marked)} - row(s) carrying a learned-code")
                note("      marker (the marks bytes; the first mark byte is the number of the")
                note("      learned-record directory slot the button now uses - docs/12, and")
                note("      docs/16: a slot number, not the record's place in the area):")
                for r in marked:
                    lab = key_label(d["name"], r["key"], names)
                    say(f"        key 0x{r['key']:04x} ({r['key']:>3}){'  ' + lab if lab else '':<22}"
                        f"entry 0x{r['entry']:04x}  code 0x{r['code']:04x}"
                        f"  marks {r['marks'].hex(' ')}")
                    idx = r["marks"][0]
                    rec = by_slot.get(idx)
                    if rec is None and not by_slot and idx < len(recs):
                        rec = recs[idx]        # no directory in this reading: the scan order
                    if rec is not None:
                        where = f"slot {idx}, " if rec["slot"] is not None else ""
                        say(f"          learned record {where}{len(rec['bytes']):,} bytes at "
                            f"offset {rec['offset']:,} in the exported data, as stored:")
                        hx = rec["bytes"].hex(" ")
                        for i in range(0, len(hx), 72):
                            say(f"            {hx[i:i + 72]}")
                    elif by_slot:
                        say(f"          the marks name directory slot {idx} - the directory holds "
                            f"{len(by_slot)} records, so nothing resolves there")
                    else:
                        say(f"          learned record {idx}: not in this reading")
                note("      (docs/12: the record bytes are the IR code exactly as the remote")
                note("       stored it. Turning them into Pronto HEX needs the record format -")
                note("       the payload is not a run of mark/space lengths in any common unit,")
                note("       and the 12 bytes after '3f 7f 14' change completely between two")
                note("       recordings of the same code, so the timing lives somewhere else.)")
            if ovr is None:
                if not marked and not SHOW["verbose"]:
                    say(f"      re-recorded keys: none of {len(rows)} rows carries a mark")
                    note("      (this is a factory page, and no default page is stored to")
                    note("       compare it with; -v lists every key with its stored code)")
            elif not ovr["differs"]:
                say(f"      keys differing from the default page: none - all {ovr['compared']}")
                say(f"      buttons are exactly as in the default page of device type {ovr['source']!r}")
            else:
                say(f"      keys differing from the default page: {len(ovr['differs'])} of "
                    f"{ovr['compared']} -")
                say(f"      the page was made from device type {ovr['source']!r}:")
                note("      (per row: entry is the button's index in the device's own command")
                note("       list, code the number of the IR signal it sends; the arrow shows")
                note("       what the library default of that device type has there instead,")
                note("       so the row is a button whose entry or code was re-pointed -")
                note("       docs/01 §10.2. Rows not listed here are exactly as the default.")

                def hx(v):
                    return f"0x{v:04x}" if v is not None else "   -  "

                for e in ovr["differs"]:
                    lab = key_label(d["name"], e["key"], names)
                    df = e["default"]
                    say(f"        key 0x{e['key']:04x} ({e['key']:>3}){'  ' + lab if lab else '':<22}"
                        f"entry {hx(df['entry'] if df else None)} -> {hx(e['row']['entry'])}"
                        f"   code {hx(df['code'] if df else None)} -> {hx(e['row']['code'])}"
                        + (f"   flags 0x{df['flags']:04x} -> 0x{e['row']['flags']:04x}"
                           if df and df["flags"] != e["row"]["flags"] else ""))
            if unreferenced:
                say(f"      learned records no button row references: {len(unreferenced)} -")
                say("      none of them is linked to a device in the data:")
                shown = unreferenced[:24]
                for r in shown:
                    lab = f"slot {r['slot']:>3}" if r["slot"] is not None else "scan  ?  "
                    dupes = [x for x in by_bytes[r["bytes"]] if x is not r]
                    cp = (" - byte-identical to "
                          + ", ".join(f"slot {x['slot']}" if x["slot"] is not None
                                      else f"offset {x['offset']:,}" for x in dupes)) if dupes else ""
                    say(f"        {lab}  {len(r['bytes']):>4} B  at {r['offset']:,}  "
                        f"{learned_status(r, lview[3])}{cp}")
                if len(unreferenced) > len(shown):
                    say(f"        ... and {len(unreferenced) - len(shown)} more - the 'Learned "
                        f"codes' section below lists them all")
                note("      (a physical-button reprogramming writes no button mark at all, so")
                note("       its record stays unreferenced here and is only recognisable by its")
                note("       slot flag; the 'Learned codes' section below lists them with their")
                note("       bytes - docs/16)")
        say()
        say("  Raw record (exactly as stored)")
        for i in range(0, len(d["raw"]), 96):
            say(f"      {d['raw'][i:i + 96]}")
        say()

    for a in picked_activities:
        title(f"Activity: {a['name']}")
        say(f"  stored at                 offset {a['offset']:,}")
        asg = a.get("assignment")
        if asg:
            if asg["first_id"] == asg["second_id"]:
                say(f"  devices it switches      {asg['first']} (0x{asg['first_id']:04x})")
                note("                           a one-device activity: both entries name the")
                note("                           same device, stored with the device id twice")
            else:
                say(f"  devices it switches      {asg['first']} (0x{asg['first_id']:04x}) and "
                    f"{asg['second']} (0x{asg['second_id']:04x})")
            third = asg.get("extra")
            if third:
                who = ([d["name"] for d in devices if d.get("device_id") == third]
                       or [d["name"] for d in devices if d.get("base_type_id") == third])
                say(f"      third reference           0x{third:04x} ({third})"
                    + (f"  - the library type your device {', '.join(who)} is built from"
                       if who else "   (no stored device uses this id as its type)"))
                note("                           manual 4.2.4: a device page can take its volume keys")
                note("                           and its programme keys from another device, so this")
                note("                           third entry is probably that link; which of the")
                note("                           three entries is which is not proven")
        note("  Macros: a start macro and a stop macro (manual chapter 4.3), each announced by a")
        note("  step-count byte and stored as 6-byte steps (device, key, value).")
        for n, macro in enumerate(a["macros"]):
            say()
            kind = ("start macro" if n == 0 else "stop macro" if n == 1 else f"macro {n + 1}")
            if len(a["macros"]) != 2:
                kind += "   (order as stored; start/stop only certain when there are two)"
            say(f"  {kind}   {len(macro)} step(s)")
            for i, st in enumerate(macro, 1):
                if st["delay"] is not None:
                    say(f"      {i:>2}. {'delay ' + format(st['delay'], '.2f') + ' s':<22}"
                        f"- {'':12} {'':19} ({st['value']} ticks = "
                        f"{st['delay']:.2f} s at 1/1024 s)")
                    continue
                label = key_label(st["device"], st["key"], names)
                code = code_of(st["device"], st["key"])
                say(f"      {i:>2}. {label if label else '(button name unknown)':<22}"
                    f"- {st['device']:<12} key 0x{st['key']:04x} ({st['key']:>3})"
                    + (f"  code 0x{code:04x}       " if code is not None else "  no code row   ")
                    + f"value 0x{st['value']:04x}   (at {st['offset']:,})")
            if any(st["device"] and not key_label(st["device"], st["key"], names) for st in macro):
                note("      (button names unknown - run --make-keymap, fill the file, use --button-map)")
        note("  The 'code' column is the number of the IR signal in your remote's own code list,")
        note("  which is where a re-recorded button ends up: the same key number, another code.")
        note("  The 'value' column is the third field of the stored step; what it selects is not")
        note("  decoded yet. Every step's raw bytes stay unchanged in the backup file.")
        say()

    render_learned_section(*lview, refs, names)

    note("Note: fields marked (inferred) were derived from the structure of the data and from")
    note("the Philips manual, not from a specification. The raw bytes are always shown, so")
    note("nothing depends on the interpretation being right.")
    return 0


def _slot_no(d):
    return -1 if d["slot"] is None else d["slot"] + 1


def cmd_make_keymap(args):
    """Write a template so the user can label the key numbers with the button names."""
    code, data = load_or_read(args)
    if code:
        return code
    _identity, buf, source = data
    devices = parse_device_records(buf)
    activities = parse_activities(buf, devices)
    used = {}
    for a in activities:
        for st in a["steps"]:
            if st["device"]:
                used.setdefault(f"{st['device']}/{st['key']:04x}", []).append(a["name"])
    # every button that the device's own table lists (verified: one row per button), plus the
    # ones the activities press. An earlier version also scanned for the device id anywhere in
    # the data, which invented buttons that do not exist.
    keys = {}
    for d in sorted((x for x in devices if not x.get("empty")
                     and x.get("device_id") not in (None, 0xFFFF)), key=lambda x: x["offset"]):
        for r in key_rows(buf, d["device_id"], d["key_count"]):
            k = f"{d['name']}/{r['key']:04x}"
            keys[k] = f"used by the activity {', '.join(used[k])}" if k in used \
                else f"a button of {d['name']}"
    for k, v in used.items():
        keys.setdefault(k, f"used by the activity {', '.join(v)}")
    out = pathlib.Path(args.make_keymap)
    doc = {"_how": ("Replace the text on the right with the button name you see on the remote, "
                    "keep the left side as it is, then run:  --button-map " + out.name +
                    "   (key numbers belong to a device: the same number is another button on "
                    "another device). You do not have to fill in everything - unknown numbers "
                    "are simply shown without a name."),
           "keys": {k: (f"used by activity {', '.join(used[k])}" if k in used else "TODO")
                    for k in sorted(keys)}}
    out.write_text(json.dumps(doc, indent=2))
    say(f"  wrote {len(doc['keys'])} button(s) of "
        f"{len({k.split('/')[0] for k in doc['keys']})} device(s) to {out.resolve()}")
    note("  Open the file in an editor and replace the text with the button names, then use")
    note(f"  --button-map {out.name}")
    note("  Start with the ones marked 'used by activity': those you can see on the screen now.")
    return 0


def _diff_groups(old, new, gap=32):
    """Byte ranges in which the two readings differ."""
    diff = [i for i in range(min(len(old), len(new))) if old[i] != new[i]]
    if not diff:
        return []
    out, start = [], diff[0]
    for prev, i in zip(diff, diff[1:]):
        if i - prev > gap:
            out.append((start, prev))
            start = i
    out.append((start, diff[-1]))
    return out


def storage_section(old_identity, new_identity):
    """What the remote's own counter says the changes cost.

    Careful with the sign, this was read backwards for a long time: the counter at 0x2A counts
    what is STORED, not what is free - the vendor capture shows it following the size of the data
    set the PC software downloads, byte for byte (docs/08-vendor-capture.md §7). So the number
    going down means something was deleted, and the remote never says how much room is left.
    """
    def size_of(p):
        return parse_identity(p)["data_set_size"] if p and len(p) >= 0x2E else None

    before, after = size_of(old_identity), size_of(new_identity)
    title("Storage reported by the remote")
    if after is None:
        say("  not available: the newer reading is a raw capture, which does not contain the")
        say("  self-description record. Read the remote, or use a file written by --backup.")
        return
    if before is None:
        say(f"  stored data set now: {after:,} bytes")
        note("  The older file has no self-description record in it (it is a raw capture), so the")
        note("  cost of these changes cannot be calculated. A file written by --backup has one.")
        return
    say(f"  stored in the older reading   {before:,} bytes")
    say(f"  stored now                    {after:,} bytes")
    moved = after - before
    if moved > 0:
        say(f"  these changes added         {moved:,} bytes")
        note("  (a rough figure, and only for this kind of change: creating a device with 53")
        note("   buttons costs far more than re-recording one button. Change one thing at a time")
        note("   and this number becomes the answer for that thing.)")
    elif moved < 0:
        say(f"  these changes removed       {-moved:,} bytes")
        note("  (the remote compacts when it takes a new data set: the vendor software deletes an")
        note("   entry by sending the whole set again without it, which is why the number moves")
        note("   by more than the deleted record itself.)")
    else:
        say("  the stored size did not change")
    old_info = parse_identity(old_identity) if old_identity else {}
    new_info = parse_identity(new_identity)
    for key, values in new_info["other_counters"].items():
        was = old_info.get("other_counters", {}).get(key)
        if was is not None and was != values:
            say(f"  counter at {key} also moved: {was:,} -> {values:,}")
            note(f"                     (what it counts is not known)")
    note("  The remote does not report free space anywhere we have read, so 'how much more fits'")
    note("  cannot be answered from it - only the size of what is in there now.")


def cmd_changes(args):
    """Compare the remote (or a file) with an older backup and say what changed on it."""
    code, data = load_or_read(args)
    if code:
        return code
    new_identity, new_buf, source = data
    path = pathlib.Path(args.changes)
    if not path.exists():
        return fail(f"cannot read {path}.", "Give the file name of a backup made with --backup.")
    try:
        doc = json.loads(path.read_text())
        old_buf = base64.b64decode(doc["export_base64"])
        old_when = doc.get("created", "unknown date")
        rec = doc.get("self_description_record") or {}
        old_identity = bytes.fromhex(rec["raw_hex"].replace(" ", "")) if rec.get("raw_hex") else None
    except (json.JSONDecodeError, KeyError, ValueError):
        old_buf = path.read_bytes()          # maybe a raw window from the professional tools
        old_when = "raw capture"
        old_identity = None
    old_buf = reader_coords(old_buf)         # a headerless payload gets its window header back,
                                             # so both sides are in the reader's coordinates
    if old_buf == new_buf[:len(old_buf)]:
        say()
        say("  Nothing changed: the remote holds exactly the same bytes as that backup.")
        return 0

    title("What changed on the remote")
    say(f"  older backup   {path}  (from {old_when})")
    say(f"  newer data     {source}")
    n = min(len(old_buf), len(new_buf))
    tail_note = ""
    if n > WINDOW_BYTES and old_buf[WINDOW_BYTES:n] == bytes(n - WINDOW_BYTES):
        # the older file is one of the images that end at the window and are empty after it,
        # while a live reading has a few bytes more: that difference is the file, not the remote
        n = WINDOW_BYTES
        tail_note = (f"  note: the older file holds nothing past {WINDOW_BYTES:,} bytes, so the few\n"
                     f"        bytes this reading has beyond that were left out of the comparison.")
    if abs(len(old_buf) - len(new_buf)) > 4096:
        say(f"  note: the two readings have different depths - {len(old_buf):,} bytes in the old")
        say(f"        one, {len(new_buf):,} in the new. Only the first {n:,} bytes can be compared;")
        say(f"        compare two readings taken the same way to get a complete answer.")
    if tail_note:
        say(tail_note)
    groups = _diff_groups(old_buf[:n], new_buf[:n])
    changed = sum(hi - lo + 1 for lo, hi in groups)
    say(f"  {changed:,} of {n:,} bytes differ, in {len(groups)} area(s)")
    explained = set()
    # the learned-record directories (docs/12, docs/16), parsed once so the comparison section
    # below and the area labels can talk about slots instead of raw offsets
    old_d = learned_directory(old_buf[:n])
    new_d = learned_directory(new_buf[:n])
    max_cnt = max((d["count"] for d in (old_d, new_d) if d), default=0)
    max_tot = max((d["total"] for d in (old_d, new_d) if d), default=0)
    storage_section(old_identity, new_identity)

    def slots(buf):
        return {d["slot"]: d for d in parse_device_records(buf)
                if d.get("slot") is not None and not d.get("empty")
                and d.get("device_id") not in (None, 0xFFFF)}

    old_devs, new_devs = slots(old_buf), slots(new_buf)
    title("Devices")
    for slot in sorted(set(old_devs) | set(new_devs)):
        o, nn = old_devs.get(slot), new_devs.get(slot)
        if o and not nn:
            say(f"  slot {slot + 1}: {o['name']!r} is gone")
        elif nn and not o:
            say(f"  slot {slot + 1}: NEW device {nn['name']!r} "
                f"(type 0x{nn['device_id']:04x}, {nn['key_count']} buttons)")
            for r in key_rows(new_buf, nn["device_id"], nn["key_count"]):
                for off in range(r["offset"], r["offset"] + KEY_ROW_SIZE):
                    explained.add(off)
        elif o and nn and o["raw"] != nn["raw"]:
            say(f"  slot {slot + 1}: {o['name']!r} record changed")
            for field, label in (("name", "name"), ("device_id", "device type id"),
                                 ("key_count", "buttons on the page"),
                                 ("command_table_offset", "key table entry"),
                                 ("ir_db_pointer", "flash pointer")):
                if o.get(field) != nn.get(field):
                    say(f"      {label:<22} {o.get(field)!r}  ->  {nn.get(field)!r}")
            continue
        if o and nn and o["raw"] != nn["raw"]:
            for i in range(min(len(o["raw"]), len(nn["raw"]))):
                if o["raw"][i] != nn["raw"][i]:
                    explained.add(o["offset"] + i)

    names = load_button_map(args)
    title("Buttons (the 13-byte entry per button in each device's table)")
    found_any = compared = 0
    for slot, nd in sorted(new_devs.items()):
        od = old_devs.get(slot)
        if not od or od.get("device_id") != nd.get("device_id"):
            continue                       # new or replaced device: no table to compare with
        want = nd.get("key_count") or 0
        old_rows = {r["key"]: r for r in key_rows(old_buf, od.get("device_id"), want)}
        new_rows = {r["key"]: r for r in key_rows(new_buf, nd.get("device_id"), want)}
        if len(old_rows) < max(4, want // 2):
            # reporting "everything added" here would be a lie: the older reading simply did not
            # reach the table, so there was nothing to compare against.
            say(f"  {nd['name']:<14} {len(new_rows):>3} entries now, {len(old_rows)} in the older"
                f" reading  -  too shallow to compare")
            continue
        compared += 1
        say(f"  {nd['name']:<14} {len(new_rows):>3} entries on both sides")
        for key in sorted(set(old_rows) | set(new_rows)):
            o, nn = old_rows.get(key), new_rows.get(key)
            label = key_label(nd["name"], key, names) or "(button name unknown)"
            if o and nn and (o["entry"], o["code"], o["flags"], o.get("marks")) != (
                    nn["entry"], nn["code"], nn["flags"], nn.get("marks")):
                found_any += 1
                say(f"      CHANGED  key 0x{key:04x} ({key})  {label}")
                say(f"               entry {o['entry']} code {o['code']}  ->  "
                    f"entry {nn['entry']} code {nn['code']}")
                if o.get("marks") != nn.get("marks"):
                    say(f"               marks {o.get('marks', b'').hex(' ')}  ->  "
                        f"{nn.get('marks', b'').hex(' ')}")
                say(f"               {o['raw']}")
                say(f"            -> {nn['raw']}")
                for off in range(o["offset"], o["offset"] + KEY_ROW_SIZE):
                    explained.add(off)
            elif nn and not o:
                found_any += 1
                say(f"      ADDED    key 0x{key:04x} ({key})  {label}")
            elif o and not nn:
                found_any += 1
                say(f"      REMOVED  key 0x{key:04x} ({key})")
    if not compared:
        say("  Nothing could be compared: the older reading does not reach the button tables.")
        note("  Take both readings the same way, for example")
        note("      --limit 131072 --backup before.json     and later     --changes before.json")
    elif not found_any:
        say("  No button entry changed.")
        note("  A re-recorded IR code does not have to change the entry: the code can be rewritten")
        note("  where it is stored, so if you re-recorded a button, compare again after changing")
        note("  exactly one button and look at the 'Other changed' section below - that is where")
        note("  the code area is.")

    title("Learned codes (the directory at 61,092 - docs/12, docs/16)")
    if not old_d and not new_d:
        say("  no learned-record directory validates in either reading - changed bytes in the")
        say("  learned area are listed under 'Other changed bytes' below")
    else:
        if old_d and new_d:
            say(f"  {old_d['count']} records ({old_d['total']} bytes)  ->  "
                f"{new_d['count']} records ({new_d['total']} bytes)")
        elif new_d:
            say(f"  newer reading: {new_d['count']} records ({new_d['total']} bytes)")
        else:
            say(f"  older reading: {old_d['count']} records ({old_d['total']} bytes)")
        old_slots = {s["slot"]: s for s in old_d["slots"]} if old_d else {}
        new_slots = {s["slot"]: s for s in new_d["slots"]} if new_d else {}
        new_flags = learned_slot_flags(new_buf[:n], new_d["count"] if new_d else None)
        new_recs = ({s["slot"]: new_buf[s["at"]:s["at"] + s["length"]]
                     for s in new_d["slots"]} if new_d else {})
        said = 0
        for slot in sorted(set(old_slots) | set(new_slots)):
            o, nn = old_slots.get(slot), new_slots.get(slot)
            if o and nn:
                ob = old_buf[o["at"]:o["at"] + o["length"]]
                nb = new_buf[nn["at"]:nn["at"] + nn["length"]]
                if ob == nb and o["at"] == nn["at"]:
                    continue                       # untouched: nothing to say
                if ob == nb:
                    say(f"  slot {slot}: record moved {o['at']:,} -> {nn['at']:,} - the area was")
                    say("               compacted around it; the old copy is stale bytes (docs/16)")
                else:
                    gone = not any(ob == b for b in new_recs.values())
                    say(f"  slot {slot}: record changed, {len(ob)} B -> {len(nb)} B"
                        + (" - and the old record is gone: the slot was reused for a new one"
                           if gone else ""))
            elif nn and not o:
                nb = new_buf[nn["at"]:nn["at"] + nn["length"]]
                dup = next((s2 for s2, b in new_recs.items() if s2 != slot and b == nb), None)
                say(f"  slot {slot}: NEW record, {len(nb)} B at {nn['at']:,}"
                    + (" - physically recorded (slot flag)" if slot in new_flags else ""))
                if dup is not None:
                    say(f"               byte-identical to slot {dup}'s record: the device stored")
                    say("               a copy, not a fresh recording (docs/16)")
            elif o and not nn:
                say(f"  slot {slot}: record removed (the count fell)")
            said += 1
        if not said:
            say("  every record sat in the same slot with the same bytes")
        for s in (new_d or old_d)["slots"]:
            explained.add(s["entry_at"])
        explained.update(range(LEARNED_DIR_TAIL, LEARNED_DIR_TAIL + 4))
        note("  (a physical-button reprogramming writes no button mark: its record appears here")
        note("   as a NEW record nobody references, flagged `01 00 NN 00` in the settings area -")
        note("   --show lists it with its bytes under 'Learned codes')")

    title("Activities")
    old_acts = {a["name"]: a for a in parse_activities(old_buf, list(old_devs.values()))}
    new_acts = {a["name"]: a for a in parse_activities(new_buf, list(new_devs.values()))}
    for name in sorted(set(old_acts) | set(new_acts)):
        o, nn = old_acts.get(name), new_acts.get(name)
        if o and not nn:
            say(f"  {name!r} was removed")
        elif nn and not o:
            say(f"  {name!r} is new ({len(nn['macros'])} macro(s))")
        elif o and nn:
            if [len(m) for m in o["macros"]] != [len(m) for m in nn["macros"]]:
                say(f"  {name!r}: macro lengths {' -> '.join(str([len(m) for m in x]) for x in (o, nn))}")
            elif o["assignment"] != nn["assignment"]:
                say(f"  {name!r}: the devices it works with changed")
            else:
                say(f"  {name!r}: same steps as before")

    rest = [g for g in groups if not any(off in explained for off in range(g[0], g[1] + 1))]
    total_rest = sum(hi - lo + 1 for lo, hi in rest)
    title("Other changed bytes")
    if not rest:
        say("  none - every difference is explained by the records above")
    for lo, hi in rest[:12]:
        if lo < 3000:
            where = "device/activity table"
        elif SETTINGS_OFFSET - 32 <= lo <= SETTINGS_OFFSET + 32:
            where = f"settings record (decoded by --info, docs/11)"
        elif LEARNED_FLAG_WINDOW[0] <= lo < LEARNED_FLAG_WINDOW[1]:
            where = "physical-record flag area (docs/16)"
        elif max_cnt and LEARNED_DIR_TAIL - 4 * max_cnt <= lo < LEARNED_DIR_TAIL + 4:
            where = "learned-record directory (docs/16)"
        elif max_tot and LEARNED_AREA_START <= lo < LEARNED_AREA_START + max_tot + 8:
            where = "learned-record area (docs/12, docs/16)"
        elif FAV_SLOT_OFFSET - 4 * FAV_SLOT_SIZE <= lo < FAV_SLOT_OFFSET + 8 * FAV_SLOT_SIZE:
            where = "favourite table (decoded by --info, docs/11)"
        else:
            where = "IR code and library data area"
        say(f"  {lo:>7,} .. {hi:>7,}  ({hi - lo + 1:>5} bytes)  in the {where}")
        say(f"      before {old_buf[lo:min(hi + 1, lo + 24)].hex(' ')}")
        say(f"      after  {new_buf[lo:min(hi + 1, lo + 24)].hex(' ')}")
    if len(rest) > 12:
        say(f"  ... and {len(rest) - 12} more area(s)")
    say()
    say(f"  {len(groups) - len(rest)} of {len(groups)} changed area(s) are explained above;")
    say(f"  {total_rest:,} of {changed:,} changed bytes are not decoded yet.")
    if total_rest:
        note("  Changed bytes in the code area are normal: a re-recorded button writes its new IR")
        note("  signal there, and the signal blocks are also where the remote keeps learned codes.")
    note("  The general settings (language, brightness, backlight time, key light, volume) are")
    note(f"  stored in the window and decoded by --info: the settings record sits at offset")
    note(f"  {SETTINGS_OFFSET:,} of this reading, and a change to one of them shows up as a few")
    note("  bytes there in 'Other changed bytes' above (docs/11).")
    return 0


def cmd_backup(args):
    code, data = load_or_read(args)
    if code:
        return code
    identity, buf, source = data
    out = pathlib.Path(args.backup)
    profiles = find_profiles(buf)
    extra = parse_extra_profiles(buf, profiles)
    devices = parse_device_records(buf)
    activities = parse_activities(buf, devices)
    # stored without the bulky hex blobs: the raw export below contains every byte anyway
    lean_activities = [{"name": a["name"], "offset": a["offset"],
                        "devices": a["device_names"],
                        "assignment": a["assignment"],
                        "macros": [[{k: v for k, v in st.items()} for st in macro]
                                   for macro in a["macros"]]} for a in activities]

    payload = {
        "format": "philips-prestigo-srt9320-backup/1",
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "device": PRODUCT_NAME,
        "usb_id": f"{VENDOR_ID:04x}:{PRODUCT_ID:04x}",
        "device_revision_usb_descriptor": device_revision(),
        "source": source,
        "self_description_record": ({"decoded": parse_identity(identity), "raw_hex": identity.hex(" ")}
                                    if identity else None),
        "bytes_exported": len(buf),
        "sha256_export": hashlib.sha256(buf).hexdigest(),
        "profiles": [{k: v for k, v in p.items()} for p in profiles],
        "activities": lean_activities,
        "other_name_records": extra,
        "export_base64": None,          # filled below
        "restore": {
            "possible_with_this_file": False,
            "why": "The Philips software writes profiles back with a command we have not "
                   "reverse engineered yet (its interface calls it DownloadUserData). This "
                   "backup keeps every byte of the profile data, so it can be written back "
                   "once that command is known. Nothing in this tool has ever been sent to "
                   "the remote.",
        },
    }
    if not buf:
        return fail("there is nothing to save: this reading came back empty.",
                    "a backup with 0 bytes is worse than no backup, because it looks like one; "
                    "nothing was written to " + str(out) + ". Read the remote again once it will "
                                                 "send data (docs/06-read-and-update-procedure.md "
                                                 "§A, or --from FILE to re-save a reading you have)")
    payload["export_base64"] = base64.b64encode(buf).decode("ascii")

    # written via a temporary file in the same directory, so that a failing or empty reading can
    # never replace a backup that was good - the rename is the last step and the only one that
    # touches the name the user asked for.
    tmp = out.with_name(out.name + ".part")
    try:
        tmp.write_text(json.dumps(payload, indent=2))
        if out.exists():
            keeper = out.with_name(out.name + ".previous")
            os.replace(out, keeper)
            say(f"  the file that was there before is kept as {keeper.name}")
        os.replace(tmp, out)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise
    say(f"  saved {len(profiles)} device record(s), {len(activities)} activity/activities and "
        f"{len(buf):,} bytes of exported data")
    if out.suffix.lower() in (".bin", ".img", ".raw"):
        note(f"  note: {out.name} is a plain text (JSON) file, not a binary dump - the name only")
        note(f"        says where it came from. The exact bytes are inside, base64-encoded.")
    say(f"  file     {out.resolve()}")
    say(f"  checksum {payload['sha256_export'][:32]}...")
    say()
    note("  Check it:      --from " + str(out) + " --show")
    return 0


# The file names --backup-all writes, matching what the regions are called around here - every
# name carries its region number, the way code_builds_1.bin does: region 0 is the window --info
# reads, the rest are the regions the vendor software writes down (docs/08-vendor-capture.md).
# Region 4 is not in the list: the remote refuses it without arguments (status 0x63), and
# cmd_backup_all records that in the manifest instead of guessing.
REGION_FILES = {
    0: "user_data_0.bin",
    1: "code_builds_1.bin",
    2: "favourites_2.bin",
    3: "icon_data_3.bin",
    5: "code_5.bin",
    6: "icon_index_6.bin",
}


def cmd_backup_all(args):
    """Read every region the remote has and write each one to its own file, with a manifest.

    One run, one device handle, every region read to its announced end - the discipline the whole
    tool is built on, so a backup-all that finishes has also proved the remote healthy. A region
    that stops short is NOT written: a half region that looks like a whole one is worse than none,
    and the manifest then says exactly which files are on disk.
    """
    dev, code = open_or_fail()
    if code:
        return code
    dev = settle(dev, quiet=args.quiet)
    if dev is False:
        return fail("the remote kept streaming and did not settle.",
                    "take its power out for 10 seconds (unplugging USB alone does not reset it), "
                    "plug it back in and try again")
    out = pathlib.Path(args.backup_all) if isinstance(args.backup_all, str) else \
        pathlib.Path(dt.datetime.now().strftime("prestigo-backup-%Y%m%d-%H%M%S"))
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return fail(f"cannot create {out}: {e}")
    sink = {"bulk": bytearray(), "int": bytearray()}
    manifest = {
        "format": "philips-prestigo-srt9320-backup-all/1",
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool": f"philips_prestigo_srt9320.py {TOOL_VERSION}",
        "device": PRODUCT_NAME,
        "usb_id": f"{VENDOR_ID:04x}:{PRODUCT_ID:04x}",
        "directory": str(out.resolve()),
        "self_description": None,
        "regions": {},
        "not_read": {},
    }
    title(f"Backing up every region to {out.resolve()}")

    def save_manifest():
        # rewritten after every region: a run that stops half way still leaves a manifest that
        # says exactly which files are on disk and which are not
        tmp = out / "manifest.json.part"
        tmp.write_text(json.dumps(manifest, indent=2))
        os.replace(tmp, out / "manifest.json")

    try:
        identity = ask_identity(dev, sink)
        if identity:
            manifest["self_description"] = {"decoded": parse_identity(identity),
                                            "raw_hex": identity.hex(" ")}
        save_manifest()
        for region in range(7):
            name = REGION_FILES.get(region, f"region_{region}.bin")
            t0 = time.monotonic()
            meter = None if args.quiet else Progress(f"region {region}")
            try:
                got = read_region(dev, sink, region, progress=not args.quiet, meter=meter)
            except KeyboardInterrupt:
                CANCEL["asked"] = "Ctrl+C"
                got = None
            finally:
                if meter:
                    meter.finish()
            if got is None:
                if CANCEL["asked"]:
                    say(f"  stopped ({CANCEL['asked']}); the files written so far are on disk and "
                        "the manifest says which")
                    say("  the region that was being read is left half-finished: the remote may "
                        "not start another transfer until its power has been out for 10 seconds")
                    save_manifest()
                    return 130
                return fail(f"the remote did not answer the request for region {region}",
                            "run --regions to see what it answers; a transfer left half-finished "
                            "needs a power cycle (docs/01-protocol.md §6 rule 8)")
            announced, payload, done = got
            sink["bulk"].clear()          # the region lives in `payload` now; keep the sink small
            if not announced:
                status = SESSION.get("last_status", 0)
                why = (f"refused, status {status:#04x}" if status else "announced 0 bytes")
                if region == 4 and status == 0x63:
                    why += " - it wants the six-byte form: --region 4 --region-arg A,B,V"
                manifest["not_read"][str(region)] = why
                save_manifest()
                say(f"  region {region}: {why}")
                continue
            if not done:
                manifest["not_read"][str(region)] = (
                    f"incomplete: {len(payload):,} of {announced:,} bytes ({STOP['reason']})")
                save_manifest()
                return fail(f"region {region} stopped at {len(payload):,} of {announced:,} bytes",
                            "no partial file was written. The remote may need its power out for 10 "
                            "seconds before it will send again (docs/01-protocol.md §6 rule 8)")
            path = out / name
            if path.exists():
                os.replace(path, path.with_name(path.name + ".previous"))
            tmp = path.with_name(path.name + ".part")
            tmp.write_bytes(payload)
            os.replace(tmp, path)
            digest = hashlib.sha256(payload).hexdigest()
            manifest["regions"][str(region)] = {
                "file": name, "announced": announced, "bytes": len(payload),
                "sha256": digest, "seconds": round(time.monotonic() - t0, 1),
                "framing": SESSION.get("framing", "framed"), "complete": True,
            }
            save_manifest()
            say(f"  region {region} -> {name}  {len(payload):,} bytes  "
                f"sha256 {digest[:16]}  ({time.monotonic() - t0:.1f} s)")
        say()
        total = sum(r["bytes"] for r in manifest["regions"].values())
        say(f"  {len(manifest['regions'])} region(s), {total:,} bytes, in {out.resolve()}")
        if manifest["not_read"]:
            say("  not read: " + "; ".join(f"region {k}: {v}"
                                           for k, v in manifest["not_read"].items()))
        note("  manifest.json has every size, checksum and the self-description record.")
        return 0
    finally:
        close_device(dev)


# ------------------------------------------------------------- data acquisition
def reader_coords(buf):
    """A buffer of exactly WINDOW_BYTES is a headerless payload: the vendor export and the
    backup-all region files are the window without its 4-byte length header (docs/15 §B). The
    reader's own coordinates carry that header - a live reading is `[u32 length][payload]`, and
    the fixed offsets below assume it (docs/11: the settings record at file 16,702 is
    SETTINGS_OFFSET here) - so put the header back rather than let every fixed offset read four
    bytes off. A buffer that is already the full stream, or of any other size, is untouched."""
    if len(buf) == WINDOW_BYTES and buf[:4] != WINDOW_HEADER:
        return WINDOW_HEADER + buf
    return buf


def wanted_bytes(args):
    """How much of the window this command needs, so a reading can be judged against it.

    The overview is complete at the end of the device and activity tables; everything that names
    buttons (`--show`, `--backup`, `--changes`, `--make-keymap`) wants the button tables too, which
    sit far behind them. An explicit --limit is taken at its word.
    """
    if args.limit_given:
        return args.limit
    return DETAIL_LIMIT if getattr(args, "need_detail", False) else READ_LIMIT_DEFAULT


def reading_is_enough(cached, args):
    """Is the reading this run already has still the right answer for what is being asked now?

    It used to be a question of an identical key, which meant `--info --show "UPC Box"` read the
    remote twice - the second command wants more bytes than the first, so the cache did not match,
    and the trouble was invisible. Now: same source, and enough bytes in it.
    """
    kind, path, identity, buf, detail = cached
    if kind == "file" or kind == "raw":
        return path == (getattr(args, "from_file", None) or None)
    if getattr(args, "from_file", None):
        return False                            # this command wants a file, not the remote
    if getattr(args, "no_identity", False) and identity is None:
        return True
    if getattr(args, "need_detail", False) and not detail:
        return False                            # the button tables were never asked for
    return len(buf) >= wanted_bytes(args)


def origin_line(buf):
    """Where these bytes came from, in one line, with the path if there is one.

    Printed at the end of every command because the honest answer to "what am I looking at" is
    either a file the user named or a live reading of a specific region - and because a reading
    that got 0 bytes should not be able to hide behind a line that says "from the remote".
    """
    o = SESSION.get("origin") or {}
    kind = o.get("kind", "live")
    if kind == "file":
        extra = (" - the export is the payload without the window header, so the 4 header bytes "
                 "were added to put it in the reader's coordinates (docs/15 §B)"
                 if o.get("header_added") else "")
        return (f"data source: the file {o.get('path')} - a backup saved {o.get('when', 'on unknown date')}, "
                f"{len(buf):,} bytes exported{extra}; the remote was not touched")
    if kind == "raw":
        extra = (" - the file holds the payload; the 4-byte window header was added to put it "
                 "in the reader's coordinates (docs/15 §B)" if o.get("header_added") else "")
        return (f"data source: the raw capture {o.get('path')} ({len(buf):,} bytes read from the "
                f"file{extra}); the remote was not touched")
    if kind == "memory":
        return (f"data source: the reading taken a moment ago in this same run "
                f"({len(buf):,} bytes, memory only); --refresh asks the remote again")
    bits = [f"live from the remote ({VENDOR_ID:04x}:{PRODUCT_ID:04x} at {o.get('path') or 'unknown port'})"]
    if o.get("identity_bytes"):
        bits.append(f"self-description: operation 0, {o['identity_bytes']} bytes")
    elif o.get("identity_skipped"):
        bits.append("self-description: skipped (--no-identity)")
    else:
        bits.append("self-description: the remote did not answer operation 0")
    if o.get("announced"):
        bits.append(f"data: operation 3 region {o.get('region', 0)}, {len(buf):,} of "
                    f"{o['announced']:,} bytes announced")
    else:
        bits.append(f"data: operation 3 region {o.get('region', 0)} answered nothing "
                    f"({len(buf):,} bytes)")
    return "data source: " + "; ".join(bits) + ". Kept in memory only - nothing was written to disk"


def load_or_read(args, on_identity=None):
    """Returns (exit_code, (identity_bytes, data_bytes, source_description)).

    Two things happen in two visible steps, because they take very different amounts of time: the
    self-description is one command and a quarter of a second, while the data region is a transfer
    of up to 256 KiB that the user may well want to stop. So `on_identity`, when given, is called as
    soon as the record is in hand - the program prints what it knows before it starts the long part,
    rather than going quiet for ten seconds and then dumping everything at once.

    One reading per run of the program: when you ask for two things at once (--info --show 2), the
    second one uses the data that is already in memory instead of troubling the remote again.
    Nothing is ever written to disk for this (see SESSION), and --refresh drops the reading and
    asks the remote again.
    """
    key = (getattr(args, "from_file", None), args.limit, bool(getattr(args, "need_detail", False)),
           bool(getattr(args, "no_identity", False)))
    quiet = getattr(args, "quiet", False)
    cached = SESSION["data"]
    if getattr(args, "refresh", False):
        if getattr(args, "from_file", None):
            return fail("there is nothing to refresh: --from reads a file, not the remote.",
                        "leave out --from, or leave out --refresh"), None
        cached = SESSION["data"] = None

    if cached is not None:
        identity, buf, source = cached
        state = (SESSION["origin"].get("kind"), SESSION["origin"].get("path"), identity, buf,
                 SESSION.get("detail", False))
        if reading_is_enough(state, args):
            SESSION["origin"] = dict(SESSION["origin"], kind="memory")
            if on_identity:
                on_identity(identity)
            return 0, cached

    if getattr(args, "from_file", None):
        t_file = time.monotonic()
        p = pathlib.Path(args.from_file)
        if not p.exists():
            return fail(f"no such file: {p}"), None
        raw = p.read_bytes()
        phase("read the file", time.monotonic() - t_file)
        if raw[:1] != b"{":
            # a raw capture from the professional tools: a 256 KiB window or an 8 MiB image
            if len(raw) < 4096:
                return fail(f"{p} is not a backup file created by this tool"), None
            payload = raw[:STREAM_BYTES]
            buf = reader_coords(payload)     # a backup-all region file / vendor export is the
                                             # payload without the window header (docs/15 §B)
            source = (f"raw capture {p.resolve()}"
                      + ("" if len(buf) == len(payload) else "  (payload - window header added)"))
            SESSION["origin"] = {"kind": "raw", "path": str(p.resolve()), "region": None,
                                 "header_added": len(buf) != len(payload)}
            SESSION["key"], SESSION["data"], SESSION["bytes"] = key, (None, buf, source), len(buf)
            SESSION["detail"] = len(buf) >= DETAIL_LIMIT
            if on_identity:
                on_identity(None)
            return 0, SESSION["data"]
        try:
            doc = json.loads(raw.decode("utf-8", "ignore"))
        except json.JSONDecodeError:
            return fail(f"{p} is not a backup file created by this tool"), None
        if doc.get("format") != "philips-prestigo-srt9320-backup/1":
            return fail(f"{p} has an unknown format"), None
        decoded = base64.b64decode(doc.get("export_base64") or "")
        buf = reader_coords(decoded)
        rec = doc.get("self_description_record")
        identity = bytes.fromhex(rec["raw_hex"].replace(" ", "")) if rec and rec.get("raw_hex") else None
        when = doc.get("created", "unknown date")
        source = f"backup file {p.resolve()} (saved {when})"
        SESSION["origin"] = {"kind": "file", "path": str(p.resolve()), "when": when,
                             "identity_bytes": len(identity) if identity else 0,
                             "header_added": len(buf) != len(decoded)}
        SESSION["key"], SESSION["data"], SESSION["bytes"] = key, (identity, buf, source), len(buf)
        SESSION["detail"] = len(buf) >= DETAIL_LIMIT
        if not quiet:
            say(f"  reading {p.resolve()}  ({len(buf):,} bytes exported on {when})")
        if on_identity:
            on_identity(identity)
        return 0, SESSION["data"]

    try:
        usb, _ = pyusb()
    except ImportError:
        return fail("PyUSB is not installed.", "python3 -m pip install pyusb   (then --check)"), None

    last_error = None
    for attempt in (1, 2, 3):
        t_open = time.monotonic()
        try:
            dev = open_device(wait=0 if attempt == 1 else 25)
        except LookupError as e:
            return fail(str(e), "plug in the remote, or read a file you saved earlier with --from FILE"), None
        except Exception as e:
            return fail(f"cannot open the remote: {e}", "run --check for the permission setup"), None
        phase("find the remote", time.monotonic() - t_open)

        try:
            t_check = time.monotonic()
            streaming = device_is_streaming(dev)
            phase("check for a running stream", time.monotonic() - t_check)
            if streaming:
                say("  The remote is still sending data from an earlier read - stopping that first.")
                fresh = restart_and_wait(dev)
                if not fresh:
                    return fail("the remote kept streaming and did not settle.",
                                "take its power out for 10 seconds (unplugging USB alone does not "
                                "reset it), plug it back in and try again"), None
                close_device(dev)
                dev = fresh

            sink = {"bulk": bytearray(), "int": bytearray()}
            identity = None
            if not args.no_identity:
                t_id = time.monotonic()
                identity = ask_identity(dev, sink)
                phase("ask for its own record", time.monotonic() - t_id)
            SESSION["origin"] = {"kind": "live", "path": find_device_path(), "region": REGION_WINDOW,
                                 "identity_bytes": len(identity) if identity else 0,
                                 "identity_skipped": bool(args.no_identity)}
            if on_identity:
                on_identity(identity)          # the fast part is known: show it, then start the read

            deep = getattr(args, "need_detail", False)
            explicit_limit = args.limit_given
            # No explicit --limit means "give me what is there", which for this remote is a whole
            # 262,144-byte window: four seconds at its real speed, and the only amount that never
            # leaves it mid-transfer. DETAIL_LIMIT stays as the line that decides whether the
            # button tables were reached, not as a reason to stop reading.
            read_limit = args.limit if explicit_limit else STREAM_BYTES
            hard_target = args.limit if explicit_limit else 0
            meter = None if quiet else Progress("reading its memory")
            if not quiet:
                if args.limit_given:
                    say(f"  Reading the data window: operation 3 region {REGION_WINDOW}, stopping at")
                    say(f"  your --limit of {args.limit:,} bytes. A block this program does not finish")
                    say("  leaves the remote answering commands and sending no data at all, and")
                    say("  nothing over USB mends that: its power has to come out for 10 seconds.")
                else:
                    say(f"  Reading the data window: operation 3 region {REGION_WINDOW}, all "
                        f"{WINDOW_BYTES:,} bytes of it.")
                    note("  It states its length first (262,144 bytes) and sends at about 60 kB/s, so")
                    note("  this takes four or five seconds - 90 kB/s sustained on the larger regions.")
                    note("  A moment more if the 29 one-second pauses fall in this block. Reading it")
                    note("  to the end is not fussiness: a block left half-sending stops this remote")
                    note("  sending anything at all, and no command over USB can start it again -")
                    note("  only removing its power can.")
                note("  Nothing here can damage it: every command this program sends asks for data")
                note("  and writes none. Ctrl+C stops the reading where it is.")
            buf = ints = b""
            for walk in (False, True):
                try:
                    buf, ints, took, armed = read_profile_area(
                        dev, limit=read_limit, progress=not quiet,
                        min_bytes=12288 if args.backup else 0, sink=sink,
                        deep_limit=DETAIL_LIMIT if deep else 0,
                        hard_target=hard_target, walk_first=walk, meter=meter)
                except KeyboardInterrupt:
                    CANCEL["asked"] = "Ctrl+C"
                    buf, ints = bytes(sink["bulk"]), bytes(sink["int"])
                    took, armed = 0.0, bool(buf)
                if meter:
                    meter.finish()
                if armed or walk or CANCEL["asked"]:
                    break
                # the direct request produced nothing: start from a clean remote and use the
                # long way round rather than sending lower operations after a higher one
                if not quiet:
                    say("  That produced no data, so I am clearing the pipes and asking for the")
                    say("     self-description, the version block and the window in that order.")
                fresh = restart_and_wait(dev)
                if not fresh:
                    break
                dev = fresh
                sink = {"bulk": bytearray(), "int": bytearray()}
            if CANCEL["asked"] and not quiet:
                say(f"  Stopped ({CANCEL['asked']}) after {len(sink['bulk']):,} bytes.")
            arm = SESSION["phases"].get("start the data stream", 0.0)
            phase("read the data", max(0.0, took - arm))
            SESSION["bytes"] = len(buf)
            SESSION["read_seconds"] = took
            if identity is None:
                identity = find_identity(ints)     # it may also arrive while arming
                if identity:
                    SESSION["origin"]["identity_bytes"] = len(identity)
            announced = SESSION.get("announced", 0)
            SESSION["origin"]["announced"] = announced
            if not quiet:
                rate = len(buf) / max(took, 0.001)
                say(f"  read {len(buf):,} bytes in {took:.1f} s  ({rate:,.0f} bytes/s)")
                if not buf:
                    for line in no_data_words(announced, identity):
                        say(line)
            if deep and len(buf) < DETAIL_LIMIT and not quiet and buf:
                if len(buf) / max(took, 0.001) < FAST_ENOUGH:
                    note("  (the remote was slow, so this stopped at the device records rather than")
                    note("   wait half an hour for the button tables.)")
                else:
                    note(f"  (the data stopped coming: {STOP['reason']}. The button tables sit")
                    note("   deeper, so this reading did not reach them.)")
                note("   Try again, or read once with  --limit 131072 --backup deep.bin  and then")
                note("   use  --from deep.bin --show <name>  to see everything without the remote.")
            if identity is None and not args.no_identity and not quiet:
                note("    (the remote did not answer the request for its self-description;")
                note("     running the command once more usually works)")
            t_stop = time.monotonic()
            how, dev_after = stop_leftover_stream(dev, buf)
            if how:
                phase("stop the leftover stream", time.monotonic() - t_stop)
                if not quiet:
                    say(f"  Stopped the data the remote was still sending, by {how}")
            dev = dev_after
            if announced and len(buf) - 4 < announced and not quiet and not args.limit_given:
                say("  (this reading stopped before the end of the block, which this remote does")
                say("   not forgive: the next one will come back empty until it has been reset.")
                say("   If that happens, `--info` again after a few seconds, or read the saved")
                say("   file from now on with --from FILE.)")
            source = (f"live reading from the remote ({VENDOR_ID:04x}:{PRODUCT_ID:04x} at "
                      f"{SESSION['origin'].get('path')}), operation 3 region {REGION_WINDOW}, "
                      f"{len(buf):,} of {announced or '?'} bytes")
            SESSION["key"], SESSION["data"] = key, (identity, buf, source)
            SESSION["detail"] = deep and len(buf) >= DETAIL_LIMIT
            return 0, SESSION["data"]

        except DeviceGone:
            last_error = ("the remote reset itself and disappeared from the bus",
                          "this is known behaviour of the first command after a long idle period")
            close_device(dev)
            if attempt == 3:
                break
            say(f"    the remote reset itself (normal for the first command after a long idle")
            say(f"    period); waking it up, attempt {attempt + 1} of 3 ...")
            if not wait_for_return() or not wait_for_quiet(5 + 5 * attempt):
                return fail("the remote did not come back on USB.",
                            "take its power out for 10 seconds, plug it back in and run this again"), None
            continue
        finally:
            close_device(dev)

    return fail("could not read the remote after 3 attempts.", last_error[0] if last_error else ""), None


def no_data_words(announced, identity):
    """What to say when the remote answered the size and then sent none of it.

    The old text ("the remote is slow when it has been read often today") was written when the
    slowness was ours - the reader waiting a second between packets - and it has since become the
    wrong reassurance: a remote that announces 262,144 bytes and sends zero of them is not being
    slow, it is refusing. The report still arriving proves the link, the cable and the command are
    all fine, which is what makes the remaining candidates short and worth naming - and the first
    of them is a transfer that was never finished, which this program used to do to itself.
    """
    out = [""]
    if announced:
        out.append(f"  !! the remote stated it has {announced:,} bytes to send and sent none of them.")
        out.append("     It answers commands on the report channel, so the cable, the port and the")
        out.append("     command itself are fine - it is the data transfer it will not do.")
    else:
        out.append("  !! the remote answered nothing at all to the request for its data.")
    out.append("     What causes this, in the order it has actually been seen here:")
    out.append("       - a data block that was started and never finished. The reader did this to")
    out.append("         itself until 2026-12-11, when it stopped a reading as soon as it had the")
    out.append("         records it wanted; any interrupted read (Ctrl+C, a crash, the Philips")
    out.append("         software closing mid-transfer) does the same. Nothing over USB mends it:")
    out.append("         CLEAR_FEATURE on the pipe and a device reset were both tried here and the")
    out.append("         next read still returned nothing.")
    out.append("       - so: " + POWER_CYCLE + ". Take the battery out (or its 5 V supply off) for")
    out.append("         10 seconds, put it back, wait for the screen, and run this again. That is")
    out.append("         the one move that has fixed it every time, including after a reset that")
    out.append("         looked perfect.")
    out.append("       - the battery: a flat or worn cell browns out the moment the data pipe")
    out.append("         starts, which looks exactly like this. `battery` above is what it reported.")
    out.append("     In the meantime the remote is not lost: it answers its self-description, and a")
    out.append("     reading you saved earlier still works with --from FILE.")
    out.append("     To see the raw answers instead: --report, and --regions for the sizes.")
    return out

# --------------------------------------------------------------- the raw questions
# Everything this list sends is a question. Operation 2 - the one that lets an image into the
# remote's flash - is not in it, and no option in this program adds it: the protection rule of
# docs/01-protocol.md §6 is that the program never writes, and --report keeps that rule.
REPORT_COMMANDS = (
    (OP_STATUS, 0, "the self-description: model, versions, battery, storage counters"),
    (OP_INFO, 0, "the short status answer"),
)


def open_or_fail():
    """The remote, or a finished error message and a non-zero exit code."""
    try:
        dev = open_device()
    except LookupError as e:
        return None, fail(str(e), "Connect the remote over USB and run this again.")
    except Exception as e:
        return None, fail(f"the remote could not be opened: {e}",
                          "On Linux this is usually permissions: see tools/grant-usb-access.sh")
    return dev, 0


def answer_shape(body):
    """What a report says about itself: opcode, status and the length it announces."""
    if not body:
        return "no answer"
    opcode = body[0]
    status = body[1] if len(body) > 1 else None
    known = {OP_STATUS: "status", OP_INFO: "info", OP_PREPARE: "prepare",
             OP_READ: "read"}.get(opcode)
    out = f"opcode {opcode:#04x}" + (f" ({known})" if known else "")
    if status is not None:
        out += f", status {status:#04x}"
    length = struct.unpack_from("<I", body, 2)[0] if len(body) >= 6 else 0
    if length:
        out += f", announces {length:,} bytes"
    out += f"; {len(body)} bytes of report"
    return out


def cmd_report(args):
    """Send every question this program knows and show the raw answer to each."""
    dev, code = open_or_fail()
    if code:
        return code
    dev = settle(dev, quiet=args.quiet)
    if dev is False:
        return fail("the remote kept streaming and did not settle.",
                    "take its power out for 10 seconds and plug it back in")
    sink = {"bulk": bytearray(), "int": bytearray()}
    try:
        title("The raw answer to every command")
        note("  A frame is 64 bytes with the operation in the first byte and its argument in the")
        note("  second; one zero byte then executes it, and the answer is a report whose first four")
        note("  bytes are the opcode, a status byte and a 32-bit length. This command never writes:")
        note("  operation 0x02, the download, is not one of the questions asked here.")
        for opcode, argument, what in REPORT_COMMANDS:
            say()
            say(f"  {frame(opcode, argument)[:8].hex(' '):<24}  {what}")
            body = report(dev, sink, opcode, argument)
            for line in [f"      {answer_shape(body)}"] + hex_dump(bytes(body or b"")):
                say(line)
        say()
        say(f"  {'03 rr':<22}  read a region; the length it announces is the whole region")
        note("  Each region is asked and then read to its announced end, because a block left")
        note("  half-sending stops the remote sending anything until it is reset. --announce-only")
        note("  takes the announcement alone: faster, and it costs the next read.")
        for region in sorted(set(VENDOR_REGIONS) | {3}):
            meter = None if (args.quiet or args.announce_only) else Progress(f"region {region}")
            announced, body, _bytes, dev = region_header(dev, sink, region,
                                                         drain=not args.announce_only, meter=meter)
            if meter:
                meter.finish()
            head = f"      {answer_shape(body)}"
            if announced and body and len(body) >= 6:
                first = bytes(body[6:22])
                head += f"  starts {first.hex(' ')}" if first else ""
            say(f"      region {region}: " + head[6:])
        say()
        note("  That is every question this command asks, and nothing on this screen wrote to the")
        note("  remote. The program's one writer is --upload-user-data - a different command, with")
        note("  its own gates (docs/15-write-path-captured-2026-12-13.md).")
        return 0
    finally:
        close_device(dev)


def cmd_regions(args):
    """Which data regions the remote has, how big they are, and what is in them."""
    dev, code = open_or_fail()
    if code:
        return code
    dev = settle(dev, quiet=args.quiet)
    if dev is False:
        return fail("the remote kept streaming and did not settle.",
                    "take its power out for 10 seconds and plug it back in")
    sink = {"bulk": bytearray(), "int": bytearray()}
    try:
        title("Data regions")
        note("  One region at a time (operation 3, the region number in the second byte of the")
        note("  frame): the remote answers with a report naming the length it is about to send,")
        note("  and then sends exactly that many bytes.")
        if args.announce_only:
            say("  --announce-only: taking the announcement and not the block. It leaves every")
            say("     one of these transfers half-finished, so the next read of anything comes")
            say("     back empty until the remote has had its power out for 10 seconds.")
        say()
        say("   region   announced   answer   what it holds")
        found, arrived = [], 0
        for region in sorted(set(VENDOR_REGIONS) | {3}):
            meter = None if (args.quiet or args.announce_only) else Progress(f"region {region}")
            announced, body, got, dev = region_header(dev, sink, region,
                                                      drain=not args.announce_only, meter=meter)
            if meter:
                meter.finish()
            arrived += got
            if body is None:
                say(f"      {region:<4}      -           -        the remote does not answer this one")
                continue
            status = body[1] if len(body) > 1 else 0
            found.append(region)
            known = REGION_MEANING.get(region, "not named by the vendor software")
            mark = f"{got:,} B" if not status else f"{status:#04x}"
            lines = textwrap.wrap(known, 52) or ["-"]
            say(f"      {region:<4}  {announced:>9,}   {mark:>9}   {lines[0]}")
            for cont in lines[1:]:
                say(f"       {'':<10}   {' ' * 9}   {cont}")
            if got and announced and got != announced:
                say(f"       {'':<10}   (only {got:,} of the {announced:,} arrived)")
            if not status and announced and got and region in REGION_SIZES \
                    and announced != REGION_SIZES[region]:
                say(f"       {'':<10} (measured here on 2026-12-11: {REGION_SIZES[region]:,} bytes)")
            if region in REGION_CAPTURED and announced != REGION_CAPTURED[region]:
                say(f"       {'':<10} (the vendor capture of 2026-12-10: "
                    f"{REGION_CAPTURED[region]:,} bytes)")
            if status:
                say(f"       {'':<10} (the two-byte command is not enough for this region:")
                say(f"       {'':<10}  Philips' own builder sends six bytes for it)")
                if region == 4:
                    say(f"       {'':<10}  try it:  --region 4 --region-arg 0,0,1")
        say()
        say(f"  {len(found)} of the seven answered"
            + (f"; {arrived:,} bytes of them arrived." if arrived else
               ", none sent any bytes."))
        if not arrived:
            say("     The sizes above are what the remote states it has; it is refusing to send")
            say("     them, which is the state docs/01-protocol.md §6 rule 8 describes. Its power")
            say("     out for 10 seconds and this command again.")
        note("  To take one of them apart:  --region 6 --out icons.bin   then look at the file.")
        note("  Region 0 is the one --info and --backup read; it holds the device pages, the")
        note("  activities and the IR codes. Region 3 is the data set Philips' own software writes")
        note("  down - read back in 2026-12-11 byte for byte identical to the captured download -")
        note("  and it is the number the remote quotes at byte 0x2A of its self-description.")
        note("  Regions 1 and 5 (2.19 and 3 MiB) have been read and are not named anywhere in the")
        note("  vendor's code; region 4 refuses even the six-byte command form its builder makes.")
        if not args.announce_only:
            note("  Every block above was read to its announced end on purpose: a read stopped")
            note("  half way leaves this remote answering commands and sending no data at all, and")
            note("  nothing over USB mends that - not CLEAR_FEATURE on the pipe, not a device reset.")
            note("  Only taking its power out for 10 seconds does (docs/01-protocol.md §6 rule 8).")
        return 0
    finally:
        close_device(dev)


def region_command(text):
    """`--region-arg A,B,VALUE` -> the four bytes that follow `03 04` in a read command.

    Read out of the vendor's own builder for region 4, at `0x10009a50` in
    `PSDeviceController.dll` (vtable slot +0x80):

        03 04 <A> <B> <V_hi> <V_lo>       two byte arguments and a 16-bit value, big-endian

    which it hands to `UploadFile` exactly like every other region read. What A, B and V mean is
    not known: the function has no trace string, nothing in the shipped logic calls the slot, and
    the reference capture never sends it. The frame layout is the vendor's; the numbers to put in
    it are ours to try. The plain reading of V as "icon number" is suggested by the data set the
    sync downloads - 772 variable-length icon blocks where region 4's contents would be - and
    nothing more (docs/08 §5, docs/09 §4).
    """
    parts = [p.strip() for p in (text or "").split(",")]
    if len(parts) != 3:
        raise ValueError('write it as three numbers: --region-arg 0,0,1')
    a, b = (int(x, 0) for x in parts[:2])
    value = int(parts[2], 0)
    if not 0 <= a <= 255 or not 0 <= b <= 255:
        raise ValueError("the two arguments are bytes, 0 to 255")
    if not 0 <= value <= 0xFFFF:
        raise ValueError("the value is 16 bits, 0 to 65535")
    return bytes([a, b, value >> 8, value & 0xFF])


def cmd_region(args):
    """Read a single region in full and write exactly those bytes to a file."""
    dev, code = open_or_fail()
    if code:
        return code
    dev = settle(dev, quiet=args.quiet)
    if dev is False:
        return fail("the remote kept streaming and did not settle.",
                    "take its power out for 10 seconds (unplugging USB alone does not reset it), "
                    "plug it back in and try again")
    sink = {"bulk": bytearray(), "int": bytearray()}
    SESSION["trailing"] = 0
    out = pathlib.Path(args.out or f"region-{args.region}.bin")
    try:
        extra = getattr(args, "region_args", b"") or b""
        title(f"Region {args.region}")
        say(f"  Asking the remote for region {args.region} and reading it to the end.")
        if extra:
            say(f"  Frame: {frame(OP_READ, args.region, extra)[:8].hex(' ')} …")
            note(f"  (operation 3, region {args.region}, then the arguments you gave)")
        # --limit only shortens this on purpose: a region read is meant to be complete, the remote
        # states its length up front, and an unfinished block is the one thing this remote does not
        # tolerate (stop_stream()). 60 kB/s means even the 3 MiB region is a minute, not an hour.
        meter = None if args.quiet else Progress(f"region {args.region}")
        try:
            got = read_region(dev, sink, args.region, limit=args.limit, meter=meter,
                              cap_at_limit=args.limit_given, args=extra)
        except KeyboardInterrupt:
            CANCEL["asked"] = "Ctrl+C"
            got = None
        finally:
            if meter:
                meter.finish()
        if got is None:
            if CANCEL["asked"]:
                say(f"  Stopped ({CANCEL['asked']}) after {len(sink['bulk']):,} bytes; nothing was"
                    " written, and the block it was sending is left half-finished.")
                how, dev = stop_stream(dev, SESSION.get("announced", 0), len(sink["bulk"]),
                                       leave_it=True)
                if how:
                    say(f"  Cleaning that up: {how}.")
                return 130
            said = region_sizes(SESSION.get("last_report") or b"")
            if said:
                return fail(f"it announced {said:,} bytes and sent none of them",
                            f"it was given {COMMITTED_START:.0f} s for the first byte to arrive. "
                            "This is the state where the remote answers every command and refuses "
                            "to start a transfer: its power out for 10 seconds and try again "
                            "(docs/01-protocol.md §6 rule 8)")
            return fail("the remote did not answer that request with data",
                        "Run --regions to see what it does answer, and --report for the raw answers.")
        announced, payload, done = got
        status = SESSION.get("last_status", 0)
        if not announced:
            say("  The remote announced 0 bytes"
                + (f" and answered status {status:#04x}: it refuses this command form" if status
                   else ": the region exists and holds nothing"))
            if status == 0x63 and not extra:
                say("  Region 4 wants arguments. The vendor's builder sends `03 04 A B Vh Vl`")
                say("  (two byte arguments and a 16-bit value, big-endian), so try for instance")
                say("     --region 4 --region-arg 0,0,1   --region 4 --region-arg 0,0,2")
                say("  and read whatever it announces to its end.")
        say(f"  announced {announced:,} bytes, read {len(payload):,}"
            + ("" if done else f"  (stopped early: {STOP['reason']})"))
        if not payload:
            return 1 if status else 0
        out.write_bytes(bytes(payload))
        say(f"  wrote {out.resolve()}  sha256 {hashlib.sha256(bytes(payload)).hexdigest()[:16]}")
        if SESSION.get("trailing"):
            say(f"  note: {SESSION['trailing']:,} byte(s) arrived after the announced total; they "
                f"are kept out of the file, and the pipe is clean for the next read")
        if not done:
            how, dev = stop_stream(dev, announced, len(payload))
            if how:
                say(f"  Ended the part that was still on its way by {how}.")
            if len(payload) < announced:
                note("  Read it again with a larger --limit for the rest of the region.")
        return 0
    finally:
        if dev:
            close_device(dev)


# ---------------------------------------------------------------------- the one writer
# Everything above reads. This block is the program's single exception, and it exists because
# the frame is no longer a hypothesis: on 2026-12-13 the vendor software's own "Restore user
# settings" was captured on the wire (docs/15-write-path-captured-2026-12-13.md), and it sends
#
#     02 <length LE u32> <type LE u32>    type 2 = user data; the image is the region-0 file
#                                         itself on EP2 OUT, 64 bytes at a time at the vendor's
#                                         own ~2.07 ms spacing, after a `02 00` acknowledgement
#
# No header, no trailer, no checksum in the frame: the image is the file, byte for byte. The
# gates around it are the point of this block - see cmd_upload_user_data.
#
# And the frame alone was never the whole story: on 2026-12-13 the first live write of this tool
# used exactly this frame and was applied only partially by the remote, while the vendor software's
# own restores of the same shape - captured three times that evening (docs/17) - landed byte for
# byte. What the vendor's flow has that the first attempt did not: the connect reads that precede
# the write frame (status, region 6, info, region 2, status), the ~0.5-1.0 s pause every 64 KiB of
# image, and the zero-length packet that ends the stream. All three are below now.


def _arm_for_write(dev, sink):
    """The vendor software's connect routine, captured ahead of every restore that landed.

    Captures 3-5 of 2026-12-13 (docs/17 §D) all show the same five commands before the write
    frame - status, region 6 read to the end, info, region 2 read to the end, status - and the
    two restores that followed it landed byte for byte, where this tool's first live write (no
    arming reads, no terminating ZLP) was applied only partially (docs/17 §B). The reads are also
    how the mode byte is checked: byte 0x0C of the self-description read 0x02 while the remote sat
    in recovery mode and 0x00 in every normal reading of 2026-12-13, and a write sent in that
    state was ignored outright (22:24, docs/17 §C).

    Returns (identity, None) when the remote is armed and idle, or (identity_or_None, reason)
    when the write must not go on. Nothing here writes: every step is a read.
    """
    if not FRAMED:
        return None, ("PRESTIGO_FRAMED=0 is set: the framed exchange is off, and the write path "
                      "is built on it - unset the variable to run --upload-user-data")
    body = report(dev, sink, OP_STATUS)
    identity = parse_identity(bytes(body)) if body and len(body) >= 0x0D else None
    mode = identity.get("device_mode") if identity else None
    if identity is None:
        return None, ("the remote did not answer the status command that opens the vendor's "
                      "connect routine; nothing was written")
    if mode != 0:
        return identity, (f"the remote reports device mode {mode:#04x} in its self-description - "
                          "it is not in its normal state (byte 0x0C read 0x02 while it sat in "
                          "recovery mode, docs/17 §C) and may ignore the write entirely")
    for step in (("region 6", 6), ("region 2", 2)):
        label, region = step
        if region == 2:
            report(dev, sink, OP_INFO)          # the vendor's order: status, 6, info, 2, status
        announced, _rep, taken, dev = region_header(dev, sink, region)
        if not announced or taken != announced:
            return identity, (f"the arming read of {label} did not complete ({taken:,} of "
                              f"{announced:,} bytes); nothing was written - a half-read block "
                              "strands this remote until its power is cycled (docs/01 §6 rule 8)")
    report(dev, sink, OP_STATUS)
    return identity, None


def _download_frame(dev, sink, length, dtype):
    """Send the write frame and wait for the `02 00` acknowledgement; True when it came.

    The sequence is report()'s, with the ban lifted for this one caller: hold back until the
    remote is quiet, clear the pipes, write the 64-byte frame, wait the vendor's own spacing,
    trigger, read the answer. Nothing of the image has been sent at this point - an unacknowledged
    write frame is a dead end we can still walk back from, which is why the acknowledgement
    gates the stream.
    """
    # The captured shape (docs/15): operation, length LE, type LE, zeros. frame()'s region byte
    # is not part of this operation's layout, so the frame is built here and nowhere else.
    body = (bytes([OP_PREPARE]) + struct.pack("<I", length) + struct.pack("<I", dtype)
            + b"\x00" * (FRAME_BYTES - 9))
    verb(f"  frame: {body[:10].hex(' ')}")
    wait_before_write(dev, sink)
    clear_pipes(dev)
    send(dev, body)
    time.sleep(TRIGGER_DELAY)
    GATE["outstanding"] = True
    for trigger in (TRIGGER, TRIGGER_ALT):
        _length, ack, done = _trigger_and_read(dev, sink, trigger, OP_PREPARE, REPLY_WAIT)
        if ack and done:
            GATE["outstanding"] = False
            if len(ack) > 1 and ack[0] == OP_PREPARE and ack[1] == 0:
                return True
            debug(f"the write was acknowledged with {bytes(ack[:4]).hex(' ')} instead of `02 00`")
            return False
    debug("the write frame got no acknowledgement")
    return False


def _stream_image(dev, blob, meter=None, state=None):
    """Send the image on EP2 OUT, 64 bytes at a time, at the vendor's own pace.

    Deliberately uninterruptible in the ordinary sense: the first Ctrl+C is answered with a
    warning and ignored, because an image that is half in is the one state this program cannot
    undo on its own. A second Ctrl+C aborts anyway and raises, and the caller says what to do
    about that. A `q` at the progress line is not an offer this command accepts either. `state`
    tracks how far the image got, so an abort can say so exactly.
    """
    state = state if state is not None else {}
    held = {"n": 0}

    def _hold(_signum, _frame):
        held["n"] += 1
        if held["n"] == 1:
            say()
            say("  the image is still going in - stopping a write half way is the one thing this")
            say("  remote cannot undo by itself. It will finish in a few seconds; pressing")
            say("  Ctrl+C again aborts anyway, and then expect a power cycle afterwards.")
        else:
            raise KeyboardInterrupt

    old = signal.signal(signal.SIGINT, _hold)
    sent = 0
    chunk_pause = CHUNK_PAUSE_AFTER   # the vendor's own rhythm (docs/17 §D): a pause after
    try:                              # packet 33 and every 1,023 packets after that, while the
        for i in range(0, len(blob), WRITE_PACKET):
            chunk = blob[i:i + WRITE_PACKET]
            for attempt in range(WRITE_ATTEMPTS):
                try:
                    dev.write(EP_BULK_OUT, chunk, 2000)
                    break
                except DeviceGone:
                    raise
                except Exception as e:
                    if attempt + 1 >= WRITE_ATTEMPTS:
                        raise
                    debug(f"image packet {i // WRITE_PACKET + 1} was refused ({e}); retrying")
                    time.sleep(0.05)
            sent += len(chunk)
            state["sent"] = sent
            if meter:
                meter.update(sent)
            time.sleep(UPLOAD_SPACING)
            if i // WRITE_PACKET + 1 == chunk_pause:
                time.sleep(CHUNK_PAUSE_SECONDS)
                chunk_pause += CHUNK_PAUSE_EVERY
        # The captures end the stream with a zero-length packet: the image's length is a multiple
        # of the 64-byte packet size, so without it the remote is left guessing whether the
        # transfer is over (docs/17: all three vendor captures send it; the first live write of
        # this tool did not and was applied only partially). A refusal here is not fatal - the
        # verification below reads the image back and says what the remote actually holds.
        try:
            dev.write(EP_BULK_OUT, b"", 2000)
        except DeviceGone:
            raise
        except Exception as e:
            debug(f"the terminating zero-length packet was refused ({e}); the verification "
                  "below will say whether the remote committed the image")
    finally:
        signal.signal(signal.SIGINT, old)
    return sent


def cmd_upload_user_data(args):
    """Write a region-0 file to the remote - the one command that writes.

    Everything about the frame is captured, not guessed (docs/15-write-path-captured-2026-12-13.md):
    operation 0x02, the length as a little-endian dword in bytes 1-4, data-set type 2 in bytes 5-8,
    the `02 00` acknowledgement, then the image on EP2 OUT as 64-byte packets at the vendor's own
    spacing, ending with a zero-length packet. The image is the file itself - on 2026-12-13 the
    vendor's own restore wrote a region-0 file back byte for byte, no header, no trailer.

    The frame alone is not enough, though: the first live write of this tool (2026-12-13 20:55)
    used exactly this frame and the remote applied the image only partially - it zeroed the device
    count, erased IR bank copy 1 and kept parts of its own state (docs/17 §B). The three vendor
    captures of that evening (docs/17 §D) show what the vendor's flow has that the first attempt
    did not, and this command now has all of it: the connect reads that arm the remote (status,
    region 6, info, region 2, status), the mode gate (device mode 0x00 or no write), the ~0.7 s
    pause every 64 KiB of image, and the terminating zero-length packet.

    The gates, in order: the file must be exactly region 0's size (the only length ever seen on
    the wire); the arming reads must complete and the remote must report device mode 0x00; a
    fresh complete read of the remote's own region 0 must succeed and be saved (the rollback
    point); and the word UPLOAD must be typed. After the first image byte leaves, the write
    cannot be stopped: a half-written image is the one state this program cannot recover from on
    its own. The verification reads region 0 back and, when it differs, says exactly where.
    """
    src = pathlib.Path(args.upload_user_data)
    try:
        blob = src.read_bytes()
    except OSError as e:
        return fail(f"cannot read {src}: {e}")
    if len(blob) != REGION_SIZES[REGION_WINDOW]:
        return fail(f"{src.name} is {len(blob):,} bytes; a user-data image is exactly "
                    f"{REGION_SIZES[REGION_WINDOW]:,} bytes - all of region 0",
                    "the only length the vendor's write has ever been seen with (docs/15); a "
                    "different size is untested behaviour and this program refuses it")
    sha = hashlib.sha256(blob).hexdigest()
    title("Writing user data to the remote")
    say(f"  source    {src.resolve()}")
    say(f"  size      {len(blob):,} bytes   sha256 {sha[:16]}...")
    note(f"  image     the file itself, data-set type {TYPE_USER_DATA} - the shape captured from")
    note("            the vendor's own restore on 2026-12-13 (docs/15)")

    dev, code = open_or_fail()
    if code:
        return code
    try:
        return _upload_flow(args, dev, blob)
    except DeviceGone as e:
        return fail(f"the remote left the bus: {e}",
                    "run --device to see if it came back; if it did not, take its power out for "
                    "10 seconds (docs/01-protocol.md §6.3). If this happened after the image was "
                    "sent, verify region 0 (--region 0 --out check.bin) once it is back")
    finally:
        close_device(dev)


def _upload_flow(args, dev, blob):
    """The part that needs the device: rollback read, confirmation, frame, image, verification.

    Returns the exit code. `blob` is the exact image to send - already size-checked by the caller.
    """
    dev = settle(dev, quiet=args.quiet)
    if dev is False:
        return fail("the remote kept streaming and did not settle.",
                    "take its power out for 10 seconds (unplugging USB alone does not reset it), "
                    "plug it back in and try again")
    sink = {"bulk": bytearray(), "int": bytearray()}
    SESSION["trailing"] = 0

    # 0. the arming: the vendor software's connect routine (status, region 6, info, region 2,
    #    status) and the mode gate. Captures 3-5 of 2026-12-13 (docs/17 §D): every restore that
    #    landed byte for byte was preceded by it; this tool's first write skipped it and the
    #    remote applied the image only partially (docs/17 §B). Read-only - safe to refuse on.
    say("  arming the remote the way the vendor software does: status, icon index, info,")
    say("  favourites, status - and checking its mode byte first (docs/17)")
    identity, why = _arm_for_write(dev, sink)
    if why:
        return fail(why, "nothing has been written - the remote must answer the arming reads "
                         "and report device mode 0x00 before this program will write")

    # 1. the rollback point: a fresh, complete read of the remote's own region 0
    say("  reading the remote's region 0 back first - that read is the rollback point")
    got = read_region(dev, sink, REGION_WINDOW, progress=not args.quiet)
    if got is None:
        return fail("the remote did not answer the first read; nothing was written")
    announced, before, done = got
    sink["bulk"].clear()
    if not done or len(before) != REGION_SIZES[REGION_WINDOW]:
        return fail(f"the first read did not complete ({len(before):,} of {announced:,} bytes); "
                    "nothing was written",
                    "a remote that cannot read cannot be trusted with a write: power-cycle it "
                    "(battery out 10 s) and try again")
    rb = pathlib.Path(dt.datetime.now().strftime("user_data_0_pre_upload_%Y%m%d-%H%M%S.bin"))
    n = 2
    while rb.exists():
        rb = pathlib.Path(dt.datetime.now().strftime(f"user_data_0_pre_upload_%Y%m%d-%H%M%S-{n}.bin"))
        n += 1
    rb.write_bytes(before)
    say(f"  rollback  {rb.resolve()}")
    say(f"            {len(before):,} bytes   sha256 {hashlib.sha256(before).hexdigest()[:16]}...")

    # 2. the confirmation: the word, typed, or nothing happens
    say()
    secs = len(blob) // WRITE_PACKET * UPLOAD_SPACING
    say(f"  the write replaces region 0 completely: {len(blob):,} bytes, type {TYPE_USER_DATA},")
    say(f"  about {secs:.0f} s at the vendor's pace. Do not unplug the remote during it - once")
    say("  the first image byte leaves, the write cannot be stopped.")
    note("  frame:  02 <length LE> <type LE>, then `02 00`, then the file on EP2, 64 B per packet")
    try:
        answer = input(f"  Type {UPLOAD_CONFIRM} to proceed: ")
    except EOFError:
        answer = ""
    if answer.strip() != UPLOAD_CONFIRM:
        say("  not confirmed - nothing was written.")
        return 1

    # 3. the frame, and the acknowledgement that gates a single image byte
    try:
        acked = _download_frame(dev, sink, len(blob), TYPE_USER_DATA)
    except DeviceGone as e:
        return fail(f"the remote left the bus during the write frame: {e}",
                    "no part of the image has been sent; plug it back in and start again")
    if not acked:
        return fail("the remote did not acknowledge the write; nothing was written",
                    "it was given the write frame and no `02 00` came back. If it now ignores "
                    "commands, its power out for 10 seconds (docs/01-protocol.md §6 rule 8)")
    say("  acknowledged (02 00) - sending the image")

    # 4. the image itself: paced like the vendor's, and uninterruptible once started
    meter = None if args.quiet else Progress("uploading", total=len(blob))
    state = {}
    t0 = time.monotonic()
    try:
        sent = _stream_image(dev, blob, meter, state)
    except KeyboardInterrupt:
        say()
        say(f"  !! aborted after {state.get('sent', 0):,} of {len(blob):,} bytes - the image is")
        say("     half in. Take the remote's power out for 10 seconds, plug it back in, and read")
        say("     region 0 back (--region 0 --out check.bin). If it differs from what the remote")
        say(f"     should hold, put the rollback back with:  --upload-user-data {rb.resolve()}")
        return 130
    except DeviceGone as e:
        say()
        say(f"  !! the remote left the bus mid-image: {e}")
        say("     wait a moment and run --device; if it is unresponsive, take its power out for")
        say("     10 seconds, then verify and, if needed, restore the rollback file:")
        say(f"         --upload-user-data {rb.resolve()}")
        return 1
    finally:
        if meter:
            meter.finish()
    CANCEL["asked"] = ""          # a `q` during the stream was not an offer this command accepts
    say(f"  sent {sent:,} bytes in {time.monotonic() - t0:.1f} s")

    # 5. verify: read it back and compare. The vendor does not do this; we must, because we are
    #    the ones who decided the frame is safe enough to send.
    say("  verifying: reading region 0 back and comparing")
    time.sleep(QUIET_AFTER_DOWNLOAD)      # it may be busy committing the image to flash
    sink["bulk"].clear()
    got2 = read_region(dev, sink, REGION_WINDOW, progress=not args.quiet)
    sink["bulk"].clear()
    if got2 is None:
        say("  !! the verification read did not answer - the image is in, but this program")
        say("     could not confirm it. Check with:  --region 0 --out check.bin")
        return 1
    announced2, after, done2 = got2
    if not done2 or len(after) != REGION_SIZES[REGION_WINDOW]:
        say(f"  !! the verification read stopped early ({len(after):,} of {announced2:,} bytes);")
        say("     the image is in but could not be confirmed. Check with:")
        say("         --region 0 --out check.bin")
        return 1
    if after == blob:
        say("  verified: the remote holds exactly the file you sent")
        say(f"            sha256 {hashlib.sha256(after).hexdigest()[:16]}...")
        note(f"  the rollback, if you ever want it:  {rb.resolve()}")
        return 0
    say("  !! the read-back does NOT match the file that was sent")
    for line in _diff_lines(blob, after):
        say(line)
    say("     the remote holds something else in region 0 now. Re-check with:")
    say("         --region 0 --out check.bin")
    say("     and, if that confirms it, put the rollback back with:")
    say(f"         --upload-user-data {rb.resolve()}")
    return 1


def _diff_lines(sent, got, max_zones=8):
    """Where two region-0 images differ, in the terms that matter: the zones, their sizes, bytes.

    A mismatch is only actionable when it says what moved - the whole analysis of the degraded
    write of 2026-12-13 started from exactly this list (docs/17 §B), and the reader should be
    able to hand it to the user instead. Offsets are file offsets (payload coordinates), the
    way docs/16 counts them.
    """
    n = min(len(sent), len(got))
    diffs = [i for i in range(n) if sent[i] != got[i]]
    if len(sent) != len(got):
        diffs.append(-1)                       # one of them is not 262,144 - say so once
    if not diffs:
        return []
    if diffs[-1] == -1:
        return [f"     the two images are not the same length ({len(sent):,} vs {len(got):,})"]
    zones, start, prev = [], diffs[0], diffs[0]
    for i in diffs[1:]:
        if i - prev > 64:
            zones.append((start, prev))
            start = i
        prev = i
    zones.append((start, prev))
    out = [f"     {len(diffs):,} bytes differ, in {len(zones)} zone(s) (file offsets):"]
    for lo, hi in sorted(zones, key=lambda z: z[1] - z[0], reverse=True)[:max_zones]:
        out.append(f"       {lo:>7,}-{hi:<7,}  {hi - lo + 1:>7,} B   sent {sent[lo:hi + 1][:10].hex(' ')}")
        out.append(f"       {'':>21}        here {got[lo:hi + 1][:10].hex(' ')}")
    if len(zones) > max_zones:
        out.append(f"       ... and {len(zones) - max_zones} smaller zone(s)")
    return out


# ---------------------------------------------------------------------- parsing
def build_parser():
    p = argparse.ArgumentParser(
        prog="philips_prestigo_srt9320.py",
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Start with --check, then --info. Nothing is ever written to the remote.")
    p.add_argument("--version", action="version", version=f"%(prog)s {TOOL_VERSION}")
    p.add_argument("--check", action="store_true", help="show whether everything needed is installed")
    p.add_argument("--device", action="store_true", help="show whether the supported remote is connected")
    p.add_argument("--info", action="store_true", help="read model, versions, battery and the profile list")
    p.add_argument("--show", nargs="?", const="all", metavar="PROFILE",
                   help="print one profile (name or number) or all of them, interpreted")
    p.add_argument("--backup", metavar="FILE", help="write all profile data to FILE for a later restore")
    p.add_argument("--backup-all", nargs="?", const=True, default=False, metavar="DIR",
                   help="read every region the remote has and write each to its own file in DIR "
                        "(default: a new directory named for this run), with a manifest.json of "
                        "sizes, checksums and the self-description")
    p.add_argument("--from", dest="from_file", metavar="FILE",
                   help="use a backup file instead of the remote")
    p.add_argument("--limit", type=int, default=None, metavar="BYTES",
                   help=f"stop the reading at BYTES instead of taking the whole block "
                        f"(max {READ_LIMIT_MAX:,}); without it the whole 262,144-byte window is "
                        f"read, which is faster than the recovery a half-read transfer needs")
    p.add_argument("--button-map", metavar="FILE", help="use your own key number -> button name file")
    p.add_argument("--make-keymap", metavar="FILE",
                   help="write a template for that file, listing the key numbers found")
    p.add_argument("--changes", metavar="FILE",
                   help="compare the remote with an older backup and say what changed on it")
    p.add_argument("--report", action="store_true",
                   help="show the raw answer to every question this program can ask")
    p.add_argument("--regions", action="store_true",
                   help="show which data regions the remote has and how big each one is "
                        "(it reads each one in full: a read left half-finished stops the remote "
                        "sending anything at all, and only a power cycle mends that)")
    p.add_argument("--region", type=int, metavar="N",
                   help="read region N in full (see --regions for the numbers)")
    p.add_argument("--out", metavar="FILE",
                   help="where --region writes the bytes it read (default region-N.bin)")
    p.add_argument("--region-arg", metavar="A,B,VALUE",
                   help="extra command bytes for --region: the two byte arguments and the 16-bit "
                        "value that the vendor's builder for region 4 puts behind `03 04`, e.g. "
                        "`--region 4 --region-arg 0,0,1` for `03 04 00 00 00 01`")
    p.add_argument("--upload-user-data", metavar="FILE",
                   help="write a region-0 file to the remote - the one command that writes "
                        "(operation 2, data-set type 2, the shape captured from the vendor "
                        "software on 2026-12-13). Gated: the file must be exactly 262,144 bytes, "
                        "a fresh rollback read of the remote's own region 0 must succeed first, "
                        "and the word UPLOAD must be typed")
    p.add_argument("--refresh", action="store_true",
                   help="throw away the reading this run already took and ask the remote again "
                        "(readings live in memory only - nothing is cached on disk)")
    p.add_argument("--timing", action="store_true",
                   help="at the end, show how long each step took")
    p.add_argument("--announce-only", action="store_true",
                   help="with --regions/--report: take only each region's announcement and not the "
                        "block itself. A tenth of a second per region instead of up to a minute, "
                        "at the cost of the next read: an unfinished block stops the remote "
                        "sending anything, and only removing its power starts it again")
    p.add_argument("--no-identity", action="store_true", help="skip the self-description record")
    p.add_argument("--quiet", action="store_true", help="no progress output")
    p.add_argument("--comment", action="store_true",
                   help="show the explanatory comments that go with the data (the default output "
                        "is the data and the errors only)")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="verbose: --show lists every key of a device with its stored code "
                        "(the default lists only the re-recorded keys, with their codes)")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    SHOW["comment"] = bool(args.comment)
    SHOW["verbose"] = bool(args.verbose)
    # "was --limit named?" is asked of the parser's own default (None), not of the number:
    # `--limit 24576` written out by hand is a name, and only the name makes a reading an
    # explicit, possibly incomplete, one.
    args.limit_given = args.limit is not None
    args.limit = max(2048, min(args.limit if args.limit_given else READ_LIMIT_DEFAULT,
                               READ_LIMIT_MAX))
    args.need_detail = (args.show is not None or bool(args.backup) or bool(args.changes)
                        or bool(args.make_keymap))
    if args.region is not None and not (0 <= args.region <= 255):
        say("  --region takes a region number between 0 and 255; --regions lists the ones that exist")
        return 2
    if getattr(args, "region_arg", None):
        try:
            args.region_args = region_command(args.region_arg)
        except ValueError as e:
            say(f"  --region-arg: {e}")
            return 2
        if args.region is None:
            say("  --region-arg belongs with --region N: it is the arguments of that one read")
            return 2
        say(f"  Sending operation 3, region {args.region}, with your arguments: "
            f"{frame(OP_READ, args.region, args.region_args)[:6].hex(' ')}")
    jobs = [(args.check, cmd_check), (args.device, cmd_device), (args.info, cmd_info),
            (args.show is not None, cmd_show), (bool(args.changes), cmd_changes),
            (bool(args.make_keymap), cmd_make_keymap), (bool(args.backup), cmd_backup),
            (bool(args.backup_all), cmd_backup_all),
            (args.report, cmd_report), (args.regions, cmd_regions),
            (args.region is not None, cmd_region),
            (bool(args.upload_user_data), cmd_upload_user_data)]
    chosen = [fn for on, fn in jobs if on]
    if not chosen:
        build_parser().print_help()
        say()
        say("  Try:  --check    then    --info")
        return 0
    started = time.monotonic()
    code = 0
    for n, fn in enumerate(chosen):
        if n:
            say()                                   # several commands in one run: keep it readable
        STOP["reason"] = ""                         # ... and each starts with a clean slate: a
                                                    # stale reason from the previous command would
                                                    # otherwise be printed as if this one made it
        result = fn(args)
        if result and not code:
            code = result                           # report the first failure, still do the rest
    if args.timing:
        say()
        title("Where the time went")
        for name, secs in SESSION["phases"].items():
            say(f"  {name:<32} {secs:6.1f} s")
        say(f"  {'-' * 32} --------")
        say(f"  {'all of it':<32} {time.monotonic() - started:6.1f} s")
        say(f"  bytes read                    {SESSION['bytes']:,}")
        secs = SESSION.get("read_seconds", 0.0)
        if SESSION["bytes"] >= 4096 and secs >= 0.5:
            say(f"  data arrived at               {SESSION['bytes'] / secs:8,.0f} bytes/s")
        elif SESSION["bytes"]:
            say("  the data came in one burst - too little of it to measure a speed")
        written = [f for f in (args.backup, args.make_keymap, args.out) if f]
        if written:
            say(f"  written: {', '.join(written)}")
        else:
            say("  Nothing was written to disk: the reading is kept in memory for this run only,")
            say("  which is why several commands together read the remote only once.")
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        say("\n  stopped.")
        raise SystemExit(130)
    except BrokenPipeError:
        # output was piped into something that stopped reading (head, less q) - not an error
        try:
            fd = os.open(os.devnull, os.O_WRONLY)
            os.dup2(fd, sys.stdout.fileno())
        except OSError:
            pass
        raise SystemExit(0)
