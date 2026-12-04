#!/bin/bash
# Wait until fppd is active, then make existing Light_Wall SHM writable.
# Does not change the Always Transmit setting. The app publishes idle-off.
# Does not delete SHM. Does not restart fppd. Does not power-cycle the Pi.

export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"

MODEL_DATA="/dev/shm/FPP-Model-Data-Light_Wall"
OVERLAY="/dev/shm/FPP-PixelOverlay-Light_Wall"

echo "ensure_fpp_ready: waiting for fppd.service"

deadline=$((SECONDS + 90))
while [ "$SECONDS" -lt "$deadline" ]; do
    if systemctl is-active --quiet fppd; then
        echo "ensure_fpp_ready: fppd is active"
        break
    fi
    sleep 1
done

if ! systemctl is-active --quiet fppd; then
    echo "ensure_fpp_ready: fppd is not active after 90s" >&2
    exit 1
fi

# fppd can report active a moment before shm_open finishes.
shm_deadline=$((SECONDS + 20))
while [ "$SECONDS" -lt "$shm_deadline" ]; do
    if [ -e "$MODEL_DATA" ]; then
        break
    fi
    sleep 1
done

for f in "$MODEL_DATA" "$OVERLAY"; do
    if [ -e "$f" ]; then
        if chmod 666 "$f"; then
            echo "ensure_fpp_ready: chmod 666 $f"
        else
            echo "ensure_fpp_ready: chmod failed for $f" >&2
        fi
    else
        echo "ensure_fpp_ready: $f not present (left for fppd to create)"
    fi
done

exit 0
