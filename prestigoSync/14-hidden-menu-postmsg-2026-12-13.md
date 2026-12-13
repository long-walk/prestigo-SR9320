# 14 — The hidden menu path, and the tool that fires it

Written 2026-12-13. This is the entry point for **Phase 1 of the user-data write
investigation**: putting the vendor's own *Backup / Restore user settings* code path on the
wire, for the first time, so that the write direction stops being a hypothesis. The reader
stays read-only; nothing here changes that (see §C). **Run 2026-12-13, result in docs/15:
§F's first row happened — type 2 = user data, image = the raw region-0 file.**

> **Software versions:** the hidden Backup/Restore commands were verified in **PrestigoSync
> 1.0.15.0**, the owner's build (the binaries 09 reads). They are part of the whole 1.0.x line —
> cut from the UI from version 1.0 onward by clearing their enable flag while leaving the code
> in (09 §2) — so they should be present in any 1.0.x, including 1.0.18.0, the version most
> often seen in the wild (not analysed).

---

## A. The two commands, and why they are invisible

PrestigoSync's main window has a **Remote control** menu (MENU resource 128 in
`Resources.dll`) with five items that are permanently greyed out in the shipped 1.0:

| command id | menu text | handler | what the handler does |
|---|---|---|---|
| `40007` (`0x9c47`) | &Backup user settings | `0x0040e920` | file **save** dialog (`Binary files\|*.bin\|All files\|*.*\|`, default extension `bin`) → `CPSInternalLogic::BackupUserSettings` |
| `40008` (`0x9c48`) | &Restore user settings | `0x00eaf0` | file **open** dialog (same filter) → `CPSInternalLogic::RestoreUserSettings` |

The greying is **UI-only** and fully documented in docs/09 §2: MFC asks the view object's
byte at `+0xFD` whether to enable these items, and *no code in PSGUI.exe ever writes that
byte* (exactly two references in the whole `.text`, both reads). The `ON_COMMAND` handlers do **not** re-check the byte — so posting `WM_COMMAND`
(`0x0111`) with `wParam` = the command id straight at the main window runs the real code,
file dialog included. There is no switch, registry key or setting that turns the items on;
posting the message is the only way in, which is why the menu looks dead to a human.

What the file would contain is strongly suggested but **not yet proven**: `RestoreUserSettings`
checks the file size against the user-memory total the *device itself* reports, and
`BackupUserSettings`' dialog has no header logic — so the file is very likely plain region 0,
**262,144 bytes**, exactly the shape of `--region 0 --out FILE` from this project (docs/04
§2 names the pair `user_data.bin` ↔ `BackupUserSettings`/`RestoreUserSettings`). Whether
the handlers actually reach the device is the open question — neither function calls through
the controller's vtable, and no type-1/2/3 download dispatch exists in the shipped engine
(docs/09 §3). That is what the capture in §E will settle.

## B. Why a tiny exe, and not PowerShell or VBScript

The experiment runs in the **Windows XP** guest (the VM "Windows XP (with Programs, update
broken)" from docs/08 — the same one the reference capture was taken in). On XP:

* **PowerShell never existed.** It was never part of the OS; the optional installs (1.0 in
  2006, 2.0 in 2009) are impractical today, and 2.0 additionally needs .NET 3.5 SP1.
* **cmd cannot post window messages**, and XP's native scripting (VBScript/HTA via
  `cscript`) cannot call `user32!PostMessageW` — there is no `Declare` outside VB6/VBA.
  `SendKeys` is no help: the menu items are disabled, so no key path reaches them.
* **The COM route is premature.** `IPSDeviceController` does expose
  `DownloadUserData`/`UploadUserData` (docs/04 §2), but only `WinUsbWrapper` has a confirmed
  ProgID, and calling the controller directly would skip the file dialog and the
  image-building that the hidden handlers do — and *that* is exactly what we want on the
  wire. Calling COM methods ourselves means constructing the image bytes, which is the
  unknown Phase 1 exists to resolve.

So the tool is **`postmsg.c`** (this directory): ~70 lines of C that enumerate windows, find the one
whose title contains "PrestigoSync", and post one `WM_COMMAND`. Statically linked, no
runtime dependencies, no .NET, no PowerShell.

## C. What the tool does — and what it can never do

`postmsg.exe <cmdid>`:

1. `EnumWindows` → keeps every **visible** window whose title contains `PrestigoSync`
   (substring match, so the document suffix in the title bar does not matter) and prints them;
2. posts `WM_COMMAND` with `wParam = <cmdid>`, `lParam = 0` to the first match;
3. prints whether the post succeeded.

It **never opens the USB device**. It cannot talk to the remote, cannot send operation
`0x02`, and is not part of the reader — the ban on the download operation stays exactly
where it is (docs/06 §D, enforced in `philips_prestigo_srt9320.py` and
`tools/test_reader_timing.py`). All device contact in this experiment comes from PrestigoSync
itself, i.e. from the vendor's own code.

## D. Building it

On this Fedora machine the 64-bit cross-compiler (`mingw64-gcc`) alone is **not enough**:
`-m32` fails with "cannot find -lmingw32" because the 32-bit libraries live in a separate
package. Install the 32-bit toolchain once:

```bash
dnf5 install mingw32-gcc
```

Then build (32-bit — the universal XP target: it also runs on XP x64 and on every later
Windows through WOW64; a 64-bit exe only runs on 64-bit systems):

```bash
i686-w64-mingw32-gcc -O2 -static -o postmsg.exe postmsg.c     # or simply: make
```

Verified facts about the shipped `postmsg.exe` (built 2026-12-13 with
`mingw32-gcc`, checked with objdump and a PE-header parse):

* machine `0x014c` (i386, PE32) — runs on any XP, and on every later Windows via WOW64;
* the PE header carries **subsystem version 4.00** — older than XP's 5.01, no patching needed;
* the only imported DLLs are **KERNEL32.dll, msvcrt.dll, USER32.dll** — all present on XP;
* `-static` removes every other dependency (277 KB, no runtime files to copy).

(The 64-bit test build with mingw64-gcc 16.2.1 stamps 5.02 and the same three imports.)

A 64-bit build (`x86_64-w64-mingw32-gcc`, `postmsg64.exe`) is only worth making if the VM
turns out to be XP x64 — and even then the 32-bit exe works. The VM's architecture is not
recorded anywhere: `SRT9320.inf` carries both `NTx86` and `NTamd64` sections, so it proves
nothing either way.

## E. The experiment, in the XP guest

Preconditions: the **test device** (the old-data-set remote — never the main Secound remote;
its capture `prestigo-backup-Secound_Device/` is the rollback point, and a file written from
it is the thing to upload later), PrestigoSync installed and starting, the USB capture
mechanism from docs/08 / `resources/pcap/philips-redme.txt`:

```
VBoxManage controlvm "Windows XP (with Programs, update broken)" usbattach <uuid> --capturefile "<out>.pcap"
```

Steps, in order:

1. Copy `postmsg.exe` into the guest (shared folder), start PrestigoSync, plug in the test
   device, start the capture.
2. `postmsg.exe 40007` — the **Backup** handler runs, a save dialog appears. Save the file.
3. Check it: is it **262,144 bytes**? Compare with a fresh region 0 from this project
   (`fc /b A B` on XP, or hash both sides). This answers "does the hidden path reach the
   device at all?" — zero risk either way, it is a read.
4. **Only if step 3 produced a real file:** `postmsg.exe 40008` — the **Restore** handler
   runs, an open dialog appears. Pick **the file from step 3**. An identical-content restore
   is a net-zero change if it works.
5. Stop the capture. Bring back: the capture file, both `.bin` files, and the postmsg
   console output (it lists the windows it found and confirms the post).

## F. Reading the result

| what the capture shows | meaning | next step |
|---|---|---|
| a `02 <len> <type>` frame on EP1 with `type` ∈ {1, 2, 3}, then a bulk stream on EP2 OUT | **jackpot** — the first capture of a user-data write: type number, image layout, pacing | Phase 2: implement `--upload-user-data` on facts (docs/06 §B.5 step 3 is then satisfied) |
| a real 262,144-byte file, but no new USB traffic | the backup came from cache or another path | still compare the file with region 0 byte-for-byte; the restore step may then produce the traffic |
| error dialog, or silence from both handlers | the shipped code path is fully cut — docs/09 §3's suspicion confirmed | stop here, cheaply; the test device is untouched |

## G. Safety notes

* **Test device only.** The main remote is not part of this experiment until a round trip
  has been proven on the test device and decoded.
* This is the *vendor's own* write path — but the image format for types 1–3 has never been
  seen (only type 4, the channel-icon set, was captured: docs/08 §5). The capture is the
  point; do not "help" it with hand-built frames.
* If anything strands the device during a later write: battery out for 10 s (docs/01 §6.3 —
  unplugging USB alone does not reset it). Never kill a transfer mid-stream (docs/06).
