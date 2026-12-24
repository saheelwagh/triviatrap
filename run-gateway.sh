#!/bin/sh
# Runs the OpenClaw Gateway in this terminal (no background service is installed). Ctrl+C stops it.
# Keep the laptop awake and plugged in so the 9 PM digest fires: caffeinate keeps it from sleeping while this runs.
export PATH="$HOME/.local/opt/node-openclaw/bin:/opt/homebrew/bin:$HOME/.local/bin:$PATH"
exec caffeinate -is openclaw gateway run
