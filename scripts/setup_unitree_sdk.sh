#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
vendor_root="${project_root}/.vendor"
cyclone_source="${vendor_root}/cyclonedds-src"
cyclone_install="${vendor_root}/cyclonedds"
python_deps="${project_root}/.python_deps"

mkdir -p "${vendor_root}" "${python_deps}"

if [[ ! -d "${cyclone_source}/.git" ]]; then
  git clone \
    --depth 1 \
    --branch releases/0.10.x \
    https://github.com/eclipse-cyclonedds/cyclonedds.git \
    "${cyclone_source}"
fi

cmake \
  -S "${cyclone_source}" \
  -B "${cyclone_source}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${cyclone_install}" \
  -DBUILD_EXAMPLES=OFF \
  -DBUILD_TESTING=OFF
cmake --build "${cyclone_source}/build" --parallel 2
cmake --install "${cyclone_source}/build"

CYCLONEDDS_HOME="${cyclone_install}" \
  python3.8 -m pip install \
  --upgrade \
  --target "${python_deps}" \
  "git+https://github.com/unitreerobotics/unitree_sdk2_python.git"

echo "Unitree Python SDK installed in ${python_deps}"
