#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${project_root}"
exec python3.8 -m app.server \
  --mode mock \
  --host 0.0.0.0 \
  --port "${DOCENT_PORT:-8080}"
