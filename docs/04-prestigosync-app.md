# PrestigoSync 1.0.15.0 — what the real application reveals

Source: `reverse-engineering/resources/Philips PRESTIGO SRT9320/Philips PrestigoSync 1.0 Installer.exe`
(152 317 824 bytes, SHA-256 `80663d616ad56c2efef2d098b61aaebc15c16d35ae248574b22feba7c5d0983e`,
PE32 stub with an **embedded MSZip cabinet at 0x50f20**, 144.88 MiB, 39 files — this is the
complete release; the 3.4 MB MSI alone contained no payload).

Extracted with `7z x` into `/tmp/opencode/psx/`.

## 1. Modules and what each is responsible for

| module | size | role (from strings / typelib) |
|---|---:|---|
| `WinUsbWrapper.dll` | 131 KB | native COM `PSWinUsbWrapper Class`: `WinUsb_Initialize/QueryPipe/ReadPipe/WritePipe/AbortPipe/ResetPipe/SetPipePolicy`, `raw_WriteBulkData`, `SearchForTheSupportedDevice` |
| `PSDeviceController.dll` | 128 KB | device protocol: `GetAllInfo`, `GetProductId`, `GetIconDbVersion`, `GetIconBMPCount/Resolution`, `GetIconColorDepth`, `GetIconFormat`, `OverlappedInProgress`, **`UploadRawFavorites`**, **`UploadRawIconDb`**, **`UploadRawIconDbIndex`**, `UploadFile` |
| `PSInternalLogic.dll` | 387 KB | the whole sync/backup/restore/update logic (see §2) |
| `PSGUI.exe` / `PSControl.exe` / `PSDetectorLauncher.exe` | 2.2 MB / 92 KB / 456 KB | UI, broker, and the "plug-in and it starts" watcher (`HKCU\Run … /noshow`) |
| `IconDatabaseHandler.dll`, `PSIconPackager`, `icons.xml` + 10 164 icon files (`Icons.cab`, 123 MB) | | the channel-icon library, **built on the PC** and pushed to the remote |
| `Setup/SRT9320.inf` + `.cat` | | binds `USB\VID_0471&PID_2067` to **WinUSB**, class `PhilipsRemoteControls`, `DeviceInterfaceGUIDs = {a5dcbf10-6530-11d2-901f-00c04fb951ed}` (the *standard* USB device-interface GUID) |

**Consequence for our tooling:** the vendor app uses WinUSB on the generic USB device
interface — i.e. exactly the same transport as our libusb code. No vendor kernel driver, no
secret host-side speed trick.

## 2. The authoritative device API (recovered type library)

The interfaces are not guesswork: `PSSharedTypes.dll` carries its compiled type library
(`PSSharedTypes 1.0 Type Library`, *"Created by MIDL version 7.00.0500 at Thu Feb 05
20:22:15 2009"*) in `.rsrc`, and the member names are stored in declaration order. Dumped
with `reverse-engineering/tools/ps_scan.py typelib` (see `docs/05-static-analysis.md`):

| interface | members, in vtable order |
|---|---|
| `IPSCommunication` | `Connect`, `Disconnect`, `WriteData(pBuf, …)`, `ReadData(pBuf, …)`, `ResetPipe`, `WriteBulkData(…)` |
| **`IPSDeviceController`** | `GetProtocolVersion(nMajorVer,nMinorVer)`, `GetProductId(sProductId)`, `GetDeviceMode(nMode)`, **`GetFirmwareVersion(nVersion)`**, **`GetFirmwareRegion(nRegion)`**, `GetIrDbVersion`, **`GetUserDataMemStatus(nUsed,nTotal)`**, **`GetFirmwareMemStatus`**, `GetFavouriteChannelMemStatus`, `GetIRDatabaseMemStatus`, `GetBatteryLevel`, `GetIconDbVersion`, `GetIconColorDepth`, `GetIconFormat`, `GetIconBMPCount`, `GetIconBMPResolution`, `DownloadUserData`, `DownloadIconDb`, **`UploadFirmware`**, `UploadUserData`, `UploadIrDb`, `UploadIconDb`, `UploadFavorites`, `UploadIconData`, `Cancel`, `SetDevicePath`, `OverlappedInProgress`, `Shutdown`, `DownloadRawChannelIcons`, `InvalidateCache`, `UploadRawFavorites`, `UploadRawIconDb`, `UploadRawIconDbIndex`, `CancelTransfer` |
| `IPSInternalLogic` | `DeviceConnected`, `DeviceDisconnected`, `MultipleDeviceConnected`, `Quit`, `ShowGUI`, `CanLogoffNow` |
| `IPSGUI` | `Show`, `ShowSyncMessage`, `SetIcons`, `SetIconMemory`, **`SetFirmwareVersion`**, `SetDeviceModel`, `ShowMessageWithProgress`, `ShowUpdates`, `AddIcon`, `LockLogoff`, … |
| `IPSInternalLogicEvents` | `GUIQuit`, `Sync`, `IconAdded/Removed`, `SwitchAutomaticUpdates`, `UpdateNow`, `ImportIcon`, `Rename/DeleteImportedIcon`, **`BackupUserSettings`**, **`RestoreUserSettings`**, **`DownloadFirmware`**, `DownloadIrDb`, `DownloadChannelIcons`, `CancelDlg`, `OKDlg` |
| `IPSDeviceEvents` | `TransferProgress`, `DownloadComplete`, `UploadComplete(nBytesUploaded)`, `CommunicationError`, `CanShutdownNow` |

**Direction convention — settled, and it matters.** `UploadRawFavorites` is the operation
whose stream we already captured flowing **device → PC**, therefore:

* `Upload…` = **device → PC (read)**, `Download…` = **PC → device (write)**.
* So `UploadUserData`/`UploadFavorites` = read the owner's configuration (that is our 204 KiB
  cycle), and **`UploadFirmware` = read the firmware out of the remote** — an official,
  vendor-supported read of the code area. `DownloadFirmware` + `SendFirmware` is the write
  direction (the update path).
* `GetFirmwareRegion` implies the flash is addressed as **regions selected by number**, which
  explains why no address field was ever found in the 16-byte frame: you pick a region, not an
  address. `GetUserDataMemStatus`/`GetFirmwareMemStatus`/`GetIRDatabaseMemStatus`
  (`nUsed`,`nTotal`) imply the device reports the size of each area — exactly the numbers the
  dump plan needs, and consistent with the size-like fields in the identity report
  (`docs/01-protocol.md` §8).

Module attribution (verified with `reverse-engineering/tools/ps_scan.py find`, which reports section and
encoding — `docs/05` §6): the interface lives in `PSSharedTypes.dll` `.rsrc`; the
implementations and runtime literals in `PSInternalLogic.dll` `.rdata`
(`BackupUserSettings`, `RestoreUserSettings`, `SendFirmware`, `RecoverDevice`,
`device_library.bin`, `user_data.bin`, `firmware.bin`); the wire calls in
`PSDeviceController.dll` (`GetAllInfo`, `GetIconInfo`, `UploadFile`,
`raw_UploadRawFavorites/IconDb/IconDbIndex`); the pipes in `WinUsbWrapper.dll`
(`raw_WriteBulkData`, `SearchForTheSupportedDevice`).

Application-level operations (`PSInternalLogic.dll`, `.rdata` trace names):

* **backup:** `BackupUserSettings`, `Sync`, `UploadFavorites`, `UploadIconDb`, `ParseFavorites`,
  `ReadDataFile`, `RecoverDevice`
* **restore/update:** `RestoreUserSettings`, `SendFirmware` ("Sending firmware…"),
  `DownloadIconDb`, `DownloadIrDb`, `DownloadRawChannelIcons`, `InstallUpdates`,
  `CreateUpdatesXml`, `SetGUIIcons`, `SaveUpdateTime`
* progress/error events: `OnDownloadProgress`, `OnTransferProgress`, `OnDownloadError`,
  `OnTransferError`

and the update package vocabulary (UTF-16 string block):

```
names.txt  icons_db.xml  device_library.bin  user_data.bin  firmware.bin
version  url  size  info  full_info_url  depends_name  depends_ver
ChannelIcons   DeviceLibrary   Firmware          (VIF / VersionInfoUrl / AutomaticUpdates)
```

So the flash content is organised as four objects, and the one that holds *the owner's data*
is **`user_data.bin`** — backed up by `BackupUserSettings` (`UploadUserData`) and written back
by `RestoreUserSettings` (`DownloadUserData`). Our capture — one 209 280-byte lap of the
cyclic stream, favourites and device-name records, mostly empty slots — matches that object,
not the 8 MB chip (see `docs/01-protocol.md` §7 for the measurement).

## 3. Recovery — the manufacturer's own safety net

`PSHelp.chm` → `recovering_prestigo.htm`:

> "If you disconnect your remote control from the PC while PrestigoSync is transferring data
> (for example during synchronization after pressing Sync or during firmware upgrade), then
> your remote control goes to the recovery mode. PrestigoSync can detect this situation and
> during initial synchronization the following message will be shown … *Channel icon library
> is corrupted* … After you press **Repair** … *Recovering your remote control* …"

and `synchronizing_channel_icons.htm`:

> "An updated set of channel icons is sent to the remote control **as a single packed binary
> file**. If you cancel a synchronization process and disconnect the remote … the remote
> control will go into recovery mode."

**But** the firmware object is *downloaded* from the Philips update server (`firmware.bin` is
referenced by URL/size/version metadata, not present in this installer — the inner
`Icons.cab` holds only icons + `icons.xml`). Since that server is long gone:

* a **channel-icon-library** corruption is repairable locally (the whole library ships in
  `Icons.cab` and is rebuilt by `PSIconPackager`);
* a **firmware** corruption is *not* repairable — there is no `firmware.bin` anywhere we have,
  and the M30800SAGP is ROM-less, so everything lives in that one flash chip.

## 4. Answers

**A firmware read is an official operation.** `IPSDeviceController` has `UploadFirmware`
(direction: device → PC, see §2) next to `GetFirmwareRegion` and `GetFirmwareMemStatus`. That
changes the risk calculus for the whole project: a *backup of the code area* is something the
vendor protocol was designed to do, not something we have to invent — and having read it out
and verified it, writing (`DownloadFirmware`) would no longer be a one-way door. What is still
missing is the opcode/argument encoding, since our survey only tried frame byte 0x00–0x10.

**Read speed.** ~~The 63.9 B/s ceiling is the firmware's own main-loop pacing~~ —
**corrected 2026-12-09**: the remote delivers **61,800 B/s** (the full-speed bulk ceiling) as soon
as the host drains the data endpoint instead of blocking a second at a time on the report endpoint
in between; see 01-protocol.md §6.1, which has the three polling patterns side by side. The single
"burst" that was taken for evidence of an 8 KB endpoint-RAM limit was an ordinary fast stretch of
the same stream. PrestigoSync used the same WinUSB pipes and nothing in them limits the rate -
which means a `UploadFirmware`, once its opcode is known, is a matter of minutes, not days.

**Restore.** Mechanism now known: `RestoreUserSettings` sends a `user_data.bin` object back to
the device (and `RecoverDevice` handles the corrupted state). Two viable routes:

1. **Use the vendor software** (recommended, lowest risk): install PrestigoSync from this very
   installer in a Windows XP SP2 / Vista guest (this host has `/dev/kvm`, qemu, virsh), attach
   the remote with USB passthrough, and let it do `BackupUserSettings` — and, if ever needed,
   `RestoreUserSettings`/Repair. Sniffing the session on the host with `usbmon` also gives us
   the byte-exact protocol for `user_data.bin` and the firmware update.
2. **Reimplement `RestoreUserSettings` ourselves** once a captured session shows the framing.
   Only ever after (a) two identical reads of the object, (b) a stored hash, (c) the device
   powered from its own 5 V/2 A supply.

The installer gate `(VersionNT=501 AND SP≥2) OR (VersionNT=600 …)` is only a launch condition
of the MSI/`setup.exe`; a guest of XP SP2 or Vista satisfies it, and the payload can also be
extracted without installing (we already did that).

## 5. Open items for the device (when the export pass is done)

1. Ask the device for the other objects: the API names imply more record selectors than the
   0x00–0x10 we surveyed (`UploadRawIconDb`, `UploadRawIconDbIndex`,
   `GetFirmwareRegion`, `GetFirmwareMemStatus`) — worth a patient survey again, now with the
   knowledge that the frame's first byte selects an *operation*, and that the answer can be
   interrupt-record *or* bulk stream.
2. Verify our capture is self-consistent as `user_data.bin` (header/CRC) — done for
   *repeatability* (one lap of 209 280 B reproduces itself with a single 26-byte optional
   slot differing), still open for an internal checksum.
3. Compare the object against the region layout implied by the identity record
   (`AE 61 1E 00` = 1 991 086 — plausibly a library capacity, see `docs/01-protocol.md` §8).
4. **Look for the `UploadFirmware` / `GetFirmwareRegion` opcodes.** The interface proves the
   device can hand over its firmware and reports a region number, so the read path to the rest
   of the flash exists in the protocol; our survey only walked frame byte 0x00–0x10 with one
   fixed recipe. The code space is larger and `GetFirmwareRegion` suggests the region number is
   an *argument*, which the unused bytes of the 16-byte frame could carry.
5. Find the frame builder in `PSDeviceController.dll` (which operation writes which 16 bytes)
   — static work, no device risk; `objdump -d` plus the `raw_…` trace strings to anchor.
