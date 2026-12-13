# 9 — The vendor's own binaries

The installed PrestigoSync program, read as data. Everything here came from the files extracted
from `PSSetup.msi` and kept in `reverse-engineering/resources/prestigosync/`; nothing needed to be run, and nothing in
this directory was modified. `docs/03-prestigosync-msi.md` covers the installer, `docs/04` the
application as installed, `docs/05` the strings-only pass; this file is the structured reading of
the code, which is what finally answered the two questions the capture left open: **which regions
exist**, and **why three menu items are greyed out**.

## 1. The modules, and how to read them

| file | what it is | worth reading |
|---|---|---|
| `PSGUI.exe` | the MFC application: menus, dialogs, the document | the message maps (§2) |
| `PSInternalLogic.dll` | the sync engine: what to read, in what order, and what to do with it | the trace strings (§3) |
| `PSDeviceController.dll` | the protocol: every frame is assembled here | the frames and the region table (§4) |
| `WinUsbWrapper.dll` | the WinUSB pipes: frame, then trigger, then length-prefixed blocks | `WriteData` / `ReadData` / `ResetPipe` |
| `PSSharedTypes.dll` | the type library of all three COM servers | the API (§5) |
| `Resources.dll` | the menus and dialogs, one file per language | the menu ids (§2) |
| `IconDatabaseHandler.dll` | the icon DB: a BMP in, the remote's own encoding out | how a 12-byte index entry is built |
| `PSRegister.dll` | the registration dialog and its check | nothing: no gate is wired to it |

The tools that produced this file, in the order they are useful:

```
.venv/bin/python reverse-engineering/tools/ps_res.py  Resources.dll --kinds      # what is in a PE's resources
.venv/bin/python reverse-engineering/tools/ps_menu.py items                      # menu id, state and text of every item
.venv/bin/python reverse-engineering/tools/ps_menu.py map                        # id -> ON_COMMAND and ON_UPDATE handlers
.venv/bin/python reverse-engineering/tools/ps_menu.py gate 0x9c47                # why one item is greyed out
.venv/bin/python reverse-engineering/tools/ps_tlb.py  PSDeviceController.dll     # the COM API, in vtable order
.venv/bin/python reverse-engineering/tools/ps_slots.py PSDeviceController.dll    # the same, named from the code
.venv/bin/python reverse-engineering/tools/ps_dis.py  PSDeviceController.dll --grep UploadFile --code 60
.venv/bin/python reverse-engineering/tools/ps_field.py PSGUI.exe --offset 0xfd    # every read or write of one member
.venv/bin/python reverse-engineering/tools/ps_frame.py PSDeviceController.dll 0x10004500 0x10004590   # which byte of a
                                                              # record a stack-frame getter reads
```

`PSInternalLogic.dll`, `PSDeviceController.dll` and `PSGUI.exe` are in-process COM servers and were
built with debug information (their PDB paths are in the files:
`C:\BuildSystem\Projects\PrestigoSync1.0\…\bin\*.pdb`), so each function begins by constructing a
trace point from **its own name**. That single fact turns the whole program into readable code:
find the string, find the `push imm32` that references it, and you have the function; the vtables
in `.rdata` then name every slot of every interface (`reverse-engineering/tools/ps_slots.py`).

## 2. Why "Backup user settings" is greyed out, and why nothing can enable it

The five items are real, and their handlers are real. From `Resources.dll`'s MENU resources and
`PSGUI.exe`'s MFC message maps:

| id | menu text | `ON_COMMAND` handler | state in the resource |
|---|---|---|---|
| 40007 `0x9c47` | &Backup user settings | `0x0040e920` | 0 = enabled |
| 40008 `0x9c48` | &Restore user settings | `0x0040eaf0` | 0 = enabled |
| 40009 `0x9c49` | Download &firmware | `0x0040ebf0` | 0 = enabled |
| 40010 `0x9c4a` | Download devices &library | `0x0040ecf0` | 0 = enabled |
| 40011 `0x9c4b` | Download &channel library | `0x0040edf0` | 0 = enabled |

So the resource does not disable them. The greying is done at run time, and all five share one
update handler, `0x0040e2b0`, which is seven instructions long and one line of C++:

```
mov     eax, ecx                     ; this = the view object
mov     ecx, [esp+4]                 ; pCmdUI
movzx   eax, byte ptr [eax+0xFD]     ; one member
mov     edx, [ecx]                   ; CCmdUI::vtable
mov     edx, [edx]                   ; -> Enable(BOOL)
mov     [esp+4], eax
jmp     edx                          ; pCmdUI->Enable(this->byte_at_FD)
```

MFC calls that before every menu is shown. The items are therefore enabled if and only if the byte
at offset `0xFD` of the view object is non-zero - and **no code in `PSGUI.exe` ever writes that
byte**. `reverse-engineering/tools/ps_field.py` finds exactly two references to `[reg+0xFD]` in the whole `.text`
section, both of them `movzx` reads inside update handlers; the neighbouring members that the other
items are gated on are written (`0xF4` is written by the handler of "Check automatically", `0x11C`
by four places in the document code), so this is not a limitation of the method.

That is the answer to "is there a hidden option": there is no switch, no registry key, no
registration state and no setting in the application that turns these items on. The gate is a member
of the view object that the shipped build leaves at zero and never writes - the features were cut
from version 1.0 by clearing their enable flag while leaving their code in. And nothing in the
*device* is involved: the byte is not a field of the self-description, not a device capability and
not a response to a command, so "my remote does not support the user-settings backup" is not what the
greyed item means. (What `BackupUserSettings` itself then does at run time is a separate and still
unanswered question - see §3.)

Two things follow, and they are the reason this was worth the effort:

* **The functions still work.** `0x40e920` creates a file dialog with the filter
  `Binary files|*.bin|All files|*.*|` and the default extension `bin`, and then calls
  `CPSInternalLogic::BackupUserSettings`; `0x40eaf0` opens a `.bin` and calls
  `RestoreUserSettings`. Nothing on that path checks the greyed state, so posting the command
  message straight to the window (any debugger, Spy++, or three lines of P/Invoke, no patching)
  runs the real code. This has not been tried on hardware: it is the obvious next experiment, and
  it should be captured with the same setup as docs/08.
* **What it would write is known even though the read it issues is not.** The restore path proves the
  file must be the user-data region (its size is checked against the device's user memory, §3), and
  this program reads that region already - region 0, 262,144 bytes (§4). What could not be traced is
  the exact call chain from `BackupUserSettings` to the controller: the read it eventually performs
  is made through a helper, and the static call graph does not resolve it.

## 3. The sync engine's own vocabulary

`PSInternalLogic.dll` names every operation it implements, and the names are the best map of the
program's intentions available:

```
CPSInternalLogic::BackupUserSettings      CPSInternalLogic::SendFirmware
CPSInternalLogic::RestoreUserSettings     CPSInternalLogic::RecoverDevice
CPSInternalLogic::UploadFavorites         CPSInternalLogic::ShowRecoveryMessage
CPSInternalLogic::UploadIconDb            CPSInternalLogic::DownloadIconDb
CPSInternalLogic::DownloadIrDb            CPSInternalLogic::DownloadRawChannelIcons
CPSInternalLogic::OnDownloadProgress      CPSInternalLogic::OnDownloadError
```

Reading the call sites gives the shape of the two features the menu cannot reach:

* `BackupUserSettings` (`0x10015e30`) builds a file name, sets a security descriptor from the literal
  `":(A;OICI;GA;;;WD)"` (which grants Everyone full access - a backup nobody can open afterwards is
  worse than none), calls `CreateFileW`, and on failure reports *"The file specified for backing up
  user settings cannot be created"*. The bytes it writes arrive as a `SAFEARRAY`
  (`SafeArrayGetLBound` / `SafeArrayGetUBound` are used in the same function) and go out through
  plain `WriteFile`; if anything fails, `DeleteFileW` removes the half-written file. **The backup is
  one block of bytes, raw: no header, no length, no checksum** - which is exactly the shape of the
  region files this program writes with `--region N --out FILE`.
* `RestoreUserSettings` is its mirror image and is more informative, because its error strings name
  the checks: *"Cannot open file with user settings"*, *"The size of the specified file is zero"*,
  and *"The specified file is larger than available user settings memory"*. So a restore file is
  accepted purely on its size against the user-memory total the device reported - which is the
  number this program reads in the self-description (docs/01 §9), and is the strongest evidence that
  the file's content is the user-data region.
* `RecoverDevice` (`0x10018bc0`) and `SendFirmware` (`0x1001cb00`) are the two download paths;
  `DownloadIrDb` and `DownloadRawChannelIcons` both call the controller's type-4 download, which is
  the data set the capture contains (§4, docs/08 §5).
* **What the backup reads is not established, and that is worth saying out loud.** Neither
  `BackupUserSettings` nor `RestoreUserSettings` contains a call through the controller's vtable, and
  a scan of the whole `.text` of `PSInternalLogic.dll` for any dispatch through the slots that build
  the reads of regions 0, 1 and 5 or the downloads of types 1, 2 and 3 returns **zero** hits (§4).
  The function goes to a helper that the static call graph does not resolve. So the case that the
  backup file is the user-data region rests on the restore path's size check and on the error
  strings, not on a traced command - which is why §2 no longer claims the command is one this
  program sends.
* Everything is wrapped in the progress dialog (`OnDownloadProgress`, `OnDownloadError`) and both
  directions are cancellable (`CancelDlg`, and the controller's `CancelTransfer`).

## 4. The protocol, as the vendor's code builds it

`PSDeviceController.dll` assembles every frame on the stack and hands it to one of two functions,
`UploadFile` (read, `0x100074a0`) and `DownloadFile` (write, `0x100070a0`), both of which check
their argument before they touch USB:

```
UploadFile(out, command, len):   command 2..64 bytes (`lea ecx,[len-2]; cmp ecx,0x3e; ja fail`)
                                 and command[0] must be 3 (`cmp byte ptr [command], 3`)
                                 → memset a 64-byte frame, copy the command in at byte 0, write it
                                 → read the report and check that *its* first byte is 3, or fail
                                   with E_FAIL and remember it as the last error (this+0x34)
                                 → the block is returned as a SAFEARRAY

DownloadFile(out, data, type):   builds a frame starting with 2, then the length and the type word,
                                 then streams the caller's SAFEARRAY as the capture shows it
```

Three things are worth taking out of that listing.

The read path **only accepts operation 3**: this class cannot be asked for a read with any other
opcode, which is the code's own confirmation of what the wire shows (docs/01 §2).

It **validates the answer's first byte**, and validates it against the command's own opcode. That is
the vendor's evidence - independent of ours - that byte 0 of a report is an echo of the operation
being answered, which is what makes `report()` in the reader safe to hand a report to a caller
without re-parsing the frame it came from.

And `UploadFile` has a **special case for region 6** (`cmp byte ptr [command+1], 6` at
`0x10007700`) that reads again. The icon index is the one region the program caches; the
controller's `InvalidateCache` exists for it, and the capture shows it being read at 19.92 s, before
anything is downloaded.

The six read commands it can build - and therefore the six regions the remote is known to have - are
six one-line wrappers, each of which puts the two bytes on the stack and calls `UploadFile`. Their
addresses are worth having, because they are the entries in the class vtable that callers use:

| frame | builder | vtable slot | what the vendor does with it |
|---|---|---|---|
| `03 00` | `0x100099f0` | `+0x70` | the 262,144-byte user-data window; `--info` and `--backup` read this |
| `03 01` | `0x100099c0` | `+0x6c` | not labelled anywhere in the vendor's code; **read on 2026-12-11**: 2,293,760 bytes, a dense table, still unnamed |
| `03 02` | `0x100078bd` in `raw_UploadRawFavorites` | `+0x9c` | the 800-byte favourites block |
| `03 04 …` | `0x10009a50` | `+0x80` | **six bytes**: `03 04` plus two argument bytes and a 16-bit value stored big-endian |
| `03 05` | `0x10009a20` | `+0x74` | not labelled anywhere in the vendor's code; **read on 2026-12-11**: 3,145,728 bytes, and the region that showed a large answer can arrive as frames of 65,536 bytes (01-protocol.md §3) |
| `03 06` | `0x100079fd` in `raw_UploadRawIconDbIndex` | `+0xa4` | the icon index; 9,324 bytes in the capture, 9,264 (772 entries) read on 2026-12-11 |

Region 3 is never referenced and nothing above 6 is - and yet `03 03` answers, with 1,960,884 bytes
that are **byte-for-byte the data set the vendor software writes down** (01-protocol.md §4.1). The
read exists in the device and is not used by the shipped program: whoever writes the next version
has the whole uploaded image available in one command.

The six-byte form of `03 04` is the one genuinely new protocol fact here: **a read command may carry
arguments**, and since this is also the region the icon bitmaps live in (the data set downloaded in
the capture puts 772 variable-length icon blocks where region 4 would be, docs/08 §5), the shape fits
"give me icon number N" better than anything else. It has never been observed on the wire: the
capture's nine commands do not include it.

Its exact layout is now read out of the builder rather than inferred, because the function is eight
instructions of stack arithmetic (`0x10009a50`, no trace string, vtable slot `+0x80`):

```
0x10009a6a  mov dword ptr [esp+2], 0        ; six zero bytes on the stack
0x10009a72  mov byte  ptr [esp+2], dl       ; byte 2 = arg A   (1st stack argument)
0x10009a7a  mov byte  ptr [esp+3], dl       ; byte 3 = arg B   (2nd stack argument)
0x10009a82  mov byte  ptr [esp+4], dh       ; byte 4 = V high  } a 16-bit value
0x10009a86  mov byte  ptr [esp+5], dl       ; byte 5 = V low   } stored big-endian
0x10009a92  mov byte  ptr [esp+0xc], 3      ; byte 0 = operation 3
0x10009a97  mov byte  ptr [esp+0xd], 4      ; byte 1 = region 4
0x10009a8a  push 6 ; push ptr ; push out ; call 0x100074a0      ; UploadFile(out, cmd, 6)
```

i.e. `03 04 A B Vh Vl`, handed to the same `UploadFile` as every other region — and **the remote
refuses it**: on 2026-12-11 a healthy remote answered `03 04 00 00 00 00`, `… 00 01` and `… 00 02`
each with status `0x63` and no length, exactly like the plain two-byte frame. So the arguments are
not "icon number, low 16 bits" in that order, or region 4 needs something else as well (a state, a
preceding command, a different A/B pair). `--region 4 --region-arg A,B,V` is in the reader for
wherever that gets traced next; nothing in the shipped logic calls the slot, so there is no caller
to read the values off.

For the write side there are four types, in four wrappers of eight instructions each, at the vtable
slots the class exposes:

```
0x10009940  DownloadFile(bytes, 1)   slot +0x5c        0x10009980  DownloadFile(bytes, 4)  +0x94
0x10009960  DownloadFile(bytes, 2)   slot +0x60        0x100099a0  DownloadFile(bytes, 3)  +0x64
```

The capture contains exactly one download, type **4**, and `CPSInternalLogic::DownloadRawChannelIcons`
(`0x1001d7e0`) and `DownloadIrDb` (`0x1001d180`) both call that same slot - so type 4 is the channel
icon / IR data set, and the two names the sync engine has for pushing it are one call. The other
three types were never seen on the wire - **until 2026-12-13, when type 2 was**: the vendor's own
hidden *Restore user settings* was captured sending `02 00 00 04 00 02 00 00` (262,144 bytes, the
region-0 file itself, no header, ACK `02 00`); types 1 and 3 remain unseen (docs/15).
**This program sends none of them**: `DownloadFile` is
operation 2, and the ban on operation 2 is enforced in the reader itself rather than left to
convention (see docs/06 §D).

The vtable at `0x10016ce0` (53 slots) is the one callers actually use, and that can be *proved*
rather than assumed, because the trace strings name the functions and `PSInternalLogic.dll` calls
the controller through the same numbers: `CPSInternalLogic::UploadIconDb` calls `+0xa4`, which
`reverse-engineering/tools/ps_slots.py` names `raw_UploadRawIconDbIndex`, and `CPSInternalLogic::UploadFavorites` calls
`+0x9c`, `raw_UploadRawFavorites`. So the offsets in this file are not guesses from the type
library's order; they are the numbers the shipped code puts on the wire, and they agree with it.

What does **not** appear anywhere in `PSInternalLogic.dll` is a call to `+0x6c`, `+0x70` or `+0x74` -
the reads of regions 1, 0 and 5. The sync engine has no use for them; they exist for the features
that were cut, and for whoever writes the next version of this program.

## 5. The COM API, in vtable order

`PSSharedTypes.dll` holds the type library of the three servers, so the interfaces are documented
by the vendor in machine-readable form - including the order of the vtable, which is what a call
through a function pointer uses:

```
IPSCommunication       Connect  Disconnect  WriteData  ReadData  ResetPipe  WriteBulkData
IPSDeviceController    GetProtocolVersion  GetProductId  GetDeviceMode  GetFirmwareVersion
                       GetFirmwareRegion   GetIrDbVersion
                       GetUserDataMemStatus  GetFirmwareMemStatus
                       GetFavouriteChannelMemStatus  GetIRDatabaseMemStatus  GetBatteryLevel
                       GetIconDbVersion  GetIconColorDepth  GetIconFormat  GetIconBMPCount
                       GetIconBMPResolution
                       DownloadUserData  DownloadIconDb  UploadFirmware  UploadUserData
                       UploadIrDb  UploadIconDb  UploadFavorites  UploadIconData
                       Cancel  SetDevicePath  OverlappedInPorgress  Shutdown
                       DownloadRawChannelIcons  InvalidateCache
                       UploadRawFavorites  UploadRawIconDb  UploadRawIconDbIndex  CancelTransfer
IPSInternalLogicEvents GUIQuit  Sync  IconAdded  IconRemoved  SwitchAutomaticUpdates  UpdateNow
                       ImportIcon  RenameImportedIcon  DeleteImportedIcon
                       BackupUserSettings  RestoreUserSettings  DownloadFirmware
                       DownloadIrDb  DownloadChannelIcons  …  CancelDlg  OKDlg
```

(`OverlappedInPorgress` is Philips' spelling. `reverse-engineering/tools/ps_tlb.py` prints this list with slot offsets;
`reverse-engineering/tools/ps_slots.py` checks it against the implementation by naming each vtable slot from the trace
string inside the function it points at, and the two agree.)

Three things matter here.

**The greyed commands are events, not methods.** `BackupUserSettings` and its four siblings are on
`IPSInternalLogicEvents`: the GUI *fires* them and `PSInternalLogic` listens. That is why there is
no `object.BackupUserSettings()` to call on the COM server from a script - the path into the
feature starts at the menu item, which is what §2 is about.

**"Upload" and "download" are from the PC's point of view, and backwards from intuition.**
`UploadRawFavorites` and `UploadRawIconDbIndex` are implemented by the two functions that build the
read commands `03 02` and `03 06` (§4); `DownloadRawChannelIcons` is one of the two names that call
the type-4 write the capture contains. So "upload" means the remote sending its data up to the PC,
and "download" means pushing a data set down - which anyone reading the API without the capture
would get the wrong way round, including, in their defence, the manual.

**The status calls do not ask the remote anything - and there is a cache in front of the one that
does.** `GetUserDataMemStatus`, `GetFirmwareMemStatus`, `GetFavouriteChannelMemStatus`,
`GetIRDatabaseMemStatus` and `GetBatteryLevel` all have the same body: clear a 54-byte buffer, call
`GetAllInfo` through vtable slot `+0xac`, return two fields from the buffer. `GetAllInfo`
(`0x100069f0`) is the only one of them that goes near USB, and even it does not always: it opens with
`cmp byte ptr [this+0x7f], 0` and returns the cached copy when that flag is set. When it does read,
it writes a cleared 64-byte frame, reads the answer into a `SAFEARRAY`, and copies **55 bytes** of it
into `this+0x48` with `rep movsd` thirteen times, a `movsw` and a `movsb` - thirteen dwords, one word,
one byte - then sets the flag.

That 55 is the number to notice. In the captured busy-form self-description, `0x66` padding begins at
byte 55 (docs/08 §4): the vendor's own controller copies **exactly the meaningful part of the record
and nothing of the padding**, and it never looks past byte 54 even in the 142-byte idle form. Every
version number, every memory figure and the battery state that PrestigoSync displays is therefore
inside the first 55 bytes of the record this program already reads with `--info`, and no additional
command is needed to get them.

Which byte each figure lives in is another matter. Following the frame arithmetic of the getters
lands the two "user memory" words on the bytes the reader has been printing as version numbers,
which cannot both be true - either the record's three "versions" (§9 of docs/01, all three marked
unproven there) are something else, or the compiler's frame layout fools this analysis. Settling it
means asking one real remote for `--report` and comparing its answer with what the app displays, so
it is recorded as an open question rather than as a field table.

## 6. Help file and installer, for completeness

`PSHelp.chm` (unpacked with 7z into `/tmp/opencode/chm/`) contains 22 pages. Two are relevant
here: `recovering_prestigo.htm` describes exactly the state operation 2 leaves the remote in when a
transfer is interrupted - "if you disconnect your remote control from the PC while PrestigoSync is
transferring data … then your remote control goes to the recovery mode" - and is the vendor's own
warning against the one thing this project promises not to do; `synchronizing_channel_icons.htm`
documents the sync that produced the capture in docs/08. The CHM also confirms that no page mentions
"Backup user settings": the feature is not in the documentation because it was never reachable.
