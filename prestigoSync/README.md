# prestigoSync — working with Philips' own PrestigoSync software

This directory holds the small pieces needed to make the **vendor's** PrestigoSync
software do things its UI refuses to do, plus the reverse-engineering notes about
the vendor binaries and the hidden menu they unlocked.

## Contents

| File | What it is |
|---|---|
| `postmsg.c` | Forces PrestigoSync's **hidden** "Backup/Restore user settings" commands (40007/40008) — they are not visible in the GUI at all, but fully implemented — by posting `WM_COMMAND` straight at the main window. Never touches USB itself. |
| `postmsg.exe` | Prebuilt 32-bit binary (runs on every Windows, XP included). |
| `Makefile` | Cross-compiles from Linux: `make` (32-bit) or `make postmsg64` (64-bit), needs `mingw-w64`. |
| `09-vendor-binaries.md` | Static analysis of the PrestigoSync EXE/DLLs — where the grey-out byte at +0xFD lives, what each call does. |
| `14-hidden-menu-postmsg-2026-12-13.md` | The hidden-menu discovery and the postmsg capture session. |

## Build

```sh
# on Linux (cross) or any machine with mingw-w64:
make            # -> postmsg.exe    (i686, -static)
make postmsg64  # -> postmsg64.exe  (x86_64)
```

## Usage

Start PrestigoSync on Windows, then:

```
postmsg.exe 40007   Backup user settings
postmsg.exe 40008   Restore user settings
```

The full story — why the buttons are grey, what the posted command triggers, and
what came back on the wire — is in `14-hidden-menu-postmsg-2026-12-13.md` and
`09-vendor-binaries.md` (both in this directory). The protocol background is in
`../docs/`.
