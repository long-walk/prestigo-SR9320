/* postmsg.c - fire PrestigoSync's greyed-out menu commands, Windows XP edition.
 *
 * PSGUI.exe keeps "Backup user settings" (command id 40007 / 0x9c47) and
 * "Restore user settings" (40008 / 0x9c48) permanently greyed out: MFC asks
 * the view object's byte at +0xFD whether to enable them, and nothing in the
 * shipped build ever writes that byte (docs/09 section 2).  The ON_COMMAND
 * handlers do not re-check the byte, so posting WM_COMMAND straight at the
 * main window runs the real code - file dialog included.
 *
 * This program only enumerates windows and posts one message.  It never
 * opens the USB device and cannot talk to the remote by itself.
 *
 * Build for Windows XP (32-bit - the universal target: it also runs on
 * XP x64 and on every later Windows through WOW64):
 *     i686-w64-mingw32-gcc -O2 -static -o postmsg.exe postmsg.c
 * 64-bit build (only needed for XP x64 / 64-bit Windows):
 *     x86_64-w64-mingw32-gcc -O2 -static -o postmsg64.exe postmsg.c
 *
 * Usage (in the XP guest, with PrestigoSync running):
 *     postmsg.exe 40007     Backup user settings
 *     postmsg.exe 40008     Restore user settings
 */

#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define MAX_WINDOWS 8

static HWND found[MAX_WINDOWS];
static int  nfound;

static BOOL CALLBACK enumproc(HWND h, LPARAM l)
{
    wchar_t title[256];
    char    ansi[512];

    (void)l;
    if (!IsWindowVisible(h))
        return TRUE;
    if (GetWindowTextW(h, title, 256) == 0)
        return TRUE;
    if (wcsstr(title, L"PrestigoSync") == NULL)
        return TRUE;

    WideCharToMultiByte(CP_ACP, 0, title, -1, ansi, sizeof ansi, NULL, NULL);
    printf("window %p: %s\n", (void *)h, ansi);
    if (nfound < MAX_WINDOWS)
        found[nfound++] = h;
    return TRUE;
}

int main(int argc, char **argv)
{
    int id;

    if (argc < 2) {
        printf("usage: postmsg.exe <cmdid>  (40007 = backup user settings, 40008 = restore user settings)\n");
        return 1;
    }
    id = atoi(argv[1]);
    if (id <= 0) {
        printf("bad command id: %s\n", argv[1]);
        return 1;
    }

    EnumWindows(enumproc, 0);
    if (nfound == 0) {
        printf("no visible window with \"PrestigoSync\" in its title - start PrestigoSync first\n");
        return 2;
    }

    if (PostMessageW(found[0], WM_COMMAND, (WPARAM)id, 0))
        printf("posted WM_COMMAND %d to %p\n", id, (void *)found[0]);
    else {
        printf("PostMessage failed, error %lu\n", (unsigned long)GetLastError());
        return 3;
    }
    return 0;
}
