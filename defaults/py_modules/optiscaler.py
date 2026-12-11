"""Detect temporal upscaling inputs and manage OptiScaler's per-game settings and downloads."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import zipfile

from cunny import _write_atomic
from fsr_preview import trial_marker
from opti_launch import FSR_PROVIDER, NPU_PROVIDER, OPTIPATCHER, PROVIDERS, VELA_FILES, XESS_DLL, component, npu_log


DX12_FFX_INPUTS = {"amd_fidelityfx_dx12.dll", "amd_fidelityfx_loader_dx12.dll",
                   "amd_fidelityfx_upscaler_dx12.dll"}
INPUTS = {
    "nvngx_dlss.dll": "DLSS", "sl.dlss.dll": "DLSS", "nvunityplugin.dll": "DLSS",
    "libxess.dll": "XeSS", "libxess_dx11.dll": "XeSS", "xess_dx11.dll": "XeSS",
    "ffx_fsr2_api_x64.dll": "FSR 2", "ffx_fsr2_api_dx12_x64.dll": "FSR 2",
    "ffx_fsr2_api_dx11_x64.dll": "FSR 2", "ffx_fsr2_api_vk_x64.dll": "FSR 2",
    "ffx_fsr3upscaler_x64.dll": "FSR 3", "ffx_fsr3_x64.dll": "FSR 3",
    "amd_fidelityfx_dx11.dll": "FSR 3.1", "amd_fidelityfx_vk.dll": "FSR 3.1",
    "amd_fidelityfx_upscaler_vk.dll": "FSR 3.1",
    **dict.fromkeys(DX12_FFX_INPUTS, "FSR 3.1"),
}
SKIP_DIRS = {"_commonredist", "redist", "commonredist", "installer", "_installer", "backup", "backups",
             "optiscaler", ".upscale-sgsr3", "crashreportclient", "easyanticheat"}
SKIP_EXE = re.compile(r"launcher|unins|setup|crash|report|prereq|redist|easyanticheat|beservice|"
                      r"^play(?:rdr2?|gtaiv|gtav)\.exe$", re.I)
MAX_DEPTH = 10
MAX_ENTRIES = 60000
# Upscalers linked into the game binary instead of shipped as a DLL (Unreal's FSR 2 plugin, for one): their exported
# or logged function names. OptiScaler finds such an FSR by pattern search.
EMBEDDED_MARKERS = {
    b"ffxfsr2contextcreate": "FSR 2", b"ffx_fsr2_": "FSR 2", b"ffxfsr2getinterfacedx11": "FSR 2",
    b"ffxfsr3upscalercontextcreate": "FSR 3", b"ffx_fsr3upscaler": "FSR 3",
    b"nvsdk_ngx_d3d12_init": "DLSS", b"nvsdk_ngx_d3d11_init": "DLSS",
    b"xessd3d12createcontext": "XeSS", b"xessd3d11createcontext": "XeSS",
}
ENGINE_BINARIES = ("unityplayer.dll", "gameassembly.dll")
READ_LIMIT = 512 << 20   # an Unreal shipping exe is 60-200 MB
CHUNK = 8 << 20
VELA_ZIP_FILES = {
    "dxgi.dll": "upscale/assets/sgsr3/OptiScaler.dll",
    OPTIPATCHER: "upscale/assets/sgsr3/OptiPatcher.asi",
    FSR_PROVIDER: f"upscale/assets/sgsr3/{FSR_PROVIDER}",
}


def binary_markers(path, limit=READ_LIMIT):
    """The upscalers whose function names the file contains, reading at most `limit` bytes."""
    found, tail = set(), b""
    overlap = max(len(marker) for marker in EMBEDDED_MARKERS) - 1
    with path.open("rb") as file:
        while limit > 0:
            block = file.read(min(CHUNK, limit))
            if not block:
                break
            limit -= len(block)
            text = tail + block.lower()
            found.update(name for marker, name in EMBEDDED_MARKERS.items() if marker in text)
            tail = text[-overlap:]
    return found


def embedded_inputs(exe, cache=None):
    """Upscalers built into the game's exe or its engine library, cached per file size and modification time."""
    binaries = [exe] + [path for path in exe.parent.iterdir() if path.name.lower() in ENGINE_BINARIES]
    try:
        known = json.loads(cache.read_text(encoding="utf-8")) if cache else {}
        if not isinstance(known, dict):
            known = {}
    except (OSError, ValueError):
        known = {}
    found, changed = set(), False
    for path in binaries:
        try:
            info = path.stat()
            key = f"{info.st_size}:{info.st_mtime_ns}"
            entry = known.get(str(path))
            if not isinstance(entry, dict) or entry.get("key") != key:
                entry = {"key": key, "found": sorted(binary_markers(path))}
                known[str(path)] = entry
                changed = True
            found.update(entry["found"])
        except OSError:
            continue
    if cache and changed:
        try:
            _write_atomic(cache, json.dumps(known, indent=1).encode("utf-8"), 0o644)
        except OSError:
            pass
    return found


def scan(folders, shortcut_exe=None, cache=None):
    """Find a Windows executable and the game's own upscaler: a DLL in the same installation or, with none, one built
    into the executable. `cache` remembers what each executable holds."""
    for folder in dict.fromkeys(folders):
        if not folder.is_absolute() or not folder.is_dir():
            continue
        root = folder.resolve()
        if root == root.parent or (shortcut_exe and not shortcut_exe.is_relative_to(root)):
            continue
        inputs, exes, hits = set(), [], set()
        ffx_dx12 = False
        remaining = MAX_ENTRIES
        for current, dirs, files in os.walk(root):
            here = Path(current)
            depth = len(here.relative_to(root).parts)
            remaining -= len(dirs) + len(files)
            if remaining < 0:
                break
            dirs[:] = sorted(d for d in dirs if depth < MAX_DEPTH and d.lower() not in SKIP_DIRS and not d.startswith("."))
            for name in files:
                lower = name.lower()
                if lower in INPUTS:
                    inputs.add(INPUTS[lower])
                    hits.add(here)
                    ffx_dx12 |= lower in DX12_FFX_INPUTS
                elif lower.endswith(".exe") and not SKIP_EXE.search(lower):
                    exes.append(here / name)
        if shortcut_exe:
            exe = shortcut_exe
        elif exes:
            exe = min(exes, key=lambda path: (
                "shipping" not in path.name.lower(), path.parent not in hits,
                path.parent.name.lower() not in ("win64", "x64"),
                path.parent != root, path.name.lower(), str(path),
            ))
        else:
            continue
        if not exe.resolve().is_relative_to(root):
            continue
        names = {path.name.lower() for path in exe.parent.iterdir()}
        if {"dxgi.dll", "optiscaler.ini"}.intersection(names):
            continue
        # Without an FSR DLL in the folder, OptiScaler looks for an FSR built into the exe.
        fsr_pattern = not any(name.startswith("FSR") for name in inputs)
        if not inputs:
            inputs = embedded_inputs(exe, cache)
            if not inputs:
                continue
        return {"root": str(root), "exe": str(exe), "inputs": sorted(inputs), "ffx_dx12": ffx_dx12,
                "fsr_pattern": fsr_pattern}
    return None


class OptiScaler:
    def __init__(self, home, lock):
        self.root = home / ".local/share/mako-armada/optiscaler"
        self.games = self.root / "games"
        self.scan_cache = self.root / "exe-scan.json"
        self.lock = lock
        # Set by the plugin: the NPU layer's wrapper lines for an FSR 4.1 Lite game, given its layer log.
        self.npu_lines = None

    def settings_path(self, appid):
        if not re.fullmatch(r"[1-9][0-9]*", appid):
            raise ValueError("Invalid Steam App ID")
        return self.games / f"{appid}.json"

    def selected(self, appid):
        path = self.settings_path(appid)
        try:
            selection = json.loads(path.read_text(encoding="utf-8"))["provider"]
            return selection if selection in PROVIDERS else "off"
        except (OSError, ValueError, KeyError, TypeError):
            return "off"

    def set(self, appid, provider, target=None):
        path = self.settings_path(appid)
        if provider == "off":
            path.unlink(missing_ok=True)
        else:
            _write_atomic(path, json.dumps({**target, "provider": provider}).encode("utf-8"), 0o644)
        trial_marker(self.root, appid).unlink(missing_ok=True)

    def wrapper_games(self):
        with self.lock:
            launcher = shlex.quote(str(Path(__file__).with_name("opti_launch.py").resolve()))
            root = shlex.quote(str(self.root))
            games = {}
            for file in self.games.glob("*.json"):
                if not re.fullmatch(r"[1-9][0-9]*", file.stem):
                    continue
                provider = self.selected(file.stem)
                if provider == "off":
                    continue
                lines = []
                if provider == NPU_PROVIDER and self.npu_lines:
                    lines = self.npu_lines(npu_log(self.root, file.stem))
                lines.append(f'if [ -r {launcher} ] && command -v python3 >/dev/null; then '
                             f'exec python3 -E {launcher} {root} "$appid" "$@"; fi')
                games[file.stem] = lines
            return games

    def version(self, name):
        try:
            path = component(self.root, name)
            files = VELA_FILES if name == "vela" else (XESS_DLL,)
            return path.name if all((path / file).is_file() for file in files) else ""
        except (OSError, ValueError):
            return ""

    def install(self, name, archive, version):
        if not re.fullmatch(r"\d+(?:\.\d+)+", version):
            raise ValueError("Invalid release version")
        files = VELA_ZIP_FILES if name == "vela" else {XESS_DLL: f"bin/{XESS_DLL}"}
        parent = self.root / name
        parent.mkdir(parents=True, exist_ok=True)
        if self.version(name) == version:
            return
        with zipfile.ZipFile(archive) as zip_file, tempfile.TemporaryDirectory(dir=parent) as temporary:
            stage = Path(temporary) / version
            for dest, entry in files.items():
                path = stage / dest
                path.parent.mkdir(parents=True, exist_ok=True)
                with zip_file.open(entry) as source, path.open("wb") as output:
                    magic = source.read(2)
                    if magic != b"MZ":
                        raise ValueError(f"{entry} is not a Windows binary")
                    output.write(magic)
                    shutil.copyfileobj(source, output)
            # The version pointer changes only after every DLL is ready.
            final = parent / version
            if final.is_dir():
                for dest in files:
                    (final / dest).parent.mkdir(parents=True, exist_ok=True)
                    os.replace(stage / dest, final / dest)
            else:
                stage.rename(final)
        _write_atomic(self.root / f"{name}.version", f"{version}\n".encode("ascii"), 0o644)

    def uninstall(self):
        with self.lock:
            if self.root.is_dir():
                shutil.rmtree(self.root)
