#!/usr/bin/env bash
# Grants the logged-in user permission to talk to the Philips Prestigo SRT9320/10
# (USB 0471:2067) without sudo, by installing a udev rule.
# Run once:  sudo tools/grant-usb-access.sh
set -euo pipefail

RULE=/etc/udev/rules.d/99-prestigo-usb.rules
CONTENT='SUBSYSTEM=="usb", ATTRS{idVendor}=="0471", ATTRS{idProduct}=="2067", MODE="0666", TAG+="uaccess"
# FlashcatUSB / generic libusb tools (only used if the hardware route is ever needed)
SUBSYSTEM=="usb", ATTRS{idVendor}=="16c0", ATTRS{idProduct}=="05de", MODE="0666", TAG+="uaccess"
SUBSYSTEM=="usb", ATTRS{idVendor}=="16c0", ATTRS{idProduct}=="05e0", MODE="0666", TAG+="uaccess"'

printf '%s\n' "$CONTENT" > "$RULE"
chmod 644 "$RULE"
echo "wrote $RULE"

udevadm control --reload-rules
# re-apply rules to the already-enumerated device (no replug needed)
udevadm trigger --sysname-match='3-2' 2>/dev/null || udevadm trigger

echo "udev rules reloaded."
sleep 1
ls -l /dev/bus/usb/003/* 2>/dev/null
echo
echo "Check: the Prestigo node (bus 3) should now be crw-rw-rw-."
