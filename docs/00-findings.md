# Prestigo SRT9320/10 — verified findings and working notes

Goal: **read-only backup of the full 8 MB NOR flash** inside the Philips Prestigo
SRT9320/10 universal remote control. Nothing may ever be written to the device.

## 1. Device / USB identity (measured on this PC, not from datasheets)

```
USB VID:PID      0471:2067   (Philips/NXP; the pair is not in usb.ids, DeviceHunt or LKDDb
                              => unregistered ID coming from the device firmware itself)
bcdUSB           1.00        full-speed 12 Mbit/s, EP0 maxpacket 16
Device class     0xFF / subclass 0xA0 / protocol 0xB0   (vendor specific)
Strings          iManufacturer = iProduct = iSerialNumber = 0  (none)
Configuration    1 interface, self-powered, remote wakeup, bMaxPower = 2 mA
Endpoints        EP1 OUT  interrupt 16 B   interval 10 ms   (command)
                 EP1 IN   interrupt 16 B   interval 10 ms   (status)
                 EP2 OUT  bulk        64 B                  (data out)
                 EP2 IN   bulk        64 B                  (data in)
Linux            no kernel driver bound -> interface 0 is free for libusb
urbnum at first look = 5 (nothing but enumeration had ever touched it)
```

The endpoint topology + `EP0=16 B` + `bcdUSB 1.00` + `0xFF/0xA0/0xB0` match the
**Philips/NXP PDIUSBD12 reference & evaluation-board firmware family** (its PC
manual defines exactly "Main In/Main Out bulk" + "Status interrupt" endpoints and
offers a *loopback* demo mode). So the USB stack on the remote is homegrown code on
NXP reference firmware, and `0471:2067` is a leftover default — there is no public
protocol documentation for it.

## 2. Board (from the photos in `reverse-engineering/resources/`)

| Silkscreen / marking | Meaning |
|---|---|
| `SRT 9320/10`, `BA41-029-01`, `9320 4.1 2008-44-LF`, `DESIGNED BY NXP SEMICONDUCTORS`, `MADE IN INDONESIA` | 2008 NXP-designed main PCB |
| `M32C / M30800SAGP / 032B100 / PBF` (QFP100) | Mitsubishi M32C/80 main CPU, 16/32 bit, external memory bus |
| `ST` TSOP48 (M29W640GT) | **the target**: 64 Mbit = 8 MB parallel NOR, 3 V, x8/x16 |
| `ISSI IS62WV25616BLL` TSOP44 | 512 KB (32 Kx16) low-power SRAM, volatile |
| `PHILIPS PDIUSBD12 7BU2S` TSSOP48 | USB device controller with 8-bit parallel bus |
| `LVC139 / GLSE805` U102 | dual 2→4 decoder: generates the chip-selects |
| `H6.000M` crystal + SO8 near U111 | clock for the USB/CPU domain |
| 2 blue IR emitters (6302/1205), IR receiver, LCD flex with display driver QFP | normal remote functions |

Interfaces visible on the board:
* **no populated debug/serial header**;
* one **unpopulated 7-pad factory test cluster** on the solder side (4 large + 3 small
  round pads, next to Q6101/Q6102 "WV42", label block `E131175 / 94V-0 / TC-4B`) —
  most likely a pogo-pin fixture interface, function unknown;
* **3 large gold pads** in/near the battery compartment = dock/charge contacts
  (`Input 5V 2A`).

## 3. Flash chip facts that matter (ST/Numonyx M29W640GT, `reverse-engineering/resources/M29W640GH.PDF`)

* 8 MB = 4 Mword × 16 or 8 Mbyte × 8, selected by the **BYTE pin**; TSOP48 12×20 mm; 2.7–3.6 V.
* **M29W640GT = "Top Boot"**: 135 blocks = 8 parameter blocks × 8 KB at the **top** of the
  address space + 127 main blocks × 64 KB.
* Manufacturer code **0020h**, device codes **227E + 2210 + 2201h**; Intel/StrataFlash command
  set, CFI-compatible (good for validating a hardware read later).
* **`VPP/WP` may legally float** (internal pull-up ⇒ program/erase enabled).
  ⚠️ Unless Philips deliberately tied it to GND, **the chip has no hardware write
  protection**. Never run the vendor "firmware update" and never send blind bytes.
* `RP` (reset) must be high for the chip to answer — relevant only for a socket/clip read.

## 4. Where the wanted data lives

The user manual (ch. 5 FAQ) states explicitly: *"Alle Benutzereinstellungen werden im
Flash-Speicher der Fernbedienung gespeichert"* — **all user settings, activities,
favorites and learned IR data live in this 8 MB flash**, together with the firmware,
the GUI assets and the 300 000-device code library. The 512 KB SRAM is scratch only.
=> a single 8 MB image is the complete backup. Nothing else is irreplaceable.

## 5. Route decision

1. **USB first (chosen).** The remote is designed to be updated over USB by the Philips
   **PrestigoSync** PC tool (CD-ROM / "Software & drivers" download; Philips FAQ
   XC000014587 also mentions the newer **Configo** tool), which means the CPU firmware
   *does* implement a memory read/transfer protocol. Plan: passive recon → identify the
   protocol (live probing and/or sniffing PrestigoSync in a KVM Windows VM via `usbmon`)
   → replay it with a Python dumper → 8 MB image, twice, SHA-256 compared.
2. **Chip-level read (fallback, needs bench gear the user does not have).** Best Linux
   option is a FlashcatUSB xPort (16c0:05de) + TSOP48 NOR clip/socket, or an XGecu
   T56 + TSOP48 **NOR** adapter with `minipro`; Elnec/Batronix/Xeltek officially support
   M29W640GT. A professional read-out is the realistic variant given "no soldering".

## 6. Host environment / status

* `libusb1` 1.0.30, `usbutils`, `flashrom` 1.6, Python 3.15 venv `.venv` with **pyusb 1.3.1** ✔
* `/dev/bus/usb/003/002` is `root:root crw-rw-r--` ⇒ normal users get **EACCES**.
  One-time fix: `sudo tools/grant-usb-access.sh` (writes a udev rule, no password prompts later).
* `usbmon` is built into the kernel; `/sys/kernel/debug` is root-only ⇒ `sudo` needed for captures.
* `/dev/kvm` + qemu + virsh exist ⇒ PrestigoSync can be run in a VM while sniffing on the host.

## 7. Tooling in this repo

| File | Purpose |
|---|---|
| `tools/grant-usb-access.sh` | one-time udev rule so the project can talk to the remote without sudo |
| `reverse-engineering/tools/recon.py` | staged USB recon: `info`, `strings`, `listen`, `bootlisten`, `vsweep`, `vsweep2`, `outprobe` (the last one is the only phase that sends bytes and needs an explicit flag) |
| `reverse-engineering/tools/analyze_dump.py` | `compare` (two reads must be byte-identical), `report` (endianness proof via the M32C vector table, 64 KiB used/erased block map, signature scan, string table), `strings` — self-tested on synthetic 8 MB fixtures |
| `reverse-engineering/backup/2026-12-05/{raw,logs,analysis}` | dump image, transaction logs, post-processing output |

Every phase appends a timestamped `.jsonl` (machine-readable, one record per USB
transaction) and a `.log` to `reverse-engineering/backup/2026-12-05/logs/`, so the whole session is
reconstructible.

## 8. Software-led route — researched outcome (see `docs/prestigosync-research.md`)

* The PC tool for this exact remote was **`srt9320_10_pcs_*.exe` ("PC software", 150.3 MB,
  published 2010-05-04)** under `http://download.p4c.philips.com/files/s/srt9320_10/`.
  That host now returns **Cloudflare 530 / error 1016** (origin deleted) and the file was
  **never captured by the Wayback Machine** → not obtainable from Philips any more.
* Verified independently today: the **live Philips DAM** for `SRT9320_10` serves only three
  objects (`…_qsg.pdf`, `…_dfu.pdf`, `…_wbo.pdf` from
  `tpvpxmqas.saas.contentserv.com/admin/rest/xcstream/…`) — **no `pcs` (PC software) object**,
  and the product pages lost their "Software & drivers" tab. No firmware image for this CTN
  was ever published.
* Successor tool **Configo 2.1** (`Philips Configo 2.1 Installer.exe`, 27.7 MB, Philips-signed,
  v2.1.5.0 / v2.1.7.0, sha256 `621691dc…0d89ec`) is likewise gone:
  `www.streaming.philips.com/MyPrestigoV3/Windows/en/…` → 530. Configo's own guide names only
  SRU6006 / SRU6008 / SRT8215 as supported models, so it may not even talk to an SRT9320.
* ⚠️ **`myprestigo.com` / `www.myprestigo.com` are no longer Philips properties**: they now serve
  a squatter "Loading…" page with a token redirect. Do not open them in a browser.
* The "analysis date: today" on those Configo sandbox records is a **batch re-scan of stored
  samples, not proof of a live download source**.
* Only special mode documented anywhere: **Menu + Guide pressed together → touch-screen
  calibration menu** (Philips FAQ XC000011008). No recovery/download mode exists in public.
* Zero public trace of the protocol: no write-ups, `.inf`, driver GUID, forum RE threads,
  or repositories for `0471:2067` / Prestigo / PrestigoSync.

Consequence: the protocol must be recovered **from the device itself** (the recon phases), or
from a PrestigoSync CD-ROM if one can still be bought second-hand. That makes Phase 1 the
critical path — it is currently blocked only on USB permission (§6).
