#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cyclone_install="${project_root}/.vendor/cyclonedds"
python_deps="${project_root}/.python_deps"

if [[ ! -d "${python_deps}/unitree_sdk2py" ]]; then
  echo "Unitree SDK is not installed. Run scripts/setup_unitree_sdk.sh first." >&2
  exit 1
fi

export PYTHONPATH="${python_deps}:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="${cyclone_install}/lib:${LD_LIBRARY_PATH:-}"

cd "${project_root}"
exec python3.8 -m app.server \
  --mode unitree \
  --interface "${DOCENT_INTERFACE:-eth0}" \
  --map-directory "${DOCENT_MAP_DIRECTORY:-/home/unitree/maps}" \
  --host 0.0.0.0 \
  --port "${DOCENT_PORT:-8080}"
