#!/bin/sh
# Make the board appear as a class-compliant USB MIDI device when plugged into a
# computer (no drivers needed). Then run:  pedal2midi.py --midi-out f_midi
#
# Needs a USB *device/OTG* port:
#   BeagleBone Black : the mini-USB port. The stock image already uses it for
#                      USB networking (192.168.7.2); this script replaces that
#                      gadget, so use Ethernet/serial to reach the board instead.
#   Raspberry Pi     : Zero/Zero 2 (USB data port) or Pi 4/5 (USB-C), with
#                      "dtoverlay=dwc2,dr_mode=peripheral" in config.txt.
#
# Run as root:  sudo ./usb-midi-gadget.sh [up|down]
set -eu

G=/sys/kernel/config/usb_gadget/pedal2midi
ACTION=${1:-up}

modprobe libcomposite
mountpoint -q /sys/kernel/config || mount -t configfs none /sys/kernel/config

if [ "$ACTION" = "down" ]; then
    [ -d "$G" ] || exit 0
    echo "" > "$G/UDC" 2>/dev/null || true
    rm -f "$G/configs/c.1/midi.usb0"
    rmdir "$G/configs/c.1/strings/0x409" "$G/configs/c.1" \
          "$G/functions/midi.usb0" "$G/strings/0x409" "$G" 2>/dev/null || true
    echo "USB MIDI gadget removed"
    exit 0
fi

UDC_NAME=$(ls /sys/class/udc | head -n1)
[ -n "$UDC_NAME" ] || { echo "No USB device controller found (see header comments)"; exit 1; }

# Release the controller from any other gadget (e.g. BBB's default g_multi).
for other in /sys/kernel/config/usb_gadget/*; do
    [ "$other" = "$G" ] && continue
    if [ -f "$other/UDC" ] && [ -n "$(cat "$other/UDC")" ]; then
        echo "Unbinding existing gadget $(basename "$other")"
        echo "" > "$other/UDC"
    fi
done
# BBB images built on g_multi legacy module
rmmod g_multi 2>/dev/null || true

mkdir -p "$G"
echo 0x1d6b > "$G/idVendor"     # Linux Foundation
echo 0x0104 > "$G/idProduct"    # Multifunction Composite Gadget
echo 0x0100 > "$G/bcdDevice"
mkdir -p "$G/strings/0x409"
echo "pedal2midi"        > "$G/strings/0x409/manufacturer"
echo "Expression Pedal"  > "$G/strings/0x409/product"
echo "0001"              > "$G/strings/0x409/serialnumber"

mkdir -p "$G/functions/midi.usb0"
echo "pedal2midi" > "$G/functions/midi.usb0/id"

mkdir -p "$G/configs/c.1/strings/0x409"
echo "MIDI" > "$G/configs/c.1/strings/0x409/configuration"
echo 100    > "$G/configs/c.1/MaxPower"
[ -e "$G/configs/c.1/midi.usb0" ] || ln -s "$G/functions/midi.usb0" "$G/configs/c.1/"

echo "$UDC_NAME" > "$G/UDC"
echo "USB MIDI gadget up on $UDC_NAME - look for an ALSA port containing 'f_midi'"
