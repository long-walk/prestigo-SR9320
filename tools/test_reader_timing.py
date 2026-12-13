#!/usr/bin/env python3
"""Check the reader against a simulated remote - no hardware needed.

    .venv/bin/python tools/test_reader_timing.py

The simulation reproduces what the USB capture of 2026-12-10 recorded the real remote doing
(docs/08-vendor-capture.md), packet for packet in shape if not in speed:

  * a command frame is 16 or 64 bytes; byte 0 is the operation, byte 1 the region;
  * a SHORT packet on EP1 OUT (the vendor's one 0x00 byte, or a zero-length packet) executes it -
    a full 16-byte packet of zeros does not, it is just another frame;
  * the answer starts with a packet of four bytes holding the length of the answer;
  * operation 3 then announces a block on EP2, and sends `[u32 length][payload]` there;
  * reports are padded to the packet with 0x66, the self-description is 142 bytes when the remote
    is idle and 64 while it is busy.

What the tests hold the program to:

  1. never write a frame while the remote still has an answer on its way. That is the one thing
     that makes the real device reset itself (docs/01-protocol.md §6), and it is easy to break
     while making the reader quicker;
  2. send operation 0x02 only through --upload-user-data, and only behind its gates: the file
     must be exactly region 0's size, a fresh complete read must land first (the rollback), the
     word UPLOAD must be typed, and the `02 00` acknowledgement must arrive before a single image
     byte moves (docs/15-write-path-captured-2026-12-13.md); every other route still cannot
     produce it;
  3. read by the announced length, and take the WHOLE announced block on the framed path: stopping
     where the device records happen to end is what left the real remote answering commands and
     sending no data at all on 2026-12-11, until its power was cycled - a pipe clear and a
     device reset were both tried on the stuck remote and neither helped;
  4. keep working when the remote is slow to answer, when it is quick, and with the framed
     exchange switched off (PRESTIGO_FRAMED=0);
  5. still find the records in the data it reads;
  6. read the learned codes through the record directory, not through the byte scan (docs/16):
     a compaction moves records without moving them between slots, stale bytes must not merge
     into phantom records, and a headerless backup file must land on the reader's coordinates
     (docs/15 §B) - otherwise --from reads the settings record four bytes off.
"""
from __future__ import annotations

import errno
import importlib.util
import io
import os
import pathlib
import struct
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("app", HERE / "philips_prestigo_srt9320.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

WINDOW = 262_144
MAXPACKET = {app.EP_INT_IN: 16, app.EP_BULK_IN: 64}
IDENTITY = (b"\x00\x00\x00\x01SRT9320 \x00\x05\x01\x0a\x00\x01\x06\x0e\x00\x01\x00\x00"
            + struct.pack("<I", 4) + struct.pack("<I", 4) + struct.pack("<I", 35)
            + struct.pack("<I", 35) + b"\x28\x00" + struct.pack("<I", 1965010) + b"\x00\x00"
            + struct.pack("<I", 48) + b"\x30\x00\x02")


class FakeUSBError(Exception):
    def __init__(self, msg):
        super().__init__(msg)
        self.errno = errno.ETIMEDOUT
        self.strerror = msg


class Transfer:
    """One answer, as the host controller sees it: packets that add up to the payload.

    A read consumes packets until its buffer is full or a short packet ends the transfer, which
    is why a 4-byte read returns exactly the length header and the 64-byte read behind it returns
    the whole report.
    """

    def __init__(self, ep, due, packets):
        self.ep = ep
        self.due = due
        self.packets = list(packets)
        self.at = 0

    def take(self, size, maxpacket):
        out = b""
        while self.at < len(self.packets):
            pkt = self.packets[self.at]
            if out and len(out) + len(pkt) > size:
                break                          # the URB's buffer is full: complete it
            out += pkt
            self.at += 1
            if len(pkt) < maxpacket:
                break                          # short packet: the transfer is over
        return out

    @property
    def empty(self):
        return self.at >= len(self.packets)


class FakeRemote:
    """A remote that answers operations 0/1/3 the way the capture shows, only quicker."""

    def __init__(self, pace=0.001, start_delay=0.02, window=WINDOW, sleepy=False,
                 strict_order=False, short_identity=True, bulk_frames=0, no_header=False,
                 ack=None):
        self.pace = pace                      # seconds between the packets it sends
        self.start_delay = start_delay        # seconds before the first packet of an answer
        self.window_size = window
        self.sleepy = sleepy                  # answer slowly, like a tired device
        self.strict_order = strict_order      # only hand out the window after operations 1 and 2
        self.short_identity = short_identity  # answer the self-description with 64 bytes
        self.bulk_frames = bulk_frames        # deliver a region as frames of this size (0: one)
        self.no_header = no_header            # deliver a region WITHOUT its 4-byte frame header
        self.ack = ack                        # the write acknowledgement: None = the captured
                                              # `02 00`, b"" = silence, else wrong bytes
        self.refused = 0
        self.queue = []                       # Transfer objects, per endpoint
        self.writes = []                      # every frame we were sent
        self.violations = []                  # frames sent while we were still talking
        self.order = []                       # (operation, region), in order
        self.downloads = []                   # (length, type) of every operation-2 frame accepted
        self.bulk_stream = bytearray()        # everything written to EP2 OUT, in order
        self.pending_len = 0                  # the length the write frame announced
        self.committed = False                # True once every announced image byte has arrived
        self.region0 = None                   # region-0 content override (None: the generated one)
        self.t0 = time.monotonic()
        self.selected = 0
        self.region = 0
        self.bulk_out = 0

    def now(self):
        return time.monotonic() - self.t0

    # -- host writes to us -------------------------------------------------------------
    def write(self, ep, payload, timeout=None):
        # An answer we have offered and the host has not taken yet: a frame written now is the one
        # thing that makes the real remote reset itself (docs/01-protocol.md §6). A transfer that
        # is due in the future counts too, because on the real device the remote is already busy
        # composing it - which is exactly what the reader is supposed to wait out.
        pending = [q for q in self.queue if q.at < len(q.packets)]
        frame = bytes(payload)
        if pending and ep == app.EP_INT_OUT and frame and len(frame) > 1:
            self.violations.append((round(self.now(), 3), len(pending), frame[:8].hex()))
        self.writes.append((round(self.now(), 3), ep, frame))
        if ep == app.EP_BULK_OUT:
            self.bulk_out += len(frame)
            self.bulk_stream += frame
            if self.pending_len and not self.committed \
                    and len(self.bulk_stream) >= self.pending_len:
                # the image is in, byte for byte: from here the remote holds what was sent, which
                # is what makes the verify read of a write test meaningful
                self.region0 = bytes(self.bulk_stream[:self.pending_len])
                self.committed = True
            return len(payload)
        if ep != app.EP_INT_OUT:
            return len(payload)
        if len(frame) <= 1:                     # a short packet: execute what is selected
            self._answer(self.selected, self.region)
        elif len(frame) in (16, 64):
            if frame[0] == app.OP_PREPARE:
                # the captured write (docs/15): `02 <len LE> <type LE>`. Only that shape is
                # accepted, and only type 2 is modelled - anything else is still a scream.
                if len(frame) < 9 or struct.unpack_from("<I", frame, 5)[0] != 2:
                    raise AssertionError(f"the reader sent operation 0x02 in an unmodelled "
                                         f"shape ({frame[:9].hex(' ')})")
                self.pending_len = struct.unpack_from("<I", frame, 1)[0]
                self.downloads.append((self.pending_len, 2))
                self.selected = frame[0]
                self.region = 0
                self.order.append((frame[0], 0))
            else:
                self.selected = frame[0]
                self.region = frame[1] if len(frame) > 1 else 0
                self.order.append((frame[0], self.region))
        else:
            raise AssertionError(f"unexpected frame of {len(frame)} bytes")
        return len(payload)

    def _answer(self, operation, region):
        delay = self.start_delay * (8 if self.sleepy else 1)
        step = self.pace * (8 if self.sleepy else 1)
        if operation == app.OP_STATUS:                       # 0: who am I
            body = IDENTITY if self.short_identity else (IDENTITY + b"\x00" * 34 + b"((P2")[:78]
            body = (body + b"\x66" * 64)[:64] if self.short_identity else \
                (body + b"\x66" * 142)[:142]
            self._push(app.EP_INT_IN, len(body), body, delay, step)
        elif operation == app.OP_INFO:                       # 1: the vendor info block
            body = (b"\x01\x00\x05\x02\x10\x03\x01\x37\x00\x2d\x00" + b"\x66" * 64)[:64]
            self._push(app.EP_INT_IN, len(body), body, delay, step)
        elif operation == app.OP_PREPARE:                     # 2: the write frame was triggered
            if self.ack == b"":
                pass                                      # a remote that does not acknowledge
            else:
                body = ((self.ack or b"\x02\x00") + b"\x66" * 64)[:64]
                self._push(app.EP_INT_IN, len(body), body, delay, step)
        elif operation == app.OP_READ:                       # 3: read a region
            size = {0: self.window_size, 2: 800, 6: 9324}.get(region)
            if size is None:
                self.refused += 1                            # unknown region: say nothing
                return
            if region == 0 and self.strict_order and {(0, 0), (1, 0)} - {(o, r) for o, r in self.order}:
                self.refused += 1                            # a remote that insists on the walk
                return
            # the report the capture shows: one opcode byte, one status byte, then the length of
            # the block as a 32-bit little-endian number, padded out to the packet with 0x66
            body = (bytes([app.OP_READ, 0]) + struct.pack("<I", size) + b"\x66" * 64)[:64]
            self._push(app.EP_INT_IN, len(body), body, delay, step)
            block = self._region_bytes(region, size)
            if self.bulk_frames:
                self._push_framed(block, delay + step)
            else:
                self._push(app.EP_BULK_IN, size, block, delay + step, step,
                           header=not self.no_header)
        if operation == app.OP_READ and region == 0:
            self.order.append(("answered", region))

    def _region_bytes(self, region, size):
        """The block content, with the records the reader is expected to find in region 0."""
        if region == 0 and self.region0 is not None:
            return self.region0[:size]
        if region == 2:
            return b"\xff" * size
        if region == 6:
            entry = struct.pack("<III", 0x11223344, 10188, 10192)
            return (entry * 1000)[:size]
        head = b"\x06" + b"UST Projektor".ljust(67, b"\0") + b"\x00" * 32
        records = [bytes.fromhex("300001000200") + bytes([i]) + struct.pack("<HHH", 0x101d, 0x990,
                     0x3b36) + f"Device {i}".encode().ljust(32, b"\0") + b"\0" * 47
                     + struct.pack("<HH6xH", 53, 72 * (i + 1), 0xbd5e) for i in range(6)]
        activities = b"\x01\x01\xdc" + b"Fernsehen".ljust(29, b"\0") + b"\x00" * 330
        blob = b"".join([head] + records + [activities])
        return (blob + bytes([0xFF]) * size)[:size]

    def _push(self, ep, length, payload, delay, step, header=True):
        """One answer: the 4-byte length packet, then the payload in max-packet-sized packets.

        `header=False` leaves the length packet out - the remote does that sometimes (measured
        2026-12-12): the payload simply starts, and the report's announcement is the only length.
        """
        maxp = MAXPACKET[ep]
        packets = [struct.pack("<I", length)] if header else []
        packets += [payload[i:i + maxp] for i in range(0, len(payload), maxp)]
        due = self.now() + delay
        transfer = Transfer(ep, due, packets)
        # the first packet's due time is what a read waits for; the rest rides along in the URB
        transfer.due = due
        self.queue.append(transfer)

    def _push_framed(self, block, due):
        """One region delivered as several [u32 length][payload] frames on the data pipe - the
        way the real remote sends a 3 MiB region: frames of 65,536 bytes under one announcement
        (docs/08 §6). Each frame is its own transfer, headed by its own length packet."""
        maxp = MAXPACKET[app.EP_BULK_IN]
        for i in range(0, len(block), self.bulk_frames):
            chunk = block[i:i + self.bulk_frames]
            packets = [struct.pack("<I", len(chunk))]
            packets += [chunk[j:j + maxp] for j in range(0, len(chunk), maxp)]
            self.queue.append(Transfer(app.EP_BULK_IN, due, packets))

    # -- host reads from us ------------------------------------------------------------
    def read(self, ep, size, timeout=None):
        wait = (timeout or 0) / 1000.0
        deadline = time.monotonic() + wait
        while True:
            for transfer in list(self.queue):
                if transfer.ep != ep:
                    continue                     # the answer is owed on a different pipe
                if transfer.due > self.now():
                    continue
                data = transfer.take(size, MAXPACKET[ep])
                if data:
                    if transfer.empty:
                        self.queue.remove(transfer)
                    return data
            if time.monotonic() >= deadline:
                raise FakeUSBError("Operation timed out")
            time.sleep(0.0005)

    def clear_halt(self, ep):
        pass                                   # the vendor software's only recovery, modelled

    def reset(self):
        self.queue.clear()

    # unused parts of the pyusb interface
    def set_interface_altsetting(self, **kw):
        pass

    def is_kernel_driver_active(self, i):
        return False


def run(name, expect_full=False, deep_limit=0, expect_deep=None, framed=True, **kwargs):
    limit = kwargs.pop("limit", 0) or app.READ_LIMIT_DEFAULT
    remote = FakeRemote(**kwargs)
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = framed
    sink = {"bulk": bytearray(), "int": bytearray()}

    identity = app.ask_identity(remote, sink) if framed else _legacy_identity(remote, sink)
    # and now the real reader function, not a copy of it
    hard = limit if limit != app.READ_LIMIT_DEFAULT else 0
    sink["bulk"] = bytearray()                            # the arming reports are not the window
    buf, ints, took, armed = app.read_profile_area(remote, limit=limit, progress=False,
                                                   sink=sink, hard_target=hard,
                                                   deep_limit=deep_limit)
    got = len(buf)
    sink["bulk"] = buf
    target = app.read_target(bytes(buf))
    recs = app.parse_device_records(bytes(buf))
    ok = True
    problems = []
    if remote.violations:
        ok = False
        problems.append(f"{len(remote.violations)} frame(s) written while the remote was still "
                        f"sending, first at {remote.violations[0]}")
    selects = [o for o, r in remote.order if isinstance(o, int)]
    if selects != sorted(selects):
        ok = False
        problems.append(f"operations were not asked for in ascending order: {selects}")
    if identity is None:
        ok = False
        problems.append("the self-description record was not found")
    elif app.parse_identity(identity)["other_counters"].get("0x37") == 0x66666666:
        ok = False
        problems.append("a field behind the end of a short answer was reported as a value")
    if len(recs) < 5:
        ok = False
        problems.append(f"only {len(recs)} device records parsed from {got:,} bytes")
    if not armed:
        ok = False
        problems.append("the reader could not start the data stream")
    if got < target:
        ok = False
        problems.append(f"stopped after {got:,} bytes but {target:,} are needed")
    announced = getattr(remote, "announced", 0) or 0
    path = "framed" if framed and not remote.refused else \
        ("legacy" if not framed else "framed+fallback")
    if path == "framed" and announced and got != announced + 4:
        # The framed path has to take the WHOLE announced block. Stopping where the structures
        # happen to end used to be the clever thing to do; on the real remote of 2026-12-11 a
        # block left half-sending means the next read of anything returns 0 bytes until the
        # device has had its power taken out, which costs more than the 4.3 s the whole window
        # takes - and, unlike the window, it is not something the program can do by itself.
        ok = False
        problems.append(f"framed reading took {got:,} of the {announced + 4:,} bytes it was "
                        f"announced; a half-read block puts the remote out of step")
    if not expect_full and path != "framed" and got > max(target, limit) + 4096:
        ok = False
        problems.append(f"read {got:,} bytes although {target:,} are enough")
    if expect_deep is True and got <= target:
        ok = False
        problems.append(f"stopped at {got:,} bytes although the remote was quick enough to "
                        f"reach the button tables")
    if expect_deep is False and path != "framed" and got > target + 4096:
        ok = False
        problems.append(f"read {got:,} bytes on a slow remote; it should stop at the records")
    if expect_full and got < limit - 64:
        ok = False
        problems.append(f"stopped after {got:,} bytes although {limit:,} were asked for")
    print(f"  {name:<34} {got:>8,} bytes in {took:5.2f} s   "
          f"{len(recs)} records, identity {'yes' if identity else 'NO'}, "
          f"{len(remote.violations)} too-early frame(s), {path}")
    for p in problems:
        print(f"      !! {p}")
    return ok


def _legacy_identity(remote, sink):
    """What ask_identity() used to be, for the PRESTIGO_FRAMED=0 path."""
    app.send_frame(remote, app.frame(app.OP_STATUS), sink)
    app.send_frame(remote, b"", sink)
    app.drain(remote, sink, 8.0, until=lambda s: app.find_identity(bytes(s["int"])) is not None)
    return app.find_identity(bytes(sink["int"]))


def test_regions():
    """The region argument: the same command, three regions, three announced sizes."""
    remote = FakeRemote(pace=0.0005, start_delay=0.01)
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = True
    sink = {"bulk": bytearray(), "int": bytearray()}
    sizes = {}
    for region in (app.REGION_WINDOW, app.REGION_BLOCK_800, app.REGION_ICON_INDEX, 5):
        sink["bulk"] = bytearray()
        got = app.read_region(remote, sink, region, progress=False)
        sizes[region] = None if got is None else got[0]
    want = {0: WINDOW, 2: 800, 6: 9324, 5: None}
    ok = sizes == want
    print(f"  {'regions answer with their sizes':<34} " +
          "  ".join(f"{r}:{'-' if v is None else format(v, ',')}" for r, v in sizes.items()))
    if not ok:
        print(f"      !! expected {want}")
    return ok


def test_multiframe():
    """A region that arrives as several frames must be followed to the announced total.

    The real remote announces 3,145,728 bytes for `03 05` and delivers them in frames of
    65,536 (docs/08 §6). A reader that stops at the end of the first frame has stopped
    mid-transfer - on this remote the one thing it never recovers from without a power
    cycle - so while the announced total is not in, the next frame header must be followed.
    """
    remote = FakeRemote(pace=0.0005, start_delay=0.01, window=8192, bulk_frames=3000)
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = True
    app.CANCEL["asked"] = ""
    sink = {"bulk": bytearray(), "int": bytearray()}
    announced, payload, done = app.read_region(remote, sink, app.REGION_WINDOW, progress=False)
    ok = (announced == 8192 and len(payload) == 8192 and done and not remote.violations)
    print(f"  {'a region split into frames':<34} "
          f"announced {announced:,}, read {len(payload):,}, complete={done}, "
          f"{len(remote.violations)} too-early frame(s)")
    if not ok:
        print("      !! the reader stopped at the end of the first frame: a multi-frame region "
              "would be left half-sent, and that needs a power cycle to undo")
    return ok


def test_headerless():
    """A transfer that arrives without its frame header must still be read to the end.

    Measured on the real remote 2026-12-12: from an empty pipe the remote sometimes leaves the
    4-byte frame header out of a region transfer and starts with the payload itself (region 6,
    five requests in a row). The report's announced total is the commitment, so the reader has to
    take the payload at its word - before this, those transfers read as "announced and sent none
    of them", and the data left on the pipe poisoned the next command's length header.
    """
    remote = FakeRemote(pace=0.0005, start_delay=0.01, window=8192, no_header=True)
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = True
    app.CANCEL["asked"] = ""
    sink = {"bulk": bytearray(), "int": bytearray()}
    got = app.read_region(remote, sink, app.REGION_WINDOW, progress=False)
    if got is None:
        print("  a transfer without its frame header       FAILED: read_region returned None")
        return False
    announced, payload, done = got
    want = remote._region_bytes(app.REGION_WINDOW, 8192)
    # The sink is what --info/--show parse, and it must hold the transfer the way the framed
    # path does: the length bytes a framed transfer would have put in front, then the payload
    # in wire order. Checking only the returned payload let a headerless transfer through that
    # handed the parser a rotated buffer - which is how the live read of 2026-12-12 crashed.
    sink_ok = bytes(sink["bulk"]) == struct.pack("<I", 8192) + want
    ok = (announced == 8192 and done and payload == want and not remote.violations
          and sink_ok and app.SESSION.get("framing") == "headerless")
    print(f"  {'a transfer without its frame header':<34} "
          f"announced {announced:,}, read {len(payload):,}, complete={done}, "
          f"content {'exact' if payload == want else 'WRONG'}, "
          f"sink {'in order' if sink_ok else 'WRONG'}, "
          f"framing={app.SESSION.get('framing')}, {len(remote.violations)} too-early frame(s)")
    if not ok:
        print("      !! the headerless transfer was not read, or not read correctly")
    return ok


def test_refusal():
    """A remote that insists on the full walk must be noticed, and the long way must work.

    The long way may not include operation 0x02, and this test is the reason: the walk used to
    ask for "record 2" on its way to record 3, and in 2026-12-10 the capture showed that byte 0 is
    an operation - operation 2 being the one that lets an image into the remote. The ban lives in
    arm_records(), so the fallback cannot grow the command back by accident.
    """
    remote = FakeRemote(pace=0.001, start_delay=0.02, strict_order=True)
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = True
    sink = {"bulk": bytearray(), "int": bytearray()}
    quick = app.arm_records(remote, sink, (app.OP_READ,))
    banned = None
    try:
        app.arm_records(remote, sink, (app.OP_INFO, app.OP_PREPARE, app.OP_READ))
    except ValueError as e:
        banned = str(e)
    long_way = app.arm_records(remote, sink, (app.OP_STATUS, app.OP_INFO, app.OP_READ))
    ok = (not quick) and long_way and len(sink["bulk"]) > 128 and not remote.violations
    ok = ok and banned is not None
    print(f"  {'remote that refuses the direct route':<34} "
          f"direct {'accepted' if quick else 'refused as simulated'}, long way "
          f"{'works' if long_way else 'FAILS'}, {len(sink['bulk']):,} bytes, "
          f"{len(remote.violations)} too-early frame(s), "
          f"{'write operation refused' if banned else '!! WOULD SEND OPERATION 0x02'}")
    if not ok:
        print(f"      !! the reader did not fall back to walking the records ({banned})")
    return ok


def test_cap_strands():
    """`--limit` is the one route that can still leave a block half-sent - and it must know it.

    The framed reading otherwise takes the announced block to its end (rule 8 in docs/01 §6), which
    the cases above assert by byte count. This test covers the other side of the same rule: an
    explicit cap does stop short, on purpose, and what it leaves behind must be reported rather
    than papered over with a pipe clear that measurably does nothing.
    """
    remote = FakeRemote(pace=0.0005, start_delay=0.01)
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = True
    sink = {"bulk": bytearray(), "int": bytearray()}
    got = app.read_region(remote, sink, app.REGION_WINDOW, limit=2048, progress=False,
                          cap_at_limit=True)
    announced, payload, done = got
    words, _ = app.stop_stream(remote, announced, len(payload), leave_it=True)
    still_running = any(q.at < len(q.packets) for q in remote.queue)
    ok = (not done) and len(payload) <= 2048 and still_running and "leaving" in words
    print(f"  {'an explicit --limit stops short':<34} {len(payload):,} of {announced:,} bytes, "
          f"complete={done}, transfer left running={still_running}, "
          f"{'reported honestly' if 'leaving' in words else '!! CLAIMS TO HAVE CLEANED UP'}")
    if not ok:
        print("      !! the capped reading is not behaving as the documented exception to rule 8")
    return ok


def test_region_arguments():
    """The six-byte form of region 4 - and the ban holding when a frame grows an argument tail."""
    ok = True
    checks = [("0,0,1", bytes([3, 4, 0, 0, 0, 1])), ("0,0,258", bytes([3, 4, 0, 0, 1, 2])),
              ("1,2,65535", bytes([3, 4, 1, 2, 0xFF, 0xFF]))]
    for text, want in checks:
        got = app.frame(app.OP_READ, 4, app.region_command(text))[:6]
        if got != want:
            ok = False
            print(f"      !! --region-arg {text} produced {got.hex(' ')}, expected {want.hex(' ')}")
    for bad in ("0,0", "0,0,70000", "300,0,0"):
        try:
            app.region_command(bad)
            ok = False
            print(f"      !! --region-arg {bad} was accepted")
        except ValueError:
            pass
    if len(app.frame(app.OP_READ, 4, app.region_command("0,0,1"))) != app.FRAME_BYTES:
        ok = False
        print("      !! a framed command must still be the whole 64 bytes")
    try:
        app.report(None, {"bulk": bytearray(), "int": bytearray()}, app.OP_PREPARE, 4,
                   args=app.region_command("0,0,1"))
        ok = False
        print("      !! report() would have sent operation 0x02")
    except ValueError:
        pass
    print(f"  {'the six-byte read of region 4':<34} "
          f"{'03 04 A B Vh Vl, big-endian, and operation 2 still refused' if ok else 'FAILED'}")
    return ok


def _run_upload(remote, stdin_text, argv, tmp):
    """Run the real command layer against the simulation, with `tmp` as the working directory.

    Only the device lookup is simulated: open_device() hands back the FakeRemote, everything
    else - the size gate, the rollback read, the confirmation, the frame, the stream, the verify
    read - is the code that will meet a real remote.
    """
    old_cwd, old_stdin = os.getcwd(), sys.stdin
    old_open = app.open_device
    app.open_device = lambda wait=0.0: remote
    app.PACE.update(spacing=0.0, bulk=0.0, heard=False)
    app.GATE["outstanding"] = False
    app.FRAMED = True
    app.CANCEL["asked"] = ""
    try:
        sys.stdin = io.StringIO(stdin_text)
        os.chdir(tmp)
        return app.main(argv)
    finally:
        os.chdir(old_cwd)
        sys.stdin = old_stdin
        app.open_device = old_open


def test_upload_size_gate():
    """A file that is not exactly region 0 never reaches the device - not even a frame."""
    remote = FakeRemote(pace=0.0005, start_delay=0.01)
    opened = []

    def spy(wait=0.0):
        opened.append(wait)
        return remote

    old_open = app.open_device
    app.open_device = spy
    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = pathlib.Path(tmp) / "short.bin"
            src.write_bytes(b"\x5a" * 1000)
            code = app.main(["--upload-user-data", str(src)])
    finally:
        app.open_device = old_open
    ok = code != 0 and not opened and not remote.downloads and remote.bulk_out == 0
    print(f"  {'a wrong-size file is refused':<34} "
          f"exit {code}, device opened {len(opened)} time(s), "
          f"write frames {len(remote.downloads)}, image bytes {remote.bulk_out}")
    if not ok:
        print("      !! the size gate did not hold")
    return ok


def test_upload_confirm_gate():
    """Without the typed word: the rollback read happens, and nothing else does."""
    remote = FakeRemote(pace=0.0005, start_delay=0.01)
    before = remote._region_bytes(0, WINDOW)          # what the rollback must hold
    with tempfile.TemporaryDirectory() as tmp:
        src = pathlib.Path(tmp) / "image.bin"
        src.write_bytes(b"\x5a" * WINDOW)
        code = _run_upload(remote, "nope\n", ["--upload-user-data", str(src)], tmp)
        rb = list(pathlib.Path(tmp).glob("user_data_0_pre_upload_*.bin"))
        rollback_ok = len(rb) == 1 and rb[0].read_bytes() == before
        ok = (code != 0 and not remote.downloads and remote.bulk_out == 0 and rollback_ok)
        print(f"  {'the missing word stops it':<34} "
              f"exit {code}, write frames {len(remote.downloads)}, "
              f"image bytes {remote.bulk_out}, rollback read first: {rollback_ok}")
        if not ok:
            print("      !! the confirmation gate did not hold")
    return ok


def test_upload_no_ack():
    """A write frame the remote does not acknowledge is not followed by a single image byte."""
    old_first = app.FIRST_REPLY
    app.FIRST_REPLY = 0.3                      # don't spend the real patience on a silent fake
    ok = True
    try:
        for ack, name in ((b"", "silent"), (b"\x02\x63", "refusing with status 0x63")):
            remote = FakeRemote(pace=0.0005, start_delay=0.01, ack=ack)
            with tempfile.TemporaryDirectory() as tmp:
                src = pathlib.Path(tmp) / "image.bin"
                src.write_bytes(b"\x5a" * WINDOW)
                code = _run_upload(remote, "UPLOAD\n", ["--upload-user-data", str(src)], tmp)
                good = (code != 0 and remote.downloads == [(WINDOW, 2)]
                        and remote.bulk_out == 0 and not remote.committed)
                print(f"  {'no `02 00` (' + name + ') stops it':<34} "
                      f"exit {code}, frame sent, image bytes {remote.bulk_out}, "
                      f"committed {remote.committed}")
                if not good:
                    print("      !! the acknowledgement gate did not hold")
                ok = ok and good
    finally:
        app.FIRST_REPLY = old_first
    return ok


def test_upload_happy():
    """The captured write, end to end: gates pass, the image lands, the read-back matches.

    The simulation commits an image only when every announced byte has arrived - the same
    contract the real remote's `02 00` acknowledgement gates - so a byte-exact read-back
    afterwards proves the whole stream went in: frame, image and verification read included.
    """
    remote = FakeRemote(pace=0.0005, start_delay=0.01)
    before = remote._region_bytes(0, WINDOW)          # what the rollback must hold
    blob = bytes((i * 7 + 3) & 0xFF for i in range(WINDOW))
    assert blob != before
    with tempfile.TemporaryDirectory() as tmp:
        src = pathlib.Path(tmp) / "image.bin"
        src.write_bytes(blob)
        code = _run_upload(remote, "UPLOAD\n", ["--upload-user-data", str(src)], tmp)
        rb = list(pathlib.Path(tmp).glob("user_data_0_pre_upload_*.bin"))
        rollback_ok = len(rb) == 1 and rb[0].read_bytes() == before
        ok = (code == 0 and remote.downloads == [(WINDOW, 2)]
              and bytes(remote.bulk_stream) == blob and remote.committed
              and remote.region0 == blob and rollback_ok and not remote.violations)
        print(f"  {'the write, end to end':<34} "
              f"frame {remote.downloads}, {len(remote.bulk_stream):,} image bytes in, "
              f"rollback {'exact' if rollback_ok else 'PROBLEM'}, "
              f"read-back {'match' if remote.region0 == blob else 'MISMATCH'}, "
              f"{len(remote.violations)} too-early frame(s)")
        if not ok:
            print("      !! the write did not complete the way the capture shows it")
    return ok


def test_learned_directory():
    """The learned-record directory decides what exists - not the byte scan (docs/16).

    The shape of 2026-12-13, built byte for byte: records in the area, a stale copy of one of
    them left directly behind by a compaction, a record that does not end with either scan
    marker (`06 df`), a directory whose slot 0 sits nearest the tail, and the `01 00 NN 00`
    physical-record flags. The directory must validate, the records must come back at exactly
    their directory lengths with their slot numbers, a corrupted total must reject the
    directory (and the scan fallback must then answer without slots), and only FF-surrounded
    flags with a slot below the count may count.
    """
    ok = True
    buf = bytearray(b"\xff" * (WINDOW + 4))
    buf[:4] = app.WINDOW_HEADER
    AREA, TAIL = app.LEARNED_AREA_START, app.LEARNED_DIR_TAIL

    rec0 = bytes.fromhex("020f6c04") + bytes(range(0x10, 0x2c)) + bytes.fromhex("00df")
    rec1 = bytes.fromhex("020f6c07") + bytes(range(0x30, 0x42)) + bytes.fromhex("06df")
    rec2 = bytes.fromhex("020f6c03") + bytes(range(0x50, 0x69)) + bytes.fromhex("7c03")
    residue = bytes.fromhex("020f6c03") + bytes(range(0x70, 0x89)) + bytes.fromhex("7c03")
    if not (len(rec0) == 34 and len(rec1) == 24 and len(rec2) == 31 and len(residue) == 31):
        print("  !! the synthetic records are not the sizes this test claims")
        return False
    buf[AREA:AREA + 34] = rec0                    # slot 0, ends with a scan marker
    buf[AREA + 35:AREA + 59] = rec1               # slot 1, ends `06 df` - no scan marker
    buf[AREA + 60:AREA + 91] = rec2               # slot 2
    buf[AREA + 92:AREA + 123] = residue           # stale bytes, outside the directory
    total = 34 + 24 + 31 + 3                      # records + one separator byte after each
    struct.pack_into("<HH", buf, TAIL, 3, total)
    struct.pack_into("<HH", buf, TAIL - 4, 0, 34)     # slot 0: the entry nearest the tail
    struct.pack_into("<HH", buf, TAIL - 8, 35, 24)    # slot 1
    struct.pack_into("<HH", buf, TAIL - 12, 60, 31)   # slot 2
    fw = app.LEARNED_FLAG_WINDOW
    buf[fw[0] + 40:fw[0] + 44] = bytes.fromhex("01000200")   # a flag, FF-surrounded
    buf[fw[0] + 49] = 0xAA
    buf[fw[0] + 50:fw[0] + 54] = bytes.fromhex("01000100")   # not FF-surrounded: not a flag
    buf[fw[0] + 60:fw[0] + 64] = bytes.fromhex("01000500")   # slot 5 >= count 3: ignored

    d = app.learned_directory(bytes(buf))
    recs, by_slot, directory, flags = app.learned_view(bytes(buf))
    ok &= d is not None and d["count"] == 3 and d["total"] == total
    ok &= directory is not None and [r["slot"] for r in recs] == [0, 1, 2]
    ok &= [len(r["bytes"]) for r in recs] == [34, 24, 31]     # the residue merged into nothing
    ok &= recs[1]["bytes"] == rec1
    ok &= set(by_slot) == {0, 1, 2} and flags == {2}
    bad = bytearray(buf)
    struct.pack_into("<H", bad, TAIL + 2, total + 1)          # a wrong total
    ok &= app.learned_directory(bytes(bad)) is None
    scan = app.learned_records(bytes(bad))
    ok &= bool(scan) and all(r["slot"] is None and not r["directory"] for r in scan)
    print(f"  {'the learned directory and its slots':<34} "
          f"{'validates' if d else 'REJECTED'}, record lengths {[len(r['bytes']) for r in recs]}, "
          f"flags {sorted(flags)}, corrupted total -> "
          f"{'scan fallback, no slots' if scan and all(r['slot'] is None for r in scan) else 'PROBLEM'}")
    return ok


def test_reader_coords():
    """A headerless 262,144-byte payload is the window without its header - put it back.

    The backup-all region files and the vendor export are the payload alone (docs/15 §B), while
    every fixed offset in the reader assumes the 4-byte window header of a live reading
    (docs/11). Without this, --from of such a file read the settings record four bytes off.
    """
    payload = bytes((i * 7 + 3) & 0xFF for i in range(WINDOW))
    b = app.reader_coords(payload)
    ok = (len(b) == WINDOW + 4 and b[:4] == app.WINDOW_HEADER and b[4:] == payload)
    full = app.WINDOW_HEADER + payload
    ok &= app.reader_coords(full) == full
    ok &= app.reader_coords(b"short") == b"short"
    print(f"  {'headerless payloads get their header back':<34} "
          f"{len(payload):,} -> {len(b):,} bytes; already-framed and small buffers untouched: {ok}")
    return ok


def test_from_headerless():
    """--from on a headerless region-0 file: the settings record must be found.

    The end-to-end shape of the bug above: a file of exactly WINDOW bytes with a settings
    record at its file offset 16,702 (reader 16,706). Before the normalisation --info reported
    "no settings record at the usual offset" for such a file; now the buffer carries the window
    header and the record is decoded where a live reading has it.
    """
    payload = bytearray(b"\xff" * WINDOW)
    struct.pack_into("<HHHHHHH", payload, app.SETTINGS_OFFSET - 4,
                     3, 4, 2, 80, 1, 0x011C, 0)     # file 16,702: de, bl 4, vol 2, 80 %, on
    old = app.SESSION.get("data")
    code, buf, ok = -1, b"", False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "user_data_0.bin"
            f.write_bytes(bytes(payload))
            code = app.main(["--from", str(f), "--info"])
            data = app.SESSION.get("data")
            buf = data[1] if data else b""
            ok = (code == 0 and len(buf) == WINDOW + 4 and buf[:4] == app.WINDOW_HEADER
                  and app.parse_settings(buf) is not None)
    finally:
        app.SESSION["data"] = old
    print(f"  {'--from a headerless file, end to end':<34} "
          f"exit {code}, settings {'decoded' if ok else 'NOT decoded'}, buffer {len(buf):,} bytes")
    return ok


def main():
    # the constants are scaled down so the test runs in seconds; the logic being tested is the
    # same code path the real reader uses, only the patience values differ
    app.IDLE_WAIT = 5          # the simulated device needs no 50 ms waits; this keeps the test quick
    app.FIRST_REPLY, app.FIRST_GATE = 1.5, 0.4
    app.BULK_QUIET = app.MAX_BULK_QUIET = 0.2
    app.REPLY_WAIT = 1.0
    app.TRAILING_QUIET = 0.05  # the post-transfer drain: quick in the simulation
    app.TRIGGER_DELAY = 0.005
    app.UPLOAD_SPACING = 0.0    # the image stream runs at the simulation's speed, not the vendor's
    app.QUIET_AFTER_DOWNLOAD = 0.05
    original_quiet = app.quiet_window
    app.quiet_window = lambda: min(0.25, original_quiet())

    results = [
        run("quick remote, framed reading", pace=0.001, start_delay=0.02),
        run("slow to answer, then streams", pace=0.001, start_delay=0.3),
        run("slow throughout", pace=0.02, start_delay=0.2, sleepy=True),
        run("full window asked for", pace=0.0002, start_delay=0.02, limit=8192, window=8192,
            expect_full=True),
        run("detail wanted, quick remote", pace=0.0005, start_delay=0.02, window=8192,
            deep_limit=4096, expect_deep=True),
        run("detail wanted, slow remote", pace=0.05, start_delay=0.05, window=8192,
            deep_limit=4096, expect_deep=False),
        run("long self-description", pace=0.001, start_delay=0.02, short_identity=False),
        run("PRESTIGO_FRAMED=0 (old path)", pace=0.001, start_delay=0.02, framed=False),
        test_regions(),
        test_region_arguments(),
        test_cap_strands(),
        test_multiframe(),
        test_headerless(),
        test_refusal(),
        test_upload_size_gate(),
        test_upload_confirm_gate(),
        test_upload_no_ack(),
        test_upload_happy(),
        test_learned_directory(),
        test_reader_coords(),
        test_from_headerless(),
    ]
    app.quiet_window = original_quiet
    app.FRAMED = True
    print()
    if all(results):
        print("  all good: no frame is ever sent while the remote is still talking,")
        print("            operation 0x02 goes out only through --upload-user-data, and")
        print("            only behind its gates - a wrong size, a missing word or a")
        print("            missing `02 00` each stop it before a single image byte moves -")
        print("            and every announced block was read to its end unless --limit")
        print("            asked for less - and the learned codes resolve through the record")
        print("            directory: slots survive a compaction, stale bytes merge into nothing")
        return 0
    print("  FAILED - the reader would reset a real remote")
    return 1


if __name__ == "__main__":
    sys.exit(main())
