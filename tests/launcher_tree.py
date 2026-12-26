"""Throwaway project tree for end-to-end tests of l2_ctl.sh and friends.

The tree holds copies of scripts/ and config/, a fake client, a fake wine that records its environment and a fake
wineserver that records its calls, so the real scripts run from argument parsing to the wine call without starting
the game. Two seams keep a test away from a real session on the same machine:

- L2_DUALBOX_DIR points inside the tree, so slot files and launch.lock are the tree's own;
- tools/bin (first in PATH, see env.sh) has a pgrep that only reports processes whose command line contains the
  tree's path, so a game the user is playing is invisible to the scripts under test, and a pass-through gamemoderun.
"""
import os
import shutil
import subprocess
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROFILE = "l2suda-optimizado"
RUNNER = "wine-11.22-staging-amd64"

# Recorded variables: what decides the backend, the Vulkan layers and the network shim.
RECORDED = ("DXVK_CONFIG_FILE", "DXVK_CONFIG", "WINEDLLOVERRIDES", "XDG_DATA_DIRS", "VK_INSTANCE_LAYERS",
            "VK_ADD_LAYER_PATH", "ENABLE_VKBASALT", "VKBASALT_CONFIG_FILE", "MANGOHUD", "LD_PRELOAD",
            "L2_AUTH_PROXY_PORT", "WINEPREFIX", "LSFG_PROCESS", "LSFGVK_CONFIG", "WINE_CPU_TOPOLOGY")

FAKE_WINE = """#!/bin/bash
out="$(dirname "$0")/../../../../wine_env.txt"
{{ env | grep -E '^({names})='; echo "WINE_RUNNER=$(basename "$(dirname "$(dirname "$0")")")"; }} | sort > "$out"
cat "${{L2_DUALBOX_DIR}}"/slot_*.pid > "$(dirname "$out")/slots.txt" 2>/dev/null
if [[ -n "${{FAKE_WINE_SLEEP:-}}" ]]; then
    running="$(dirname "$out")/wine_running"
    touch "$running"
    trap 'rm -f "$running"; kill "$job" 2>/dev/null; exit 143' TERM INT
    sleep "${{FAKE_WINE_SLEEP}}" &
    job=$!
    wait "$job"
    rm -f "$running"
fi
exit "${{FAKE_WINE_RC:-0}}"
""".format(names="|".join(RECORDED))

FAKE_WINESERVER = """#!/bin/bash
root="$(dirname "$0")/../../../.."
echo "RUNNER=$(basename "$(dirname "$(dirname "$0")")") WINEPREFIX=${WINEPREFIX:-} $*" >> "$root/wineserver_calls.txt"
# like the real one, -k fails when no server runs for the prefix
[[ "$*" == *-k* && ! -e "$root/wine_running" ]] && exit 1
exit 0
"""

FAKE_PGREP = """#!/bin/bash
# Only this tree's processes exist for the scripts under test.
root="$(cd "$(dirname "$0")/../.." && pwd)"
real=""
for cand in $(type -P -a pgrep); do
    [[ "$cand" == "$root"/* ]] && continue
    real="$cand"; break
done
[[ -n "$real" ]] || exit 1
found=1
for pid in $("$real" "$@"); do
    # never report this script or its own subshells (their command line holds the pattern and the tree path)
    [[ "$pid" == "$$" || "$(awk '{print $4}' "/proc/$pid/stat" 2>/dev/null)" == "$$" ]] && continue
    if tr '\\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -qF -- "$root"; then
        echo "$pid"; found=0
    fi
done
exit $found
"""


def _write_exe(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, 0o755)


class LauncherTree:
    def __init__(self, profile=PROFILE):
        self.profile = profile
        self.root = tempfile.mkdtemp(prefix="l2run_")
        for d in ("scripts", "config"):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(self.root, d))
        self.client = os.path.join(self.root, "clients", profile)
        self.sys = os.path.join(self.client, "system")
        os.makedirs(self.sys)
        self.prefix = os.path.join(self.root, "prefixes", profile)
        os.makedirs(os.path.join(self.prefix, "drive_c"))
        open(os.path.join(self.prefix, "system.reg"), "w").close()
        with open(os.path.join(self.sys, "L2.exe"), "wb") as f:
            f.write(b"MZ")
        shutil.copy(os.path.join(ROOT, "config", "Option.optimized.ini.template"), os.path.join(self.sys, "Option.ini"))
        shims = os.path.join(self.root, "tools", "shims")
        os.makedirs(shims)
        open(os.path.join(shims, "l2_auth_redir.so"), "w").close()  # presence check only; fake wine ignores it
        dxvk = os.path.join(self.root, "tools", "dxvk_32")
        os.makedirs(dxvk)
        for dll in ("d3d9.dll", "dxgi.dll"):
            with open(os.path.join(dxvk, dll), "w") as f:
                f.write(dll)
        bin_dir = os.path.join(self.root, "tools", "runners", RUNNER, "bin")
        _write_exe(os.path.join(bin_dir, "wine"), FAKE_WINE)
        _write_exe(os.path.join(bin_dir, "wineserver"), FAKE_WINESERVER)
        _write_exe(os.path.join(self.root, "tools", "bin", "pgrep"), FAKE_PGREP)
        # the real one talks to gamemoded over D-Bus: without D-Bus it hangs ~25 s, on a desktop it wakes the daemon
        _write_exe(os.path.join(self.root, "tools", "bin", "gamemoderun"), '#!/bin/bash\nexec "$@"\n')
        self.dualbox = os.path.join(self.root, "dualbox")

    def add_runner(self, name):
        """Another runner with this tree's fake wine and wineserver."""
        bin_dir = os.path.join(self.root, "tools", "runners", name, "bin")
        _write_exe(os.path.join(bin_dir, "wine"), FAKE_WINE)
        _write_exe(os.path.join(bin_dir, "wineserver"), FAKE_WINESERVER)

    def install_layers(self, vkbasalt_conf="effects = smaa\n"):
        """Fake MangoHud, lsfg-vk v1, vkBasalt 32/64-bit, WoW64 runner and Lossless.dll, as their setup scripts lay
        them out: enough for the launcher to enable each layer (the files are never loaded by the fake wine)."""
        tools = os.path.join(self.root, "tools")
        files = {
            "mangohud/xdg/vulkan/implicit_layer.d/MangoHud.x86_64.json": "{}",
            "lsfg_vk/lib/liblsfg-vk.so": "",
            "lsfg_vk/xdg/vulkan/implicit_layer.d/VkLayer_LS_frame_generation.json": "{}",
            "lsfg_vk/Lossless.dll": "MZ",
            "vkbasalt/install/lib32/libvkbasalt.so": "",
            "vkbasalt/install/lib64/libvkbasalt.so": "",
            "vkbasalt/xdg32/vulkan/implicit_layer.d/vkBasalt.x86.json": "{}",
            "vkbasalt/xdg64/vulkan/implicit_layer.d/vkBasalt.x86_64.json": "{}",
            "vkbasalt/vkBasalt.conf": vkbasalt_conf,
        }
        for rel, text in files.items():
            path = os.path.join(tools, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        self.add_runner("wine-11.22-staging-amd64-wow64")
        wow64 = self.prefix + "-wow64"
        os.makedirs(os.path.join(wow64, "drive_c"), exist_ok=True)
        open(os.path.join(wow64, "system.reg"), "w").close()
        return tools

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("L2_", "WINE", "DXVK_", "LSFG", "VK_"))}
        env["L2_VKBASALT"] = "0"
        env["L2_ITEMS"] = "0"  # no l2items service from launcher tests unless a test asks (tests/test_l2items_launcher.py)
        # private runtime dir: `stop all` must never find (and SIGTERM) the user's live l2items service
        run = os.path.join(self.root, "run")
        os.makedirs(run, mode=0o700, exist_ok=True)
        env["XDG_RUNTIME_DIR"] = run
        env["L2_DUALBOX_DIR"] = self.dualbox
        env["L2_PREWARM_DELAY"] = "0"
        env.update(extra)
        return env

    def script(self, name, *args, timeout=120, **extra):
        return subprocess.run([os.path.join(self.root, "scripts", name), *args], capture_output=True, text=True,
                              timeout=timeout, env=self.env(**extra), cwd=self.root)

    def run(self, *args, **extra):
        return self.script("l2_ctl.sh", "run", self.profile, *args, **extra)

    def wine_env(self):
        path = os.path.join(self.root, "wine_env.txt")
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)

    def slots_seen_by_wine(self):
        path = os.path.join(self.root, "slots.txt")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return f.read().split()

    def tree_processes(self, pattern):
        """PIDs of processes of this tree whose command line matches ``pattern``."""
        res = subprocess.run([os.path.join(self.root, "tools", "bin", "pgrep"), "-f", pattern],
                             capture_output=True, text=True)
        return [int(p) for p in res.stdout.split()]

    def wineserver_calls(self):
        path = os.path.join(self.root, "wineserver_calls.txt")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return f.read().splitlines()

    def path(self, name):
        return os.path.join(self.sys, name)

    def read(self, name):
        p = self.path(name)
        if not os.path.exists(p):
            return None
        with open(p, encoding="latin-1") as f:
            return f.read()

    def write(self, name, text):
        with open(self.path(name), "w", encoding="latin-1") as f:
            f.write(text)

    def hold(self, argv0):
        """A long-lived process whose command line is ``argv0 60`` (e.g. this client's L2.exe or a launcher)."""
        return subprocess.Popen(["bash", "-c", 'exec -a "$0" sleep 60', argv0], start_new_session=True)

    def hold_game(self):
        return self.hold(os.path.join(self.sys, "L2.exe"))

    def hold_launcher(self):
        return self.hold(os.path.join(self.root, "scripts", "l2_ctl.sh"))

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


def stop_process(proc):
    """Kill a helper started with start_new_session and reap it (no orphaned sleep)."""
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass
    proc.wait()
