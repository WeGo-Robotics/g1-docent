#!/usr/bin/env bash
set -euo pipefail

slam_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source_dir="${slam_root}/example"
build_dir="${source_dir}/build"

cmake \
  -S "${source_dir}" \
  -B "${build_dir}" \
  -DCMAKE_BUILD_TYPE=Release
cmake --build "${build_dir}" --parallel 2

echo "Built ${build_dir}/keyDemo"
