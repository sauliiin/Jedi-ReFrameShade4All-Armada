"""Frame generation on ARM64 (Armada) with the user's Lossless Scaling, through one of two aarch64 Vulkan layers.

MAKO FG needs MAKO's x86_64-only host, so ARM64 uses Lossless Scaling's frame generation model, read from its DLL
(Lossless Scaling on Steam, paid). Each game picks the layer that runs it:

- "mako": MAKO Renderer 4.6.0 (GPL-3.0-or-later, eugeniosegala/MAKO, the last release before MAKO FG), built for
  aarch64 from unmodified source by tools/mako-arm64/build.sh, with vkd3d-shader 1.19 (LGPL-2.1-or-later). It reads
  the default Lossless Scaling branch: when the DLL lacks Vulkan shaders it translates its DirectX ones (FP32) with
  vkd3d-shader. When frame generation can't start, MAKO turns it off and the game runs on.
- "lsfg-vk": lsfg-vk 1.x (MIT, PancakeTAS/lsfg-vk) built for aarch64 by Janleyx/decky-lsfg-vk-for-Ayn-Odin-2, the
  layer Armada's own plugin store ships. It needs the DLL of Lossless Scaling's "lsfg-vk" Steam beta branch and
  closes the game at start without it, so it stays off until that DLL is there.

Same launch option as MAKO on x86_64: `~/.jedi-lsfg` before `%command%` (on Armada before its armada-game-launch,
the order Armada's users found to work). For a game turned on, that wrapper exports what its layer loads with and
the profile of the config this service writes for it: ENABLE_JEDI_LSFG, LSFG_CONFIG and LSFG_PROCESS=jedi-<appid>
for lsfg-vk; ENABLE_MAKO, MAKO_CONFIG and MAKO_PROFILE=jedi-<appid> for MAKO. It also turns gamescope's WSI layer
off: in Game Mode it otherwise takes the frames past the frame generation layer. Both layers reread their config
when it changes, so a new multiplier applies to a running game.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable

from .base_service import BaseService
from .constants import COMPETING_LSFG_DISABLE_ENVS, LOSSLESS_DLL_FILENAME, WRAPPER_FILENAME

LAYER_NAME = "VK_LAYER_JEDI_LS_frame_generation"
LAYER_MANIFEST = Path(".local/share/vulkan/implicit_layer.d/VkLayer_JEDI_LS_frame_generation.json")
LAYER_LIB_DIR = Path(".local/lib/jedi-lsfg")
LAYER_LIB_FILENAME = "liblsfg-vk-arm64.so"
ENABLE_ENV = "ENABLE_JEDI_LSFG"
DISABLE_ENV = "DISABLE_JEDI_LSFG"
CONFIG_FILENAME = "lsfg-vk.toml"
STATE_FILENAME = "arm-lsfg.json"
PROFILE_PREFIX = "jedi-"
ENGINE_MAKO = "mako"
ENGINE_LSFG = "lsfg-vk"
ENGINES = (ENGINE_MAKO, ENGINE_LSFG)
DEFAULT_ENGINE = ENGINE_MAKO
MULTIPLIER_MIN = 2
MULTIPLIER_MAX = 4
# decky-lsfg-vk's defaults for handhelds: optical flow at 80% resolution, lsfg-vk's lighter network.
FLOW_SCALE = 0.8
PERFORMANCE_MODE = True
# lsfg-vk presents in the game's own mode unless told; on Armada frame generation showed up only with FIFO (VSync)
# or Mailbox (armada-os/armada#509, AYN Thor and Odin 3).
PRESENT_MODE = "fifo"
LOSSLESS_DIR_RELATIVE = Path("steamapps") / "common" / "Lossless Scaling"
LOSSLESS_DLL_RELATIVE = LOSSLESS_DIR_RELATIVE / LOSSLESS_DLL_FILENAME

# lsfg-vk 1.x reads its SPIR-V shaders out of the DLL's RT_RCDATA resources by number when the layer loads, and when
# one is missing it exits the game's process right there (src/main.cpp: "An error occurred while trying to extract
# the shaders, exiting"), so the game never opens. Lossless Scaling's "lsfg-vk" Steam beta branch carries the DLL
# lsfg-vk is made for (lsfg-vk.dll); a Lossless.dll without these resources can't be used.
SHADER_DLL_NAMES = (LOSSLESS_DLL_FILENAME, "lsfg-vk.dll")
LOSSLESS_BRANCH = "lsfg-vk"
_SHADERS = range(255, 280)        # mipmaps, generate, gamma, delta, alpha, beta (lsfg-vk 1.x src/extract/extract.cpp)
_PERF_SHADERS = range(257, 280)   # their performance-mode versions
_NATIVE_OFFSET, _PERF_OFFSET, _FP32_OFFSET = 49, 49 + 23, 49
_BASE_RESOURCES = {i + _NATIVE_OFFSET for i in _SHADERS} | {i + _PERF_OFFSET for i in _PERF_SHADERS}
REQUIRED_SHADER_RESOURCES = frozenset(_BASE_RESOURCES | {i + _FP32_OFFSET for i in _BASE_RESOURCES})
SPIRV_MAGIC = b"\x03\x02\x23\x07"

# MAKO Renderer's layer. Its name and ENABLE_MAKO/DISABLE_MAKO must stay as built: the layer sets DISABLE_MAKO=1
# around the private Vulkan instance it generates frames on, so it doesn't load into that one too.
MAKO_LAYER_NAME = "VK_LAYER_MAKO_render"
MAKO_LAYER_MANIFEST = Path(".local/share/vulkan/implicit_layer.d/VkLayer_JEDI_MAKO_render.json")
MAKO_LIB_DIR = Path(".local/lib/jedi-mako")
MAKO_LIB_FILENAME = "libmako-render.so"
VKD3D_SHADER_LIB_FILENAME = "libvkd3d-shader.so.1"
MAKO_ENABLE_ENV = "ENABLE_MAKO"
MAKO_DISABLE_ENV = "DISABLE_MAKO"
MAKO_CONFIG_FILENAME = "mako-arm64.toml"
MAKO_CONFIG_VERSION = 2
# The default branch's DirectX shaders translate to FP32 only (MAKO's docs/SCALING.md); FP32 also reads the Vulkan
# shaders of the "lsfg-vk" branch, so it is the one choice that works with either DLL.
MAKO_ALLOW_FP16 = False
# MAKO Decky's limit on waiting for a generated image before presenting the game's own frame.
MAKO_PRESENT_ACQUIRE_TIMEOUT_MS = 50


def _rcdata_resources(data: bytes) -> Dict[int, bytes]:
    """RT_RCDATA resources of a PE32+ file by id, read the way lsfg-vk 1.x reads them (src/extract/dll.cpp)."""
    def u16(offset: int) -> int:
        if offset < 0 or offset + 2 > len(data):
            raise ValueError("truncated file")
        return int.from_bytes(data[offset:offset + 2], "little")

    def u32(offset: int) -> int:
        if offset < 0 or offset + 4 > len(data):
            raise ValueError("truncated file")
        return int.from_bytes(data[offset:offset + 4], "little")

    if u16(0) != 0x5A4D:
        raise ValueError("not a DLL")
    pe = u32(0x3C)
    if u32(pe) != 0x00004550:
        raise ValueError("not a PE file")
    sections, optional_size = u16(pe + 6), u16(pe + 20)
    optional = pe + 24
    if u16(optional) != 0x20B:
        raise ValueError("not a 64-bit DLL")
    rsrc_rva, rsrc_size = u32(optional + 128), u32(optional + 132)
    rsrc = None
    for index in range(sections):
        header = optional + optional_size + 40 * index
        vsize, vaddress, foffset = u32(header + 8), u32(header + 12), u32(header + 20)
        if vaddress <= rsrc_rva <= vaddress + vsize:
            rsrc = rsrc_rva - vaddress + foffset
            break
    if rsrc is None:
        raise ValueError("no resource section")
    if u16(rsrc + 14) < 3:
        raise ValueError("unexpected resource directory")
    table = None
    for entry in range(u16(rsrc + 12) + u16(rsrc + 14)):
        at = rsrc + 16 + 8 * entry
        if u32(at) == 10:   # RT_RCDATA
            if not u32(at + 4) & 0x80000000:
                raise ValueError("unexpected RT_RCDATA entry")
            table = rsrc + (u32(at + 4) & 0x7FFFFFFF)
    if table is None:
        raise ValueError("no RT_RCDATA resources")
    if u16(table + 14) < 1:
        raise ValueError("empty RT_RCDATA directory")
    resources = {}
    for entry in range(u16(table + 12) + u16(table + 14)):
        at = table + 16 + 8 * entry
        if not u32(at + 4) & 0x80000000:
            raise ValueError("unexpected RT_RCDATA entry")
        language = rsrc + (u32(at + 4) & 0x7FFFFFFF)
        if u16(language + 14) < 1:
            raise ValueError("empty language directory")
        if u32(language + 20) & 0x80000000:
            raise ValueError("unexpected language entry")
        leaf = rsrc + (u32(language + 20) & 0x7FFFFFFF)
        offset, size = u32(leaf), u32(leaf + 4)
        if offset < rsrc_rva or offset > rsrc_rva + rsrc_size:
            raise ValueError("resource outside the resource section")
        start = offset - rsrc_rva + rsrc
        if start + size > len(data):
            raise ValueError("resource outside the file")
        resources[u32(at)] = data[start:start + size]
    return resources


def shader_dll_problem(path: Path) -> str:
    """Why lsfg-vk 1.x can't use this DLL (it would close the game at start), or "" when it can."""
    try:
        data = Path(path).read_bytes()
    except OSError as error:
        return f"can't read it ({error.strerror or error})"
    try:
        resources = _rcdata_resources(data)
    except ValueError as error:
        return str(error)
    missing = sorted(REQUIRED_SHADER_RESOURCES - resources.keys())
    if missing:
        return f"{len(missing)} of lsfg-vk's {len(REQUIRED_SHADER_RESOURCES)} shaders are missing"
    if any(not resources[rid].startswith(SPIRV_MAGIC) for rid in REQUIRED_SHADER_RESOURCES):
        return "its shaders aren't the SPIR-V lsfg-vk reads"
    return ""


class ArmLayerService(BaseService):
    FORMAT_VERSION = 1
    MARKER = "# jedi-lsfg-wrapper-format: 1"   # the x86_64 wrapper's marker: either owns ~/.jedi-lsfg
    WRAPPER_TOKEN = f"~/{WRAPPER_FILENAME}"

    def __init__(self, logger=None):
        super().__init__(logger)
        self.wrapper_path = self.user_home / WRAPPER_FILENAME
        self.state_path = self.config_dir / STATE_FILENAME
        self.toml_path = self.config_dir / CONFIG_FILENAME
        self.manifest_path = self.user_home / LAYER_MANIFEST
        self.lib_dir = self.user_home / LAYER_LIB_DIR
        self.lib_path = self.lib_dir / LAYER_LIB_FILENAME
        self.mako_toml_path = self.config_dir / MAKO_CONFIG_FILENAME
        self.mako_manifest_path = self.user_home / MAKO_LAYER_MANIFEST
        self.mako_lib_dir = self.user_home / MAKO_LIB_DIR
        self.mako_lib_path = self.mako_lib_dir / MAKO_LIB_FILENAME
        self.vkd3d_lib_path = self.mako_lib_dir / VKD3D_SHADER_LIB_FILENAME
        self._lock = threading.RLock()

    # ----- state -----

    @staticmethod
    def valid_appid(appid: Any) -> str:
        value = str(appid)
        if not re.fullmatch(r"[1-9][0-9]*", value):
            raise ValueError("Invalid Steam App ID")
        return value

    @staticmethod
    def clamp_multiplier(value: Any) -> int:
        return min(max(int(value), MULTIPLIER_MIN), MULTIPLIER_MAX)

    @staticmethod
    def valid_engine(engine: Any) -> str:
        value = str(engine or "")
        if value not in ENGINES:
            raise ValueError(f"Unknown frame generation engine: {value or 'none'}")
        return value

    def _read_state(self) -> Dict[str, Any]:
        """{"dll": the DLL with lsfg-vk's shaders or "", "mako_dll": the Lossless Scaling DLL for MAKO or "",
        "apps": {appid: {"multiplier", "non_steam", "engine"}}}. A "" DLL holds that engine's games off."""
        empty = {"version": self.FORMAT_VERSION, "dll": "", "mako_dll": "", "apps": {}}
        if not self.state_path.is_file():
            return empty
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self.log.warning(f"[LSFG ARM] ignoring unreadable {self.state_path}: {error}")
            return empty
        if not isinstance(raw, dict) or raw.get("version") != self.FORMAT_VERSION or not isinstance(raw.get("apps"), dict):
            return empty
        apps = {}
        for appid, entry in raw["apps"].items():
            try:
                engine = (entry or {}).get("engine") or ENGINE_LSFG   # games turned on before 2.3.0 used lsfg-vk
                apps[self.valid_appid(appid)] = {
                    "multiplier": self.clamp_multiplier((entry or {}).get("multiplier", MULTIPLIER_MIN)),
                    "non_steam": bool((entry or {}).get("non_steam", False)),
                    "engine": self.valid_engine(engine),
                }
            except (TypeError, ValueError, AttributeError):
                continue
        return {"version": self.FORMAT_VERSION, "dll": str(raw.get("dll") or ""),
                "mako_dll": str(raw.get("mako_dll") or ""), "apps": apps}

    # ----- Lossless.dll / lsfg-vk.dll -----

    def _dll_problem(self, path: Path) -> str:
        """shader_dll_problem, remembered while the file stays the same (the panel asks on every game picked)."""
        try:
            info = path.stat()
        except OSError as error:
            return f"can't read it ({error.strerror or error})"
        key = (str(path), info.st_size, info.st_mtime_ns)
        cache = getattr(self, "_dll_checks", None)
        if cache is None:
            cache = self._dll_checks = {}
        if key not in cache:
            cache[key] = shader_dll_problem(path)
        return cache[key]

    def _shader_dll_candidates(self, library_paths: Iterable[Path]) -> list[Path]:
        found = []
        for library in library_paths:
            folder = Path(library) / LOSSLESS_DIR_RELATIVE
            if not folder.is_dir():
                continue
            for name in SHADER_DLL_NAMES:
                found.extend(path for path in [folder / name, *folder.glob(f"*/{name}")] if path.is_file())
        remembered = self._read_state()["dll"]
        if remembered and Path(remembered).is_file():
            found.append(Path(remembered))
        return list(dict.fromkeys(found))

    def find_shader_dll(self, library_paths: Iterable[Path]) -> tuple[str, str]:
        """(the DLL with lsfg-vk's shaders, "") or ("", why the Lossless Scaling DLLs found can't be used);
        ("", "") when Lossless Scaling isn't installed."""
        problems = []
        for path in self._shader_dll_candidates(library_paths):
            problem = self._dll_problem(path)
            if not problem:
                return str(path), ""
            problems.append(f"{path.name}: {problem}")
        return "", "; ".join(problems)

    def current_dll(self) -> str:
        """The DLL the written lsfg-vk config uses ("" while its games are held off)."""
        with self._lock:
            return self._read_state()["dll"]

    def current_mako_dll(self) -> str:
        """The DLL the written MAKO config uses ("" while its games are held off)."""
        with self._lock:
            return self._read_state()["mako_dll"]

    def lossless_dll(self, library_paths: Iterable[Path]) -> str:
        """The DLL lsfg-vk can read its shaders from, else ""."""
        return self.find_shader_dll(library_paths)[0]

    def find_mako_dll(self, library_paths: Iterable[Path]) -> str:
        """Lossless Scaling's DLL for MAKO, any branch (it reads Vulkan shaders or translates DirectX ones), else "".
        Lossless.dll first: the one MAKO is made for."""
        candidates = self._shader_dll_candidates(library_paths)
        for name in SHADER_DLL_NAMES:
            for path in candidates:
                if path.name == name:
                    return str(path)
        return ""

    # ----- files -----

    @staticmethod
    def _toml_string(value: str) -> str:
        return json.dumps(value)   # a TOML basic string takes JSON's escapes

    @staticmethod
    def _apps_of(state: Dict[str, Any], engine: str) -> list[str]:
        return [appid for appid in sorted(state["apps"], key=int) if state["apps"][appid]["engine"] == engine]

    def _render_toml(self, state: Dict[str, Any]) -> str:
        lines = [
            "# Written by Jedi ReFrameShade4All for lsfg-vk (ARM64). Changes here are replaced.",
            "version = 1",
            "",
            "[global]",
        ]
        if state["dll"]:
            lines.append(f"dll = {self._toml_string(state['dll'])}")
        for appid in self._apps_of(state, ENGINE_LSFG):
            entry = state["apps"][appid]
            lines.extend([
                "",
                "[[game]]",
                f"exe = {self._toml_string(PROFILE_PREFIX + appid)}",
                f"multiplier = {entry['multiplier']}",
                f"flow_scale = {FLOW_SCALE}",
                f"performance_mode = {'true' if PERFORMANCE_MODE else 'false'}",
                f"experimental_present_mode = {self._toml_string(PRESENT_MODE)}",
            ])
        return "\n".join(lines) + "\n"

    def _render_mako_toml(self, state: Dict[str, Any]) -> str:
        """MAKO Renderer's config (format 2, docs/CONFIGURATION-REFERENCE.md): one profile per game, picked by the
        MAKO_PROFILE the wrapper exports."""
        lines = [
            "# Written by Jedi ReFrameShade4All for MAKO Renderer (ARM64). Changes here are replaced.",
            f"version = {MAKO_CONFIG_VERSION}",
            "",
            "[global]",
        ]
        if state["mako_dll"]:
            lines.append(f"dll = {self._toml_string(state['mako_dll'])}")
        lines.append(f"allow_fp16 = {'true' if MAKO_ALLOW_FP16 else 'false'}")
        for appid in self._apps_of(state, ENGINE_MAKO):
            entry = state["apps"][appid]
            profile = self._toml_string(PROFILE_PREFIX + appid)
            lines.extend([
                "",
                "[[profile]]",
                f"name = {profile}",
                f"active_in = [{profile}]",
                "frame_generation_provisioned = true",
                "frame_generation_enabled = true",
                f"multiplier = {entry['multiplier']}",
                f"flow_scale = {FLOW_SCALE}",
                f"performance_mode = {'true' if PERFORMANCE_MODE else 'false'}",
            ])
        return "\n".join(lines) + "\n"

    @staticmethod
    def _game_ids(appid: str) -> list[str]:
        """A shortcut's 64-bit GameID keeps its AppID in the upper half; some launch paths export only that."""
        value = int(appid)
        return [appid, str((value << 32) | 0x02000000)] if value & 0x80000000 else [appid]

    def _render_wrapper(self, state: Dict[str, Any]) -> str:
        # Without a DLL holding lsfg-vk's shaders that layer would close every game at start: its games stay off.
        # MAKO's need Lossless Scaling installed (MAKO itself turns frame generation off when it can't start it).
        lsfg_apps = self._apps_of(state, ENGINE_LSFG) if state["dll"] else []
        mako_apps = self._apps_of(state, ENGINE_MAKO) if state["mako_dll"] else []
        lines = [
            "#!/bin/sh",
            self.MARKER,
            "# Lossless Scaling frame generation (MAKO or lsfg-vk, ARM64) for the games Jedi ReFrameShade4All turned it on for.",
        ]
        if self._apps_of(state, ENGINE_LSFG) and not state["dll"]:
            lines.append("# lsfg-vk off: no Lossless Scaling DLL with lsfg-vk's shaders (Steam beta branch \"lsfg-vk\").")
        if self._apps_of(state, ENGINE_MAKO) and not state["mako_dll"]:
            lines.append("# MAKO off: Lossless Scaling isn't installed.")
        lines.extend([
            "",
            "appid=",
            "engine=",
            'for candidate in "${SteamAppId-}" "${SteamGameId-}" "${STEAM_COMPAT_APP_ID-}" "${UMU_STEAM_GAME_ID-}"; do',
            '  case "$candidate" in',
        ])
        for engine, appids in ((ENGINE_LSFG, lsfg_apps), (ENGINE_MAKO, mako_apps)):
            for appid in appids:
                lines.append(f"    {'|'.join(self._game_ids(appid))}) appid={appid} engine={engine} ;;")
        lines.extend([
            "  esac",
            '  if [ -n "$appid" ]; then break; fi',
            "done",
            f'if [ "$engine" = {ENGINE_LSFG} ]; then',
            f"  LSFG_CONFIG={shlex.quote(str(self.toml_path))}",
            f'  LSFG_PROCESS="{PROFILE_PREFIX}$appid"',
            f"  {ENABLE_ENV}=1",
            f"  export LSFG_CONFIG LSFG_PROCESS {ENABLE_ENV}",
            "  # Gamescope's WSI layer hands the game's frames to gamescope past lsfg-vk, so none are generated",
            "  # (lsfg-vk's troubleshooting guide; the build validated on the AYN Odin 3, razoomnik/lsfg-vk2-arm64-odin3).",
            "  ENABLE_GAMESCOPE_WSI=0; export ENABLE_GAMESCOPE_WSI",
            "  # Another lsfg-vk layer (decky-lsfg-vk) on the same swapchain would generate frames twice.",
        ])
        for name in COMPETING_LSFG_DISABLE_ENVS:
            lines.append(f"  {name}=1; export {name}")
        lines.extend([
            f'elif [ "$engine" = {ENGINE_MAKO} ]; then',
            f"  MAKO_CONFIG={shlex.quote(str(self.mako_toml_path))}",
            f'  MAKO_PROFILE="{PROFILE_PREFIX}$appid"',
            f"  {MAKO_ENABLE_ENV}=1",
            f"  MAKO_VKD3D_SHADER_PATH={shlex.quote(str(self.vkd3d_lib_path))}",
            f"  MAKO_PRESENT_ACQUIRE_TIMEOUT_MS={MAKO_PRESENT_ACQUIRE_TIMEOUT_MS}",
            "  MAKO_DISABLE_HDR_EXPOSURE=1",
            f"  export MAKO_CONFIG MAKO_PROFILE {MAKO_ENABLE_ENV} MAKO_VKD3D_SHADER_PATH MAKO_PRESENT_ACQUIRE_TIMEOUT_MS "
            "MAKO_DISABLE_HDR_EXPOSURE",
            "  # MAKO's own launcher turns gamescope's WSI layer off: both pacing the frames collapses the frame rate.",
            "  DISABLE_GAMESCOPE_WSI=1; ENABLE_GAMESCOPE_WSI=0; export DISABLE_GAMESCOPE_WSI ENABLE_GAMESCOPE_WSI",
            "  # One frame generation layer per swapchain: lsfg-vk's (this plugin's and decky-lsfg-vk's) stay off.",
            f"  {DISABLE_ENV}=1; export {DISABLE_ENV}",
        ])
        for name in COMPETING_LSFG_DISABLE_ENVS:
            lines.append(f"  {name}=1; export {name}")
        lines.extend([
            "fi",
            'exec "$@"',
            "",
        ])
        return "\n".join(lines)

    def _layer_manifest(self) -> str:
        return json.dumps({
            "file_format_version": "1.0.0",
            "layer": {
                "name": LAYER_NAME,
                "type": "GLOBAL",
                "api_version": "1.4.313",
                "library_path": os.path.relpath(self.lib_path, self.manifest_path.parent),
                "implementation_version": "1",
                "description": "Lossless Scaling frame generation (lsfg-vk) for the games Jedi ReFrameShade4All turns it on for",
                "functions": {
                    "vkGetInstanceProcAddr": "layer_vkGetInstanceProcAddr",
                    "vkGetDeviceProcAddr": "layer_vkGetDeviceProcAddr",
                },
                "enable_environment": {ENABLE_ENV: "1"},
                "disable_environment": {DISABLE_ENV: "1"},
            },
        }, indent=2) + "\n"

    def _mako_layer_manifest(self) -> str:
        return json.dumps({
            "file_format_version": "1.2.1",
            "layer": {
                "name": MAKO_LAYER_NAME,
                "description": "MAKO Renderer 4.6.0 (ARM64) for the games Jedi ReFrameShade4All turns it on for",
                "implementation_version": "2",
                "library_path": os.path.relpath(self.mako_lib_path, self.mako_manifest_path.parent),
                "library_arch": "64",
                "type": "GLOBAL",
                "api_version": "1.4.365",
                "instance_extensions": [{"name": "VK_EXT_swapchain_colorspace", "spec_version": "4"}],
                "enable_environment": {MAKO_ENABLE_ENV: "1"},
                "disable_environment": {MAKO_DISABLE_ENV: "1"},
            },
        }, indent=2) + "\n"

    def _wrapper_owned_or_absent(self) -> bool:
        if not self.wrapper_path.exists() and not self.wrapper_path.is_symlink():
            return False
        if self.wrapper_path.is_symlink() or not self.wrapper_path.is_file():
            raise RuntimeError(f"Refusing to replace {self.wrapper_path}: it isn't this plugin's launch wrapper")
        try:
            head = "\n".join(self.wrapper_path.read_text(encoding="utf-8").splitlines()[:8])
        except OSError as error:
            raise RuntimeError(f"Could not read {self.wrapper_path}: {error}") from error
        if self.MARKER not in head:
            raise RuntimeError(f"Refusing to replace {self.wrapper_path}: it isn't this plugin's launch wrapper")
        return True

    def _write_all(self, state: Dict[str, Any]) -> None:
        self._wrapper_owned_or_absent()
        self._ensure_directories()
        # Configs before wrapper: a game that starts in between finds its profile.
        self._write_file(self.toml_path, self._render_toml(state), 0o644)
        self._write_file(self.mako_toml_path, self._render_mako_toml(state), 0o644)
        self._write_file(self.state_path, json.dumps(state, indent=2, sort_keys=True) + "\n", 0o644)
        self._write_file(self.wrapper_path, self._render_wrapper(state), 0o755)

    def layer_installed(self) -> bool:
        return self.lib_path.is_file() and self.manifest_path.is_file()

    def mako_installed(self) -> bool:
        return self.mako_lib_path.is_file() and self.vkd3d_lib_path.is_file() and self.mako_manifest_path.is_file()

    @staticmethod
    def _copy_library(source: Path, destination: Path) -> None:
        """Copies contents only (FEX can refuse copying file metadata), then swaps the file in: a running game keeps
        the library it mapped."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", dir=str(destination.parent))
        os.close(fd)
        try:
            shutil.copyfile(source, temporary)
            os.chmod(temporary, 0o755)
            os.replace(temporary, destination)
        except Exception:
            Path(temporary).unlink(missing_ok=True)
            raise

    def install_layer(self, source: Path) -> None:
        """Installs lsfg-vk's layer library and writes its manifest."""
        with self._lock:
            self._copy_library(source, self.lib_path)
            self._write_file(self.manifest_path, self._layer_manifest(), 0o644)

    def install_mako(self, layer: Path, vkd3d_shader: Path) -> None:
        """Installs MAKO Renderer's layer library and the vkd3d-shader it loads, then writes the layer's manifest."""
        with self._lock:
            self._copy_library(vkd3d_shader, self.vkd3d_lib_path)
            self._copy_library(layer, self.mako_lib_path)
            self._write_file(self.mako_manifest_path, self._mako_layer_manifest(), 0o644)

    # ----- per game -----

    def status(self, appid: str) -> Dict[str, Any]:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            entry = state["apps"].get(normalized)
            owned = self._wrapper_owned_or_absent()
            return {
                "layer_installed": self.layer_installed(),
                "mako_installed": self.mako_installed(),
                "enabled": entry is not None and owned,
                "multiplier": entry["multiplier"] if entry else MULTIPLIER_MIN,
                "engine": entry["engine"] if entry else DEFAULT_ENGINE,
            }

    def enable(self, appid: str, multiplier: Any, non_steam: bool, engine: str, dll: str) -> Dict[str, Any]:
        """Turns the game on with this engine; dll is the one that engine reads (see _read_state)."""
        normalized = self.valid_appid(appid)
        engine = self.valid_engine(engine)
        with self._lock:
            state = self._read_state()
            key = "mako_dll" if engine == ENGINE_MAKO else "dll"
            state[key] = dll or state[key]
            state["apps"][normalized] = {"multiplier": self.clamp_multiplier(multiplier), "non_steam": bool(non_steam),
                                         "engine": engine}
            self._write_all(state)
            return state["apps"][normalized]

    def set_multiplier(self, appid: str, multiplier: Any) -> int:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            entry = state["apps"].get(normalized)
            if entry is None:
                raise RuntimeError("Frame generation is off for this game.")
            entry["multiplier"] = self.clamp_multiplier(multiplier)
            self._write_all(state)
            return entry["multiplier"]

    def set_engine(self, appid: str, engine: str, dll: str) -> Dict[str, Any]:
        """Moves a game that is on to another engine (it applies from the game's next start)."""
        normalized = self.valid_appid(appid)
        engine = self.valid_engine(engine)
        with self._lock:
            state = self._read_state()
            entry = state["apps"].get(normalized)
            if entry is None:
                raise RuntimeError("Frame generation is off for this game.")
            key = "mako_dll" if engine == ENGINE_MAKO else "dll"
            state[key] = dll or state[key]
            entry["engine"] = engine
            self._write_all(state)
            return entry

    def disable(self, appid: str) -> None:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            if state["apps"].pop(normalized, None) is None and not self.wrapper_path.exists():
                return
            self._write_all(state)

    def repair(self, dll: str = "", mako_dll: str = "") -> None:
        """At plugin load: rewrites the wrapper, the configs (with each engine's DLL where it is now, or none, which
        keeps that engine's games off so they start) and the layer manifests."""
        with self._lock:
            state = self._read_state()
            if not state["apps"]:
                return
            state["dll"] = dll
            state["mako_dll"] = mako_dll
            self._write_all(state)
            if self.lib_path.is_file():
                self._write_file(self.manifest_path, self._layer_manifest(), 0o644)
            if self.mako_lib_path.is_file():
                self._write_file(self.mako_manifest_path, self._mako_layer_manifest(), 0o644)

    def uninstall(self) -> None:
        """Leaves a passthrough ~/.jedi-lsfg (launch options that still name it keep working), removes the rest."""
        with self._lock:
            if self._wrapper_owned_or_absent():
                self._write_file(
                    self.wrapper_path,
                    f"#!/bin/sh\n{self.MARKER}\n# Safe passthrough retained for existing Steam launch options.\nexec \"$@\"\n",
                    0o755,
                )
            for path in (self.manifest_path, self.mako_manifest_path, self.toml_path, self.mako_toml_path,
                         self.state_path):
                path.unlink(missing_ok=True)
            shutil.rmtree(self.lib_dir, ignore_errors=True)
            shutil.rmtree(self.mako_lib_dir, ignore_errors=True)

