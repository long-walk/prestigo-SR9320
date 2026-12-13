# Build postmsg.exe for Windows (cross-compile from Linux with mingw-w64).
#
#   make            -> postmsg.exe    (32-bit, runs on every Windows incl. XP via WOW64)
#   make postmsg64  -> postmsg64.exe  (64-bit, only needed on XP x64 / 64-bit Windows)
#   make clean

CC32 = i686-w64-mingw32-gcc
CC64 = x86_64-w64-mingw32-gcc
CFLAGS = -O2 -static

all: postmsg.exe

postmsg.exe: postmsg.c
	$(CC32) $(CFLAGS) -o postmsg.exe postmsg.c

postmsg64.exe: postmsg.c
	$(CC64) $(CFLAGS) -o postmsg64.exe postmsg.c

clean:
	rm -f postmsg.exe postmsg64.exe

.PHONY: all clean
