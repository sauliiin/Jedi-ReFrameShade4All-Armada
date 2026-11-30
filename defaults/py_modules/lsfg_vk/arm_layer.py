"""Frame generation on ARM64 (Armada): lsfg-vk's Vulkan layer built for aarch64, with the user's Lossless.dll.

MAKO FG needs MAKO's x86_64-only host, so ARM64 gets the frame generation Armada's own plugin store ships:
lsfg-vk (MIT, PancakeTAS/lsfg-vk) built for aarch64 by Janleyx/decky-lsfg-vk-for-Ayn-Odin-2. The layer reads its
shaders from Lossless.dll, which comes with Lossless Scaling on Steam (paid).

Same launch option as MAKO on x86_64: `~/.jedi-lsfg` before `%command%` (on Armada before its armada-game-launch,
the order Armada's users found to work). For a game turned on, that wrapper
exports ENABLE_JEDI_LSFG (the layer loads only with it), LSFG_CONFIG and LSFG_PROCESS=jedi-<appid>, the [[game]]
entry of the config this service writes, and ENABLE_GAMESCOPE_WSI=0: in Game Mode gamescope's WSI layer otherwise
takes the frames past lsfg-vk. lsfg-vk rereads the config when it changes, so a new multiplier applies to a running
game.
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
MULTIPLIER_MIN = 2
MULTIPLIER_MAX = 4
# decky-lsfg-vk's defaults for handhelds: optical flow at 80% resolution, lsfg-vk's lighter network.
FLOW_SCALE = 0.8
PERFORMANCE_MODE = True
# lsfg-vk presents in the game's own mode unless told; on Armada frame generation showed up only with FIFO (VSync)
# or Mailbox (armada-os/armada#509, AYN Thor and Odin 3).
PRESENT_MODE = "fifo"
LOSSLESS_DLL_RELATIVE = Path("steamapps") / "common" / "Lossless Scaling" / LOSSLESS_DLL_FILENAME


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

    def _read_state(self) -> Dict[str, Any]:
        empty = {"version": self.FORMAT_VERSION, "dll": "", "apps": {}}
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
                apps[self.valid_appid(appid)] = {
                    "multiplier": self.clamp_multiplier((entry or {}).get("multiplier", MULTIPLIER_MIN)),
                    "non_steam": bool((entry or {}).get("non_steam", False)),
                }
            except (TypeError, ValueError, AttributeError):
                continue
        return {"version": self.FORMAT_VERSION, "dll": str(raw.get("dll") or ""), "apps": apps}

    # ----- Lossless.dll -----

    def lossless_dll(self, library_paths: Iterable[Path]) -> str:
        """Lossless.dll in a Steam library, else the one found last time while it's still there."""
        for library in library_paths:
            candidate = Path(library) / LOSSLESS_DLL_RELATIVE
            if candidate.is_file():
                return str(candidate)
        remembered = self._read_state()["dll"]
        return remembered if remembered and Path(remembered).is_file() else ""

    # ----- files -----

    @staticmethod
    def _toml_string(value: str) -> str:
        return json.dumps(value)   # a TOML basic string takes JSON's escapes

    def _render_toml(self, state: Dict[str, Any]) -> str:
        lines = [
            "# Written by Jedi ReFrameShade4All for lsfg-vk (ARM64). Changes here are replaced.",
            "version = 1",
            "",
            "[global]",
        ]
        if state["dll"]:
            lines.append(f"dll = {self._toml_string(state['dll'])}")
        for appid in sorted(state["apps"], key=int):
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

    @staticmethod
    def _game_ids(appid: str) -> list[str]:
        """A shortcut's 64-bit GameID keeps its AppID in the upper half; some launch paths export only that."""
        value = int(appid)
        return [appid, str((value << 32) | 0x02000000)] if value & 0x80000000 else [appid]

    def _render_wrapper(self, state: Dict[str, Any]) -> str:
        appids = sorted(state["apps"], key=int)
        lines = [
            "#!/bin/sh",
            self.MARKER,
            "# Lossless Scaling frame generation (lsfg-vk, ARM64) for the games Jedi ReFrameShade4All turned it on for.",
            "",
            "appid=",
            'for candidate in "${SteamAppId-}" "${SteamGameId-}" "${STEAM_COMPAT_APP_ID-}" "${UMU_STEAM_GAME_ID-}"; do',
            '  case "$candidate" in',
        ]
        for appid in appids:
            lines.append(f"    {'|'.join(self._game_ids(appid))}) appid={appid} ;;")
        lines.extend([
            "  esac",
            '  if [ -n "$appid" ]; then break; fi',
            "done",
            'if [ -n "$appid" ]; then',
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
        # Config before wrapper: a game that starts in between finds its profile.
        self._write_file(self.toml_path, self._render_toml(state), 0o644)
        self._write_file(self.state_path, json.dumps(state, indent=2, sort_keys=True) + "\n", 0o644)
        self._write_file(self.wrapper_path, self._render_wrapper(state), 0o755)

    def layer_installed(self) -> bool:
        return self.lib_path.is_file() and self.manifest_path.is_file()

    def install_layer(self, source: Path) -> None:
        """Copies the layer library (contents only: FEX can refuse copying file metadata) and writes its manifest."""
        with self._lock:
            self.lib_dir.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=f".{LAYER_LIB_FILENAME}.", dir=str(self.lib_dir))
            os.close(fd)
            try:
                shutil.copyfile(source, temporary)
                os.chmod(temporary, 0o755)
                os.replace(temporary, self.lib_path)   # a running game keeps the library it mapped
            except Exception:
                Path(temporary).unlink(missing_ok=True)
                raise
            self._write_file(self.manifest_path, self._layer_manifest(), 0o644)

    # ----- per game -----

    def status(self, appid: str) -> Dict[str, Any]:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            entry = state["apps"].get(normalized)
            owned = self._wrapper_owned_or_absent()
            return {
                "layer_installed": self.layer_installed(),
                "enabled": entry is not None and owned,
                "multiplier": entry["multiplier"] if entry else MULTIPLIER_MIN,
            }

    def enable(self, appid: str, multiplier: Any, non_steam: bool, dll: str) -> Dict[str, Any]:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            state["dll"] = dll or state["dll"]
            state["apps"][normalized] = {"multiplier": self.clamp_multiplier(multiplier), "non_steam": bool(non_steam)}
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

    def disable(self, appid: str) -> None:
        normalized = self.valid_appid(appid)
        with self._lock:
            state = self._read_state()
            if state["apps"].pop(normalized, None) is None and not self.wrapper_path.exists():
                return
            self._write_all(state)

    def repair(self, dll: str = "") -> None:
        """At plugin load: rewrites the wrapper, the config (with Lossless.dll where it is now) and the layer manifest."""
        with self._lock:
            state = self._read_state()
            if not state["apps"]:
                return
            if dll:
                state["dll"] = dll
            self._write_all(state)
            if self.lib_path.is_file():
                self._write_file(self.manifest_path, self._layer_manifest(), 0o644)

    def uninstall(self) -> None:
        """Leaves a passthrough ~/.jedi-lsfg (launch options that still name it keep working), removes the rest."""
        with self._lock:
            if self._wrapper_owned_or_absent():
                self._write_file(
                    self.wrapper_path,
                    f"#!/bin/sh\n{self.MARKER}\n# Safe passthrough retained for existing Steam launch options.\nexec \"$@\"\n",
                    0o755,
                )
            for path in (self.manifest_path, self.toml_path, self.state_path):
                path.unlink(missing_ok=True)
            shutil.rmtree(self.lib_dir, ignore_errors=True)

