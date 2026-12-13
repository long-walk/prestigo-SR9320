# How the PrestigoSync binaries were analysed — method, reasoning and commands

This is a working note about *method*: how `BackupUserSettings`, `SendFirmware`,
`user_data.bin` etc. were pulled out of Philips' Windows software without ever running it,
and how the 2009 USB data we captured was decoded. Everything here is **static analysis**:
no execution of vendor code, no contact with the remote.

> **Read this as the method note it is, and [09-vendor-binaries.md](09-vendor-binaries.md) as the
> answer.** This file was written during a strings-and-xrefs pass, and two of its conclusions were
> overtaken: that the commands could not be recovered statically (they could - the build has trace
> strings naming every function, and `reverse-engineering/tools/ps_dis.py` uses them), and that the write framing would
> need a capture to settle (it did get one, and it is [08-vendor-capture.md](08-vendor-capture.md)).
> What still holds is the part worth keeping: the order of work, the dead ends, and how to tell a
> string that means something from one that merely looks like it.

Why static analysis is even possible here: the build was never stripped. It kept the PDB
paths, the C++ RTTI records, the `Class::Method` trace strings, and — most importantly — the
**compiled type library**, which is effectively Philips' own IDL file.

Tooling available on this host: `file`, `strings`, `objdump`, `7z`, `python3`, `openssl`,
`sed`. *Not* available: `msitools`, `cabextract`, `radare2`, `ghidra`, `tshark` — so where a
dedicated tool was missing, Python replaced it (see §6 and `reverse-engineering/tools/ps_scan.py`).

---

## 1. Fingerprint the artefact before touching it

```bash
cd "reverse-engineering/resources/Philips PRESTIGO SRT9320"
ls -l; sha256sum *; file *
```

The SHA-256 goes into the notes so a later claim can always be tied back to *this* file.
`file` said `PE32 executable for MS Windows 5.00 (GUI), Intel i386` — a 145 MB GUI EXE is
already suspicious: too big for a stub, so a payload must be inside.

**Lesson:** the 3.4 MB `.msi` handed to me first was only the installer shell. Had I stopped
there I would have wrongly concluded the software contained nothing. Compare sizes first.

## 2. Prove a cabinet is embedded, and find where

Microsoft cabinets start with the magic `MSCF`. A cabinet header is only 36 bytes, and
offset 8 holds `cbCabinet` (u32 LE, total cabinet size) — that alone tells us whether the
whole cab is appended inside the EXE:

```python
d = pathlib.Path("Philips PrestigoSync 1.0 Installer.exe").read_bytes()
i = d.find(b"MSCF")                      # -> 0x50f20
cbCabinet, = struct.unpack_from("<I", d, i + 8)   # -> 151918684  (144.9 MiB)
len(d) - i                                     # -> 151986272  => cab fits, it is appended
```

A cross-check with `strings -n 6 "$f" | grep -Ei "\.(cab|exe|dll|chm|pdf|msi)$"` listed
`Install\1.0.15.0\PSControl.exe`, `WinUsbWrapper.dll`, `PSHelp.chm`, …, i.e. the file names
the cabinet holds.

## 3. Extraction — and two ways to do it badly

**The right way:** 7-Zip transparently descends PE → embedded cabinet, so no carving at all:

```bash
7z l "Philips PrestigoSync 1.0 Installer.exe"        # it prints "Type = Cab" as a sub-stream
7z x -y -o/tmp/opencode/psx \
   "-x!Install/Icons.cab" "-x!*WdfCoInstaller*" "-x!*WinUSBCoInstaller*" "-x!*msxml*" \
   "Philips PrestigoSync 1.0 Installer.exe"
```

`-x!` = exclude, so the 123 MB icon archive and the Microsoft co-installers are skipped while
everything interesting is unpacked. 39 files, 178 MB out.

**Two mistakes I actually made, recorded so they are not repeated:**

* `7z x "-r!Install/1.0.15.0/*.dll"` → `Command Line Error: Too long switch`. 7-Zip's include
  syntax is `-r<glob>` but not with that quoting/`!` combination; excluding is simpler.
* `dd … bs=1 count=151918684` to carve the cab = one read() syscall per byte → 145 MB
  still unfinished after two minutes. Byte-wise `dd` is never the answer; if carving is
  needed, do it in Python with a buffered loop (or, better, let 7-Zip do it).
* Bonus mistake: `pkill -f "dd if=Philips"` inside a shell also matched that shell's own
  command line and killed it (exit 143). Never `pkill -f` a pattern that appears in your own
  command.

The inner layer mattered too: the outer cab contains `Install/Icons.cab`, which is *itself*
a cabinet with 10 164 files. One level of extraction is not enough — `7z l` the extracted
`.cab` again before deciding what the product ships.

## 4. Classify the binaries: native or .NET, and what kind of native

```bash
file *.dll *.exe                       # PE32, no "Mono/.NET" hint
grep -ac BSJB PSDeviceController.dll   # 0  -> no CLI metadata root
objdump -h PSDeviceController.dll      # sections: .text .rdata .data .rsrc .reloc
objdump -x PSDeviceController.dll | sed -n '/Characteristics/p'   # 0x2102 = DLL
objdump -x PSInternalLogic.dll | grep -A6 "Export Table"
```

Two decisive observations:

* No `BSJB` signature and no `_CorDllMain` ⇒ **native C++**, not managed code. (I first
  assumed .NET from the DLL names; the header said otherwise, and that changed the whole
  approach — there is no decompiler shortcut here, only strings and disassembly.)
* The export table is exactly `DllCanUnloadNow`, `DllGetClassObject`, `DllInstall`,
  `DllRegisterServer` ⇒ a **COM in-process server**. That is important: COM methods are not
  exported by name, they are vtable slots, so name-based tools (`nm`, dependency walkers)
  show nothing. The names have to come from the image's own strings and its type library.
* Imports answer the driver question instantly: `objdump -x WinUsbWrapper.dll` shows
  `WINUSB.DLL`, plus `ole32/OLEAUT32/Common.dll/KERNEL32` — the vendor app talks to the
  remote through **WinUSB in user space**, the same transport our `libusb` code uses.

## 5. Mining the strings (the part that produced the API names)

`strings` has to be run twice, because this code stores two different kinds of text:

```bash
# (a) ASCII: trace strings, PDB paths, RTTI, the COM self-registration script
strings -n 6 PSInternalLogic.dll | grep -oE "CPS[A-Za-z_]+::[A-Za-z_]+" | sed 's/.*:://' | sort -u

# (b) UTF-16LE: everything the C++/ATL code passes to the Windows API, and the type library
strings -el PSInternalLogic.dll | grep -Ei "upload|download|backup|restore|firmware|favorites"
```

Where each family comes from — knowing this is what makes the output interpretable:

| pattern | why it exists in the binary | what it gives |
|---|---|---|
| `CPSDeviceController::raw_UploadRawFavorites` | a `_com_error`/trace helper in ATL-generated wrappers keeps `__FUNCTION__`-style literals | **the COM method list** = the real API |
| `.\PSWinUsbWrapper.cpp`, `PSInternalLogic.cpp` | `__FILE__` in asserts | the source-file decomposition |
| `C:\BuildSystem\Projects\PrestigoSync1.0\Implementation\Sources\Build\Release\bin\WinUsbWrapper.pdb` | linker debug path | project name, layout, build config |
| `.?AVUpdateDownloader@@` | MSVC **RTTI** type descriptor | C++ class inventory (MFC/ATL classes, e.g. `CMFCRestoredTabInfo`) |
| `%APPID%`, `ProgID = s 'WinUsbWrapper.PSWinUsbWrapper.1'`, `ForceRemove {EF114DA5-…}` | the `DllRegisterServer` registry script in `.rsrc` | CLSID/ProgID, i.e. the COM object identity |

**The trap that produced a false "absent":** `strings -n 4 file | grep user_data.bin` finds
nothing, because `user_data.bin` is stored as UTF-16 (`u\0s\0e\0r\0…`). The same keyword must
be searched in both encodings. That is why §6 exists.

### Reconstructing a data structure from adjacency

The single most useful trick: string literals that belong together are stored together, in
source order, so *printing the neighbourhood of one hit* rebuilds the original table. The
`PSInternalLogic.dll` update-manifest vocabulary came out of one such window — the bytes
around `firmware.bin`:

```
psinternallogic.dll names.txt icons_db.xml device_library.bin user_data.bin firmware.bin
version url size info full_info_url depends_name depends_ver
```

which is exactly a schema: five payload objects and the fields describing them. That, plus
`Backup`/`BackupUserSettings`/`RestoreUserSettings` in the same module, is how the transfer
objects (`user_data.bin` = the owner's data) were identified.

```python
d = pathlib.Path("PSInternalLogic.dll").read_bytes()
pat = "firmware.bin".encode("utf-16-le")
i = d.find(pat)
seg = d[i-160:i+200].decode("utf-16-le", "ignore")
print(" ".join("".join(ch if 32 <= ord(ch) < 127 else " " for ch in seg).split()))
```

## 6. `reverse-engineering/tools/ps_scan.py` — the section-aware scanner

Because `strings` cannot report *which module and which PE section* a name came from, and
cannot see UTF-16, the checks above were consolidated into `reverse-engineering/tools/ps_scan.py`:

```bash
reverse-engineering/tools/ps_scan.py pe                       # bitness, sections, native-vs-managed
reverse-engineering/tools/ps_scan.py verbs                    # every CPS*:: method, grouped per module
reverse-engineering/tools/ps_scan.py find BackupUserSettings user_data.bin firmware.bin
reverse-engineering/tools/ps_scan.py block  firmware.bin --pre 200 --post 300     # rebuild the literal table
reverse-engineering/tools/ps_scan.py rtti                     # C++ class names
reverse-engineering/tools/ps_scan.py typelib [FILTER]         # dump the embedded type library, in order
```

It parses the COFF section table itself (no `pefile` on this host): `e_lfanew` at 0x3C, then
`NumberOfSections` at +6 and **`SizeOfOptionalHeader` at +20** — +16 is
`PointerToSymbolTable`/`NumberOfSymbols`, and reading it by mistake produced a section table
of garbage on the first attempt (`('\x0b\x01\t\x00\x00P\x01', …)`). Section attribution is
what proved the *kind* of evidence:

```
PSInternalLogic.dll   BackupUserSettings   0x04a9ae  .rdata   ASCII     <- trace/method name
PSInternalLogic.dll   user_data.bin        0x04b3d4  .rdata   UTF-16    <- runtime literal
PSSharedTypes.dll     BackupUserSettings   0x0112fc  .rsrc    ASCII     <- type library
```

`.rdata` names are ATL wrapper leftovers; `.rsrc` names are the **published interface**.

## 7. The jackpot: the embedded type library

`PSSharedTypes.dll` carries `PSSharedTypes 1.0 Type Library`
(`Created by MIDL version 7.00.0500 at Thu Feb 05 20:22:15 2009`) in its `.rsrc`. In a
compiled typelib the member names are stored as length-prefixed ANSI strings in declaration
order, so a plain printable-run dump reproduces the interface:

```bash
python3 - <<'PY'
import pathlib, re
d = pathlib.Path("PSSharedTypes.dll").read_bytes()
for m in re.finditer(rb"[\x20-\x7e]{4,}", d[0x11200:0x12700]):
    print(f"{0x11200+m.start():#x}  {m.group().decode().strip()}")
PY
```

Output (abridged — full listing in `docs/04-prestigosync-app.md`):

```
IPSDeviceController Interface
  method GetProtocolVersion   method GetProductId      method GetDeviceMode
  method GetFirmwareVersion   method GetFirmwareRegion method GetIrDbVersion
  method GetUserDataMemStatus method GetFirmwareMemStatus
  method GetFavouriteChannelMemStatus method GetIRDatabaseMemStatus
  method GetBatteryLevel      method GetIconDbVersion  …
  method DownloadUserData     method DownloadIconDb    method UploadFirmware
  method UploadUserData       method UploadIrDb        method UploadIconDb
  method UploadFavorites      method UploadIconData    method Cancel
  method DownloadRawChannelIcons method UploadRawFavorites method UploadRawIconDbIndex
```

That single dump answered three open questions at once (device API surface, firmware-version
query, and the direction convention — see `docs/04`). When the naming convention is unclear,
resolve it against *observed device behaviour*: `UploadRawFavorites` is the operation whose
stream we already captured flowing **device → PC**, therefore *upload = device to PC* and
*download = PC to device*.

## 8. The remaining plain-text sources

```bash
# driver binding: VID/PID, class, device-interface GUID, WinUSB service
sed -n '1,60p' Install/1.0.15.0/Setup/SRT9320.inf

# who signed it and when (Authenticode is a PKCS#7 blob in the PE)
openssl pkcs7 -inform DER -in '[5]DigitalSignature' -print_certs | openssl x509 -noout -subject -dates

# the MSI tables, when msitools is unavailable: 7-Zip can read OLE/MSI as a folder of streams
7z x -y -o/tmp/opencode/ps/streams PrestigoSync_1.0.15.0_EN.msi
ls /tmp/opencode/ps/streams          # !File, !Media, !_StringData, Binary.*, …
tr -c '[:print:]' '\n' < '!_StringData' | grep -Eio "https?://[^ ]{4,120}" | sort -u
```

Note the deliberate *negative* result recorded in `docs/03`: `!Media` is 24 bytes and the only
named cabinet is `YesIcons.cab` ⇒ that MSI has no payload. An empty table is evidence.

`PSHelp.chm` is an ITSF file, and 7-Zip unpacks its HTML directly — no `hh.exe`, no `chmlib`:

```bash
7z x -y -ochm Install/EN/PSHelp.chm
for p in recovering_prestigo.htm downloading_and_installing_updat.htm getting_urc_info.htm; do
  sed -e 's/<[^>]*>//g' -e 's/&nbsp;/ /g' "chm/html/$p" | grep -vE '^\s*$'
done
```

That is where the *semantics* came from — "if you disconnect while transferring, the remote
goes to recovery mode", "the icon set is sent as a single packed binary file", and "Help →
About this Prestigo shows the model number and firmware version" (which is the documentation
of the `GetProductId`/`GetFirmwareVersion` pair found in the typelib).

## 9. Decoding our own device captures the same way

The identity/version record was never hand-parsed from a terminal dump; it is reconstructed
from the saved evidence:

```bash
grep -raob "SRT9320" reverse-engineering/backup/2026-12-05/analysis/*.bin      # where is it?
.venv/bin/python - <<'PY'                                   # walk length-prefixed replies
import struct, pathlib
d = pathlib.Path("reverse-engineering/backup/2026-12-05/analysis/proto-zlploop-20261206-013303.bin").read_bytes()
i = 0
while i + 4 <= len(d):
    n = struct.unpack_from("<I", d, i)[0]
    if n == 0x40: print(d[i+4:i+4+n].hex(" ")); i += 4 + n
    else: i += 1
PY
```

(`reverse-engineering/backup/2026-12-05/logs/*.jsonl` records each transaction, but its `hexes` field holds only
the first 16 bytes per packet — full payloads live in the `analysis/*.bin` dumps. Knowing
which artefact holds the complete data matters before concluding "no records found".)

For determinism, the property a backup depends on, the commands were:

```bash
sha256sum reverse-engineering/backup/2026-12-05/raw/s1-00?.bin                       # distinct per window?
.venv/bin/python reverse-engineering/tools/stitch.py assemble --pattern 's1-00?.bin'  # overlaps / gaps
.venv/bin/python reverse-engineering/tools/dump_windows.py --windows 1 --start 101 …  # re-arm and compare prefix
```

### Measuring a period without knowing the format

The window files turned out to be arbitrary cuts, so the question became "does the stream
repeat, and how long is one lap?". Two encoding-free techniques did the job:

```python
# 1. landmark spacing: take 160 bytes of real content (not padding) and find it again
sig = p2[0x27e:0x27e+160]
[o for o in iter_offsets(p2, sig)]          # -> 0x27e, 0x333fe   => period = 0x33180

# 2. lag self-comparison, sampled (padding would bias a naive byte count, so check the
#    agreement *ratio* and look for a sharp peak)
for L in range(196000, 225000):
    agree = sum(1 for a, b in zip(p2[0x280::8], p2[0x280+L::8]) if a == b)
# -> 2500/2501 at L = 209280, the clear maximum
```

Then, to compare two sessions without assuming alignment, compare *content islands* (maximal
runs of non-`0xFF` separated by long gaps) instead of packets or offsets — padding length is
not evidence, data runs are. That is what revealed both the one 26-byte optional record and
the `UPC Box` record that disappeared between sessions (`docs/01-protocol.md` §7.1).

## 10. Rules of thumb that came out of this

1. **Hash and identify before analysing**, and treat a small installer as a possible stub.
2. **Never execute vendor code** here — no Windows VM was booted, nothing was run.
3. Ask *what kind of binary* this is (headers, exports) before choosing tools; the answer
   (COM/native) dictated the whole string/typelib strategy.
4. **Search every encoding** (`strings` and `strings -el`, or Python `utf-16-le`).
5. **Attribute before interpreting**: a name in `.rsrc` is an interface, in `.rdata` an
   implementation trace, next to its siblings a schema.
6. **Cross-check the binary against documentation and against device behaviour** before
   stating a conclusion — and state corrections when they happen (see below).
7. Record negative results (`!Media` empty, `firmware.bin` not in the package) — they define
   what is safe to attempt.

### Corrections made along the way

* `GetFirmwareRegion` / `GetFirmwareMemStatus` / `DownloadUserData` were first attributed to
  `PSInternalLogic.dll` from a keyword sweep across all modules at once. The section-aware
  `find` showed they live in the **type library of `PSSharedTypes.dll`**, and are *not*
  present in `PSInternalLogic.dll` at all. Aggregated `strings *.dll | grep` answers "which
  of these files mentions X?" but never "which implements X".
* `user_data.bin` looked absent to `strings | grep`; it is UTF-16.
* The claim "no fast mode exists" was weakened to "no *host-side* fast mode": the API has a
  PC→device push path (`WriteBulkData`, `UploadFirmware`/`DownloadFirmware`), which is a
  different direction and was never measured.
