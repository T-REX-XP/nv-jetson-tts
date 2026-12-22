#!/usr/bin/env bash
set -euo pipefail
# RKNNLite's container runtime probes the absolute SDK library path.
if [ -s /var/lib/tts-node/lib/librknnrt.so ]; then
    ln -sfn /var/lib/tts-node/lib/librknnrt.so /usr/lib/librknnrt.so
fi
exec python /app/src/cluster/cluster_agent.py "$@"
