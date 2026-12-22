#!/usr/bin/env bash
# Builds the offline ReShade FX compile harness (scripts/fxc/fxc.cpp) against the reshadefx sources of the
# vkBasalt checkout in tools/vkbasalt/src (setup_vkbasalt.sh). It uses the same preprocessor macros, parser
# and SPIR-V codegen flags as vkBasalt 0.3.2.10, so a shader that compiles here loads in the layer.
# Output: tools/vkbasalt/fxc/fxc   usage: fxc <file.fx> <include_dir> <out.spv>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/env.sh"

RESHADE_SRC="${L2_TOOLS_DIR}/vkbasalt/src/src/reshade"
OUT_DIR="${L2_TOOLS_DIR}/vkbasalt/fxc"
OUT="${OUT_DIR}/fxc"
CXX="${CXX:-g++}"

if [[ ! -f "${RESHADE_SRC}/effect_parser.cpp" ]]; then
    echo "ERROR: no existe ${RESHADE_SRC}; ejecuta ./scripts/setup_vkbasalt.sh" >&2
    exit 2
fi
command -v "${CXX}" >/dev/null || { echo "ERROR: falta ${CXX}" >&2; exit 2; }

mkdir -p "${OUT_DIR}"
tmp="$(mktemp "${OUT_DIR}/.fxc-XXXXXX")"
trap 'rm -f "${tmp}"' EXIT
"${CXX}" -std=c++2a -O1 -w -I"${RESHADE_SRC}" "${SCRIPT_DIR}/fxc/fxc.cpp" "${RESHADE_SRC}"/*.cpp -o "${tmp}"
chmod 0755 "${tmp}"
mv -f "${tmp}" "${OUT}"
trap - EXIT
echo "OK: ${OUT}"
