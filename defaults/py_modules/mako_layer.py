"""MAKO frame generation on Armada (ARM64), one target FPS per game.

MAKO Renderer 4.6.0 (GPL-3.0-or-later, github.com/eugeniosegala/MAKO) is the last MAKO release before MAKO FG, whose
model runs in a closed x86_64-only host. Its Vulkan layer runs Lossless Scaling's frame generation model, read from
the DLL of the user's Lossless Scaling (Steam, paid). It is built for aarch64 from unmodified source by
tools/mako-arm64/build.sh, with vkd3d-shader 1.19 (LGPL-2.1-or-later): the DLL of Lossless Scaling's default branch
has DirectX shaders only, and MAKO translates them (FP32) with it. When frame generation can't start, MAKO keeps
presenting the game's own frames and the game runs on.

The launch option is `~/.jedi-lsfg` before `%command%` (on Armada right before its armada-game-launch). For a game
turned on, that wrapper exports ENABLE_MAKO, MAKO_CONFIG and MAKO_PROFILE=jedi-<appid>, and turns gamescope's WSI
layer and other lsfg-vk layers off. It also dispatches the selected upscaler. MAKO rereads its
config while the game runs (an unreadable one keeps the last), so a new target FPS reaches a running game. Every file
is written to a temporary name and renamed into place, so a running game never reads half a file or a half-copied
library.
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
from typing import Any, Callable, Dict, Iterable, Optional

# Launch options that name ~/.jedi-lsfg (2.x and the x86_64 plugin wrote it too) keep working, so its name stays.
WRAPPER_FILENAME = ".jedi-lsfg"
WRAPPER_TOKEN = f"~/{WRAPPER_FILENAME}"
WRAPPER_MARKER = "# jedi-lsfg-wrapper-format: 1"   # only a ~/.jedi-lsfg with it is replaced
CONFIG_DIR = Path(".config/jedi-lsfg-vk")
STATE_FILENAME = "arm-lsfg.json"
STATE_VERSION = 2
CONFIG_FILENAME = "mako-arm64.toml"
CONFIG_VERSION = 2
PROFILE_PREFIX = "jedi-"

# The layer's name and ENABLE_MAKO/DISABLE_MAKO must stay as built: the layer sets DISABLE_MAKO=1 around the private
# Vulkan instance it generates frames on, so it doesn't load into that one too.
LAYER_NAME = "VK_LAYER_MAKO_render"
LAYER_MANIFEST = Path(".local/share/vulkan/implicit_layer.d/VkLayer_JEDI_MAKO_render.json")
LIB_DIR = Path(".local/lib/jedi-mako")
LIB_FILENAME = "libmako-render.so"
VKD3D_SHADER_FILENAME = "libvkd3d-shader.so.1"
ENABLE_ENV = "ENABLE_MAKO"
DISABLE_ENV = "DISABLE_MAKO"
# lsfg-vk layers (Armada's Decky LSFG-VK) on the same swapchain would generate frames twice.
COMPETING_DISABLE_ENVS = ("DISABLE_LSFG", "DISABLE_LSFGVK")

# The default branch's DirectX shaders translate to FP32 only (MAKO's docs/SCALING.md).
ALLOW_FP16 = False
# MAKO Decky's limit on waiting for a generated image before presenting the game's own frame.
PRESENT_ACQUIRE_TIMEOUT_MS = 50

# Below 60 generated frames are too sparse to look smooth; above 120 MAKO only adds FIFO backpressure on these panels.
TARGET_FPS_MIN = 60
TARGET_FPS_MAX = 120


def profile_settings(target_fps: int) -> Dict[str, Any]:
    """MAKO's Fractional Adaptive policy for this target: the gap to the target is filled with a changing mix of real
    and generated frames (1.1x, 1.2x... 2.2x...), never above 4x, and a game at or above the target runs native."""
    return {
        "frame_generation_provisioned": True,
        "frame_generation_enabled": True,
        "adaptive": True,
        "target_fps": target_fps,
        # No real-frame cap: native FPS above the target is shown as it is.
        "base_fps_cap": 0,
        "adaptive_max_multiplier": 4,
        # Off selects Fractional Adaptive (Steady caps the base at half the target and uses integer steps only).
        "adaptive_auto_base_fps_cap": False,
        "adaptive_fractional_real_frame_priority": "auto",
        # Smooth Cadence can hold an integer multiplier and adds input lag.
        "adaptive_stable_cadence": False,
        "adaptive_target_refresh_rate": False,
        # Generated frames hide a scene that gets lighter; native cadence is sampled every 3 s to find it.
        "dynamic_cadence_recovery": True,
        "dynamic_cadence_probe_interval_seconds": 3.0,
        "gpu_headroom_percent": 0,
        # Optical flow at 80% resolution with the lighter network: the cheaper choice on handhelds.
        "flow_scale": 0.8,
        "performance_mode": True,
    }


LOSSLESS_DIR = Path("steamapps") / "common" / "Lossless Scaling"
# Lossless.dll first (the default branch, the one MAKO is made for), then the "lsfg-vk" beta branch's DLL.
LOSSLESS_DLL_NAMES = ("Lossless.dll", "lsfg-vk.dll")

# What 2.2.x-2.3.x installed for lsfg-vk, the other engine they had.
LEGACY_FILES = (
    Path(".local/share/vulkan/implicit_layer.d/VkLayer_JEDI_LS_frame_generation.json"),
    CONFIG_DIR / "lsfg-vk.toml",
)
LEGACY_DIRS = (Path(".local/lib/jedi-lsfg"),)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value)   # a TOML basic string takes JSON's escapes
    if isinstance(value, (int, float)):
        return repr(value)
    raise TypeError(f"no TOML form for {value!r}")


class MakoLayer:
    def __init__(self, home: Path, logger):
        self.home = Path(home)
        self.log = logger
        self.wrapper_path = self.home / WRAPPER_FILENAME
        self.config_dir = self.home / CONFIG_DIR
        self.state_path = self.config_dir / STATE_FILENAME
        self.config_path = self.config_dir / CONFIG_FILENAME
        self.manifest_path = self.home / LAYER_MANIFEST
        self.lib_dir = self.home / LIB_DIR
        self.lib_path = self.lib_dir / LIB_FILENAME
        self.vkd3d_path = self.lib_dir / VKD3D_SHADER_FILENAME
        self._lock = threading.RLock()
        self.cunny_games: Optional[Callable[[], Dict[str, list]]] = None
        self.vela_fg_games: Optional[Callable[..., Dict[str, list]]] = None
        self.optiscaler_games: Optional[Callable[[], Dict[str, list]]] = None

    # ----- values -----

    @staticmethod
    def valid_appid(appid: Any) -> str:
        value = str(appid)
        if not re.fullmatch(r"[1-9][0-9]*", value):
            raise ValueError("Invalid Steam App ID")
        return value

    @staticmethod
    def clamp_target_fps(value: Any) -> int:
        return min(max(int(value), TARGET_FPS_MIN), TARGET_FPS_MAX)

    # ----- state: {"version", "dll": the Lossless Scaling DLL or "" (games held off), "apps": {appid: entry}} -----

    def _read_state(self) -> Dict[str, Any]:
        empty = {"version": STATE_VERSION, "dll": "", "apps": {}}
        if not self.state_path.is_file():
            return empty
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self.log.warning(f"[MAKO] ignoring unreadable {self.state_path}: {error}")
            return empty
        if not isinstance(raw, dict) or not isinstance(raw.get("apps"), dict):
            return empty
        if raw.get("version") == 1:
            # 2.2.x-2.3.x: each game ran MAKO or lsfg-vk; every game is MAKO now, at its MAKO target (60 if it had none).
            dll = raw.get("mako_dll")
        elif raw.get("version") == STATE_VERSION:
            dll = raw.get("dll")
        else:
            return empty
        apps = {}
        for appid, entry in raw["apps"].items():
            try:
                entry = entry if isinstance(entry, dict) else {}
                apps[self.valid_appid(appid)] = {
                    "target_fps": self.clamp_target_fps(entry.get("target_fps", TARGET_FPS_MIN)),
                    "non_steam": bool(entry.get("non_steam", False)),
                }
            except (TypeError, ValueError):
                continue
        return {"version": STATE_VERSION, "dll": str(dll or ""), "apps": apps}

    # ----- Lossless Scaling -----

    def find_dll(self, library_paths: Iterable[Path]) -> str:
        """Lossless Scaling's DLL in a Steam library, else the one used last if it is still there, else ""."""
        found = []
        for library in library_paths:
            folder = Path(library) / LOSSLESS_DIR
            if not folder.is_dir():
                continue
            for name in LOSSLESS_DLL_NAMES:
                found.extend(path for path in [folder / name, *sorted(folder.glob(f"*/{name}"))] if path.is_file())
        for name in LOSSLESS_DLL_NAMES:
            for path in found:
                if path.name == name:
                    return str(path)
        remembered = self.current_dll()
        return remembered if remembered and Path(remembered).is_file() else ""

    def current_dll(self) -> str:
        """The DLL the written config uses ("" while games are held off)."""
        with self._lock:
            return self._read_state()["dll"]

    # ----- files -----

    def _write_file(self, path: Path, content: str, mode: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    @staticmethod
    def _copy_library(source: Path, destination: Path) -> None:
        """Copies contents only (FEX can refuse copying file metadata), then renames into place: a running game keeps
        the library it mapped."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", dir=str(destination.parent))
        os.close(fd)
        try:
            shutil.copyfile(source, temporary)
            os.chmod(temporary, 0o755)
            os.replace(temporary, destination)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def _render_config(self, state: Dict[str, Any]) -> str:
        """MAKO Renderer's config, format 2 (docs/CONFIGURATION-REFERENCE.md): one profile per game, picked by the
        MAKO_PROFILE the wrapper exports."""
        lines = [
            "# Written by Mako-Armada. Changes here are replaced.",
            f"version = {CONFIG_VERSION}",
            "",
            "[global]",
        ]
        if state["dll"]:
            lines.append(f"dll = {_toml_value(state['dll'])}")
        lines.append(f"allow_fp16 = {_toml_value(ALLOW_FP16)}")
        for appid in sorted(state["apps"], key=int):
            profile = _toml_value(PROFILE_PREFIX + appid)
            lines.extend(["", "[[profile]]", f"name = {profile}", f"active_in = [{profile}]"])
            for key, value in profile_settings(state["apps"][appid]["target_fps"]).items():
                lines.append(f"{key} = {_toml_value(value)}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _game_ids(appid: str) -> list[str]:
        """A shortcut's 64-bit GameID keeps its AppID in the upper half; some launch paths export only that."""
        value = int(appid)
        return [appid, str((value << 32) | 0x02000000)] if value & 0x80000000 else [appid]

    def _render_wrapper(self, state: Dict[str, Any]) -> str:
        optiscaler = self.optiscaler_games() if self.optiscaler_games else {}
        cunny = {appid: lines for appid, lines in (self.cunny_games() if self.cunny_games else {}).items()
                 if appid not in optiscaler}
        vela_fg = self.vela_fg_games(cunny) if self.vela_fg_games else {}
        vela = {appid: [*vela_fg.get(appid, []), *cunny.get(appid, [])]
                for appid in vela_fg.keys() | cunny.keys() if appid not in optiscaler}
        # Vela keeps Gamescope WSI available. An old MAKO profile cannot override it.
        mako = sorted(state["apps"].keys() - vela.keys(), key=int) if state["dll"] else []
        lines = ["#!/bin/sh", WRAPPER_MARKER,
                 "# Frame generation and upscaling for the selected games."]
        if state["apps"] and not state["dll"]:
            lines.append("# MAKO is off: Lossless Scaling isn't installed.")
        lines.extend([
            "",
            "appid=",
            'for candidate in "${SteamAppId-}" "${SteamGameId-}" "${STEAM_COMPAT_APP_ID-}" "${UMU_STEAM_GAME_ID-}"; do',
            '  case "$candidate" in',
        ])
        for appid in sorted(set(mako) | vela.keys() | optiscaler.keys(), key=int):
            lines.append(f"    {'|'.join(self._game_ids(appid))}) appid={appid} ;;")
        lines.extend([
            "  esac",
            '  if [ -n "$appid" ]; then break; fi',
            "done",
        ])
        if mako or vela:
            lines.append('case "$appid" in')
        if mako:
            lines.extend([
                f"  {'|'.join(mako)})",
                f"    MAKO_CONFIG={shlex.quote(str(self.config_path))}",
                f'    MAKO_PROFILE="{PROFILE_PREFIX}$appid"',
                f"    {ENABLE_ENV}=1",
                f"    MAKO_VKD3D_SHADER_PATH={shlex.quote(str(self.vkd3d_path))}",
                f"    MAKO_PRESENT_ACQUIRE_TIMEOUT_MS={PRESENT_ACQUIRE_TIMEOUT_MS}",
                "    MAKO_DISABLE_HDR_EXPOSURE=1",
                f"    export MAKO_CONFIG MAKO_PROFILE {ENABLE_ENV} MAKO_VKD3D_SHADER_PATH MAKO_PRESENT_ACQUIRE_TIMEOUT_MS "
                "MAKO_DISABLE_HDR_EXPOSURE",
                "    # MAKO's own launcher turns gamescope's WSI layer off: in Game Mode it otherwise takes the game's",
                "    # frames past the frame generation layer, and both pacing the frames collapses the frame rate.",
                "    DISABLE_GAMESCOPE_WSI=1; ENABLE_GAMESCOPE_WSI=0; export DISABLE_GAMESCOPE_WSI ENABLE_GAMESCOPE_WSI",
                "    # One frame generation layer per swapchain: lsfg-vk's stay off.",
            ])
            for name in COMPETING_DISABLE_ENVS:
                lines.append(f"    {name}=1; export {name}")
            lines.append("    ;;")
        for appid in sorted(vela, key=int):
            lines.append(f"  {appid})")
            lines.extend(f"    {line}" for line in vela[appid])
            lines.append("    ;;")
        if mako or vela:
            lines.append("esac")
        if optiscaler:
            lines.append('case "$appid" in')
            for appid, launch in sorted(optiscaler.items(), key=lambda item: int(item[0])):
                lines.append(f"  {appid})")
                lines.extend(f"    {line}" for line in launch)
                lines.append("    ;;")
            lines.append("esac")
        lines.extend(['exec "$@"', ""])
        return "\n".join(lines)

    def _render_manifest(self) -> str:
        return json.dumps({
            "file_format_version": "1.2.1",
            "layer": {
                "name": LAYER_NAME,
                "description": "MAKO Renderer 4.6.0 (ARM64) for the games Mako-Armada turns it on for",
                "implementation_version": "2",
                "library_path": os.path.relpath(self.lib_path, self.manifest_path.parent),
                "library_arch": "64",
                "type": "GLOBAL",
                "api_version": "1.4.365",
                "instance_extensions": [{"name": "VK_EXT_swapchain_colorspace", "spec_version": "4"}],
                "enable_environment": {ENABLE_ENV: "1"},
                "disable_environment": {DISABLE_ENV: "1"},
            },
        }, indent=2) + "\n"

    def _wrapper_is_ours(self) -> bool:
        """False when there is no ~/.jedi-lsfg; raises when there is one this plugin didn't write."""
        if not self.wrapper_path.exists() and not self.wrapper_path.is_symlink():
            return False
        refusal = f"Refusing to replace {self.wrapper_path}: it isn't this plugin's launch wrapper"
        if self.wrapper_path.is_symlink() or not self.wrapper_path.is_file():
            raise RuntimeError(refusal)
        try:
            head = "\n".join(self.wrapper_path.read_text(encoding="utf-8").splitlines()[:8])
        except (OSError, UnicodeDecodeError) as error:
            raise RuntimeError(f"Could not read {self.wrapper_path}: {error}") from error
        if WRAPPER_MARKER not in head:
            raise RuntimeError(refusal)
        return True

    def _write_all(self, state: Dict[str, Any]) -> None:
        self._wrapper_is_ours()
        # Config before wrapper: a game that starts in between finds its profile.
        self._write_file(self.config_path, self._render_config(state), 0o644)
        self._write_file(self.state_path, json.dumps(state, indent=2, sort_keys=True) + "\n", 0o644)
        self._write_file(self.wrapper_path, self._render_wrapper(state), 0o755)

    def enabled_apps(self) -> list:
        with self._lock:
            return sorted(self._read_state()["apps"], key=int)

    def refresh_wrapper(self) -> None:
        """Rewrites ~/.jedi-lsfg after the upscaler selection changes."""
        with self._lock:
            state = self._read_state()
            if (state["apps"] or self.wrapper_path.exists() or (self.cunny_games and self.cunny_games())
                    or (self.vela_fg_games and self.vela_fg_games())
                    or (self.optiscaler_games and self.optiscaler_games())):
                self._write_all(state)

    def installed(self) -> bool:
        return self.lib_path.is_file() and self.vkd3d_path.is_file() and self.manifest_path.is_file()

    def install(self, layer: Path, vkd3d_shader: Path) -> None:
        """Installs the layer library and the vkd3d-shader it loads, then its manifest."""
        with self._lock:
            self._copy_library(vkd3d_shader, self.vkd3d_path)
            self._copy_library(layer, self.lib_path)
            self._write_file(self.manifest_path, self._render_manifest(), 0o644)

    # ----- per game -----

    def status(self, appid: str) -> Dict[str, Any]:
        normalized = self.valid_appid(appid)
        with self._lock:
            entry = self._read_state()["apps"].get(normalized)
            return {
                "installed": self.installed(),
                "enabled": entry is not None and self._wrapper_is_ours(),
                "target_fps": entry["target_fps"] if entry else TARGET_FPS_MIN,
            }

    def enable(self, appid: str, target_fps: Any, non_steam: bool, dll: str) -> Dict[str, Any]:
        normalized = self.valid_appid(appid)
        entry = {"target_fps": self.clamp_target_fps(target_fps), "non_steam": bool(non_steam)}
        with self._lock:
            state = self._read_state()
            state["dll"] = dll or state["dll"]
            state["apps"][normalized] = entry
            self._write_all(state)
            return entry

    def set_target_fps(self, appid: str, target_fps: Any) -> Dict[str, Any]:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            entry = state["apps"].get(normalized)
            if entry is None:
                raise RuntimeError("Frame generation is off for this game.")
            entry["target_fps"] = self.clamp_target_fps(target_fps)
            self._write_all(state)
            return entry

    def disable(self, appid: str) -> None:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            if state["apps"].pop(normalized, None) is None and not self.wrapper_path.exists():
                return
            self._write_all(state)

    def repair(self, dll: str) -> None:
        """At plugin load, and when Lossless Scaling turns up or moves: rewrites the state (2.x's included), config,
        wrapper and manifest with the DLL where it is now, or none, which holds the games off so they start."""
        with self._lock:
            state = self._read_state()
            if not state["apps"]:
                return
            state["dll"] = dll
            self._write_all(state)
            if self.lib_path.is_file():
                self._write_file(self.manifest_path, self._render_manifest(), 0o644)

    def remove_legacy(self) -> None:
        """Deletes 2.2.x-2.3.x's lsfg-vk layer and config: its games run MAKO now."""
        for relative in LEGACY_FILES:
            path = self.home / relative
            if path.exists() or path.is_symlink():
                path.unlink(missing_ok=True)
                self.log.info(f"[MAKO] removed {path}")
        for relative in LEGACY_DIRS:
            path = self.home / relative
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
                self.log.info(f"[MAKO] removed {path}")

    def uninstall(self) -> None:
        """Leaves a passthrough ~/.jedi-lsfg (launch options that still name it keep working), removes the rest."""
        with self._lock:
            if self._wrapper_is_ours():
                self._write_file(
                    self.wrapper_path,
                    f"#!/bin/sh\n{WRAPPER_MARKER}\n# Passthrough kept for launch options that still name it.\nexec \"$@\"\n",
                    0o755,
                )
            for path in (self.manifest_path, self.config_path, self.state_path):
                path.unlink(missing_ok=True)
            shutil.rmtree(self.lib_dir, ignore_errors=True)
            self.remove_legacy()
