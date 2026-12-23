#!/bin/sh
cd "$(dirname "$0")" || exit 1
python3 -I -B autodl_gpu_watch.py login
status=$?
printf '\nPress Enter to close...'
read -r reply
exit "$status"
