#!/usr/bin/env bash
# Builds the offline shader compiler tools/vkbasalt/fxc/fxc for CI (scripts/dev/ci_verify.sh), so the tests that
# compile config/l2fx/*.fx run instead of skipping. Fetches only BSD/MIT sources, each at a pinned commit that is
# checked after the fetch: vkBasalt (its reshadefx, at the tag setup_vkbasalt.sh pins) and the reshade-shaders
# include dir. Never qUINT ("All rights reserved"): the tests that need it keep skipping.
# Idempotent: a checkout already at the pinned commit is reused (also the one setup_vkbasalt.sh made, patched or
# not), one at any other commit is an error (never overwritten), and fxc is rebuilt only if its inputs changed.
set -euo pipefail

repo="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
setup="${repo}/scripts/setup_vkbasalt.sh"

# setup_var NAME: the value of NAME="..." in setup_vkbasalt.sh (single source for repos, tag and branch)
setup_var() {
    local v
    v="$(sed -n "s/^$1=\"\\([^\"]*\\)\"\$/\\1/p" "${setup}")"
    [[ -n "${v}" ]] || { echo "ERROR: ${setup} no define $1" >&2; exit 1; }
    printf '%s\n' "${v}"
}

# The commit setup_vkbasalt.sh's tag resolves to (git ls-remote): a moved tag fails the fetch check, and a tag bump
# in setup_vkbasalt.sh fails here until this pin is updated with it.
VKBASALT_PINNED_TAG="v0.3.2.10"
VKBASALT_COMMIT="4f97f09ffe91900e6ca136cc26cf7966f8f6970d"
# setup_vkbasalt.sh follows the slim branch; CI pins the commit the shaders were last verified with.
RESHADE_SHADERS_COMMIT="fd0022170615ce0d8162d219bff07232fa6dd84f"

vkb_repo="$(setup_var VKBASALT_REPO)"
vkb_tag="$(setup_var VKBASALT_TAG)"
if [[ "${vkb_tag}" != "${VKBASALT_PINNED_TAG}" ]]; then
    echo "ERROR: setup_vkbasalt.sh usa ${vkb_tag}; actualiza VKBASALT_PINNED_TAG/VKBASALT_COMMIT en $0" >&2
    exit 1
fi
rs_repo="$(setup_var RESHADE_SHADERS_REPO)"

# fetch_pinned URL COMMIT DIR: shallow checkout of exactly COMMIT into DIR (atomic: temp dir, then rename)
fetch_pinned() {
    local url="$1" commit="$2" dir="$3" have tmp
    if [[ -e "${dir}" ]]; then
        have="$(git -C "${dir}" rev-parse HEAD 2>/dev/null || true)"
        if [[ "${have}" == "${commit}" ]]; then
            echo "OK: ${dir} @ ${commit:0:12}"
            return 0
        fi
        echo "ERROR: ${dir} está en '${have:-?}', se esperaba ${commit}; no se sobrescribe" >&2
        exit 1
    fi
    mkdir -p "$(dirname "${dir}")"
    tmp="$(mktemp -d "${dir}.tmp-XXXXXX")"
    git init -q "${tmp}"
    git -C "${tmp}" fetch -q --depth 1 "${url}" "${commit}"
    git -C "${tmp}" -c advice.detachedHead=false checkout -q FETCH_HEAD
    have="$(git -C "${tmp}" rev-parse HEAD)"
    if [[ "${have}" != "${commit}" ]]; then
        rm -rf "${tmp}"
        echo "ERROR: ${url} dio ${have}, se esperaba ${commit}" >&2
        exit 1
    fi
    mv "${tmp}" "${dir}"
    echo "OK: ${dir} @ ${commit:0:12} (descargado)"
}

vkb_dir="${repo}/tools/vkbasalt"
fetch_pinned "${vkb_repo}" "${VKBASALT_COMMIT}" "${vkb_dir}/src"
fetch_pinned "${rs_repo}" "${RESHADE_SHADERS_COMMIT}" "${vkb_dir}/reshade-shaders"

fxc="${vkb_dir}/fxc/fxc"
stamp_file="${vkb_dir}/fxc/.inputs-sha256"
stamp="$( { echo "${VKBASALT_COMMIT}"; cat "${repo}/scripts/fxc/fxc.cpp" "${repo}/scripts/build_fxc.sh" \
    "${vkb_dir}/src/src/reshade/"*; } | sha256sum | cut -c1-64)"
if [[ -x "${fxc}" && "$(cat "${stamp_file}" 2>/dev/null || true)" == "${stamp}" ]]; then
    echo "OK: ${fxc} al día"
else
    "${repo}/scripts/build_fxc.sh"
    printf '%s\n' "${stamp}" > "${stamp_file}"
fi
