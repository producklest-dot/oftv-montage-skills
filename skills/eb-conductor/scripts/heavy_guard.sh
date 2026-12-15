#!/bin/zsh
# heavy_guard.sh - run before ANY heavy step (transcription, vision scan, voice chain, stab, look, blur tracking, vfx, assembly).
# exit 0 = OK to start;  exit 3 = World of Tanks (or its launcher) is running -> do NOT start, queue it, tell DUCK.
# Usage: heavy_guard.sh && nice -n 10 ffmpeg -threads 4 -nostdin ...
g=$(pgrep -ifl "worldoftanks|world of tanks|wotlauncher|wgc|lesta|wargaming|tanki")
if [ -n "$g" ]; then echo "HOLD: game running -> no heavy jobs ($g)"; exit 3; fi
load=$(sysctl -n vm.loadavg | awk '{print $2}')
echo "OK: no game; load1=$load"
