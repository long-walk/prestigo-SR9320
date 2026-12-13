# PrestigoSync 1.0.15.0 — analysis of the installer the owner supplied

Artifact: `reverse-engineering/resources/Philips PRESTIGO SRT9320/PrestigoSync_1.0.15.0_EN.msi`
* 3 451 904 bytes, SHA-256 `11af736e6bc6844f67ca28d55ac336f8c771ef8b3b6f814bc9dcdc3baace2622`
* OLE/MSI, "PrestigoSync setup", Author *Philips*, built with **InstallShield 12 Professional**,
  time-stamped 2009-02-05 (VeriSign TSA), template `Intel;1033`.
* Extracted with 7-Zip into `/tmp/opencode/ps/streams` (61 streams = MSI tables).

## 1. What the installer contains

| kind | contents |
|---|---|
| UI/bitmaps | `Binary.NewBinary2/4/5/6`, `DefBannerBitmap` (BMPs), `Icon.*` |
| InstallShield support | `Binary.ISSELFREG.DLL`, `Binary.MSVBDPCADLL`, `InteriorBin1` |
| media | **only `YesIcons.cab`** |
| string pool | `!_StringData` 863 KB of ASCII → the whole file/registry/dialog inventory |

**The application payload is not inside this MSI.** `!Media` is a 24-byte stub and the only
cabinet named anywhere is `YesIcons.cab`, so the program files live on the CD *next to* the
MSI (InstallShield release folder / external cabinet). This copy is therefore incomplete.

## 2. The application, as reconstructed from the File/Registry/Shortcut tables

| file | role |
|---|---|
| `PSControl.exe` | main application (the thing that talks to the remote) |
| `PSGUI.exe` | user interface |
| `PSDetectorLauncher.exe` | started at logon: `HK…\CurrentVersion\Run = "…\PSDetectorLauncher.exe" /noshow` → waits for the USB device and auto-launches the UI ("connect and the program opens") |
| `PSService` | Windows service, custom actions `PSService.run` / `PSService.uninstall` |
| `PSHelp.chm` | **the PrestigoSync user guide** (not part of the public Philips docs!) |
| `SRT9320_Manual.pdf` | the remote's manual |
| `winusbcoinstaller.dll`, `wdfcoinstaller01005.dll` | **WinUSB + WDF co-installers** |

Registry: `HKLM\SOFTWARE\Philips\PrestigoSync\1.0`, `…\1.0\ChannelIconDb` with
`ChannelIconDbVersion`, a `VersionInfoUrl` property (this build ships the placeholder value
`http://fakeVersionInfoUrl`, so no update-server URL is embedded here), and a `LOGLEVEL` value.

## 3. Answers to the two questions that were asked

### "Can the read be made faster?"

* Because the device is bound to **WinUSB**, PrestigoSync does exactly what our `libusb`
  code does: user-space bulk/interrupt transfers, no vendor kernel driver.
* ~~The measured ceiling (one 64-byte packet per second ≈ 63.9 B/s) is imposed by the remote's
  firmware~~ — **wrong, corrected 2026-12-09.** That figure was the reader blocking a whole second
  on the report endpoint between data packets; a bulk packet is only delivered while a transfer is
  outstanding, so the host was asking for data once per second. Draining the data endpoint instead
  gives **61,800 B/s** (01-protocol.md §6.1), and the whole export takes 9 s. Nothing had to be
  discovered in `PSControl.exe` for that: the speed was always there, and it was a host property.
* What that also means for the remaining question: a `UploadFirmware` of several megabytes is not
  the multi-day affair the 63.9 B/s figure implied (8 MiB in ~2.5 minutes at this rate) - only its
  opcode is missing, not its bandwidth.

### "How do I restore data?" (i.e. write back)

Honest engineering assessment — **do not attempt this yet**:

* The M30800SAGP is **ROM-less**: *all* code, the IR library and the user configuration live
  in that single 8 MB flash. A half-written or wrong image = a dead remote, and there is no
  public firmware to re-flash, so there is no recovery path.
* The flash's `VPP/WP` pin may float (datasheet allows it) → **no hardware write protect**; a
  mistaken command cannot be stopped by the chip.
* A restore therefore needs three things first: (1) a verified complete image, (2) the exact
  official write sequence (erase/command framing from `PSControl.exe`, or a capture of a real
  update), (3) a chip-level fallback (TSOP48 dump) in case the write is interrupted.
* Good news for feasibility: the transfer we *can* trigger is a well-defined **deterministic
  cyclic export** — later measured as one 209 280-byte lap that reproduces itself byte for byte
  (`docs/01-protocol.md` §7; an earlier version of this note called it "200 576 bytes in fixed
  26 624-byte blocks", which was an artefact of the dumper's own window timers). A repeatable
  structure like that is exactly what a "download/restore" counterpart would use.

> **Status: superseded.** The payload was found afterwards — it is appended to
> `Philips PrestigoSync 1.0 Installer.exe` as a 145 MiB cabinet. See
> `docs/04-prestigosync-app.md` for the application itself and
> `docs/05-static-analysis.md` for the method.

## 4. The XP/Vista requirement

`!_VsdLaunchCondition` carries:

```
(VersionNT=501 AND ServicePackLevel>=2) OR (VersionNT=600 AND WindowsBuild=6000)
  OR (VersionNT=600 AND ServicePackLevel>=1)
```

i.e. XP SP2 or Vista — an *installer* gate, not a property of the app. Two ways around it,
both requiring the payload: extract the files with an administrative install
(`msiexec /a PrestigoSync.msi TARGETDIR=…`, which does not evaluate launch conditions) or run
the installer inside a Windows XP/Vista guest (this machine has `/dev/kvm`, qemu and virsh, so
USB passthrough plus a host-side `usbmon` capture is possible — that would record the genuine
protocol, including any fast read and the whole update/restore sequence).

## 5. What is still wanted (highest value first)

1. **The rest of the CD** — every file/folder next to the MSI, especially any `*.cab`/`*.hdr`,
   `setup.ini`, `setup.iss`, `ISSetupFiles/`, `payload/` (or an ISO of the disc).
2. **or** the installed program directory from the Windows machine (usually
   `C:\Program Files\Philips\PrestigoSync\`): `PSControl.exe`, `PSGUI.exe`,
   `PSDetectorLauncher.exe`, `PSService.*`, all `*.dll`, plus `PSHelp.chm`.
3. `PSHelp.chm` on its own is already valuable: it is the only documentation of what
   PrestigoSync stores/synchronises and whether a backup/restore function exists.
