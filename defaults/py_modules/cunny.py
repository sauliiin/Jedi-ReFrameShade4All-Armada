"""CuNNy HQ on the NPU, per game: Vela's universal upscaler layer (VK_LAYER_VELA_npusr, github.com/zrprod9-cmyk/vela,
GPL-3.0), with its highest-quality network only.

The layer's library and manifest come from Vela's release zip, downloaded on the device, and the layer runs the
network through Vela's NPU package (npu_pkg). For a game turned on, ~/.jedi-lsfg exports what Vela's own plugin puts
in the launch options for it: the layer on with the cunny_hq model at half the screen, no sharpening, edge smoothing
before and after the network, no temporal pass, and gamescope's WSI on with its bypass, which lets the layer present
a full-screen image while Steam's per-game resolution has the game render at half the screen. MAKO needs gamescope's
WSI off, so a game runs one of the two.

The layer rereads a live file while the game runs: turning CuNNy off writes sr=off there, and the layer lets the
game's own frames through (still at half the screen, which gamescope scales) until CuNNy is turned on again.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

LIB_DIR = Path(".local/lib/mako-armada")
IMPLICIT_LAYERS_DIR = Path("vulkan/implicit_layer.d")
LAYER_NAME = "VK_LAYER_VELA_npusr"
LIB_FILENAME = "libVkLayer_VELA_npusr.so"
LEGACY_MANIFEST = Path(".local/share/vulkan/implicit_layer.d/VkLayer_MAKO_ARMADA_cunny.json")
MANIFEST = LIB_DIR / "layers" / "sr" / IMPLICIT_LAYERS_DIR / "VkLayer_VELA_npusr.json"
CONFIG_DIR = Path(".config/jedi-lsfg-vk")
STATE_FILENAME = "cunny.json"
STATE_VERSION = 1
LIVE_DIRNAME = "cunny-live"
MODEL = "cunny_hq"
# Vela's CuNNy HQ networks upscale 2x from 540p, 600p and 720p: half of these screens.
SCREENS = {(1920, 1080): "960x540", (1920, 1200): "960x600", (2560, 1440): "1280x720"}
LAYER_RES = {"960x540": "540p", "960x600": "600p", "1280x720": "720p"}   # VELA_NPUSR_RES's names for them
SHARPNESS = "0"     # no sharpening on top of the network
EDGE_AA = "2"       # edge smoothing before and after the network
TEMPORAL = "0"      # no temporal anti-shimmer pass
UNSUPPORTED_SCREEN = "CuNNy HQ needs a 1920×1080, 1920×1200 or 2560×1440 screen."


def resolution_for(sizes: Iterable) -> Optional[str]:
    """The game resolution for the first supported screen among `sizes` ((width, height), either way round)."""
    for size in sizes:
        try:
            width, height = (int(value) for value in size)
        except (TypeError, ValueError):
            continue
        resolution = SCREENS.get((max(width, height), min(width, height)))
        if resolution:
            return resolution
    return None


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    """Temporary name, then a rename: a running game never reads half a file, and keeps a library it mapped."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def write_layer_manifest(path: Path, manifest: dict, library: Path) -> None:
    manifest["layer"]["library_path"] = os.path.relpath(library, path.parent)
    _write_atomic(path, (json.dumps(manifest, indent=2) + "\n").encode(), 0o644)


def install_vela_layer(vela_zip: Path, name: str, lib_path: Path, manifest_path: Path) -> None:
    with zipfile.ZipFile(vela_zip) as archive:
        try:
            library = archive.read(f"upscale/assets/npu/{lib_path.name}")
            manifest = json.loads(archive.read(f"upscale/assets/npu/{manifest_path.name}"))
        except KeyError as error:
            raise RuntimeError(f"Vela's zip is missing a layer file ({error}).") from None
    layer = manifest.get("layer") if isinstance(manifest, dict) else None
    if not isinstance(layer, dict) or layer.get("name") != name or not library.startswith(b"\x7fELF"):
        raise RuntimeError(f"Invalid Vela Vulkan layer: {name}")
    _write_atomic(lib_path, library, 0o755)
    write_layer_manifest(manifest_path, manifest, lib_path)


def prepend_layer_path(directory: Path) -> list[str]:
    """Use one directory per layer to control their order without changing Vulkan's default search paths."""
    quoted = shlex.quote(str(directory))
    data_dir = shlex.quote(str(directory.parent.parent))
    return [
        # Steam Runtime can import layers from the host's XDG_DATA_DIRS.
        f'XDG_DATA_DIRS={data_dir}:"${{XDG_DATA_DIRS:-/usr/local/share:/usr/share}}"',
        "export XDG_DATA_DIRS",
        'if [ -n "${VK_IMPLICIT_LAYER_PATH-}" ]; then',
        f'  VK_IMPLICIT_LAYER_PATH={quoted}:"$VK_IMPLICIT_LAYER_PATH"; export VK_IMPLICIT_LAYER_PATH',
        "else",
        f'  VK_ADD_IMPLICIT_LAYER_PATH={quoted}"${{VK_ADD_IMPLICIT_LAYER_PATH:+:$VK_ADD_IMPLICIT_LAYER_PATH}}"',
        "  export VK_ADD_IMPLICIT_LAYER_PATH",
        "fi",
    ]


class Cunny:
    def __init__(self, home: Path, logger, lock):
        self.home = Path(home)
        self.log = logger
        self._lock = lock   # MakoLayer's: both write ~/.jedi-lsfg
        self.lib_path = self.home / LIB_DIR / LIB_FILENAME
        self.manifest_path = self.home / MANIFEST
        self.legacy_manifest = self.home / LEGACY_MANIFEST
        self.state_path = self.home / CONFIG_DIR / STATE_FILENAME
        self.live_dir = self.home / CONFIG_DIR / LIVE_DIRNAME

    @staticmethod
    def _valid_appid(appid: Any) -> str:
        value = str(appid)
        if not re.fullmatch(r"[1-9][0-9]*", value):
            raise ValueError("Invalid Steam App ID")
        return value

    # ----- state: {"version", "vela": the Vela release the layer is from, "apps": {appid: entry}} -----

    def _read_state(self) -> Dict[str, Any]:
        empty = {"version": STATE_VERSION, "vela": "", "apps": {}}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty
        except (OSError, ValueError) as error:
            self.log.warning(f"[CuNNy] ignoring unreadable {self.state_path}: {error}")
            return empty
        if not isinstance(raw, dict) or raw.get("version") != STATE_VERSION or not isinstance(raw.get("apps"), dict):
            return empty
        apps = {}
        for appid, entry in raw["apps"].items():
            if not isinstance(entry, dict) or entry.get("resolution") not in LAYER_RES:
                continue
            try:
                apps[self._valid_appid(appid)] = {
                    "resolution": entry["resolution"],
                    "previous_resolution": str(entry.get("previous_resolution") or ""),
                    "non_steam": bool(entry.get("non_steam", False)),
                }
            except ValueError:
                continue
        return {"version": STATE_VERSION, "vela": str(raw.get("vela") or ""), "apps": apps}

    def _write_state(self, state: Dict[str, Any]) -> None:
        _write_atomic(self.state_path, (json.dumps(state, indent=2, sort_keys=True) + "\n").encode(), 0o644)

    # ----- the layer -----

    def layer_version(self) -> str:
        """The Vela release the installed layer comes from, or "" when it isn't installed."""
        with self._lock:
            if not (self.lib_path.is_file() and (self.manifest_path.is_file() or self.legacy_manifest.is_file())):
                return ""
            return self._read_state()["vela"] or "?"

    def install_layer(self, vela_zip: Path, vela_version: str) -> None:
        """The layer's library and manifest from a Vela release zip; the manifest points at the library here."""
        with self._lock:
            install_vela_layer(vela_zip, LAYER_NAME, self.lib_path, self.manifest_path)
            state = self._read_state()
            state["vela"] = vela_version
            self._write_state(state)
        self.log.info(f"[CuNNy] layer from Vela {vela_version} installed")

    def migrate_manifest(self) -> None:
        with self._lock:
            if self.legacy_manifest.is_file() and not self.manifest_path.is_file() and self.lib_path.is_file():
                manifest = json.loads(self.legacy_manifest.read_text(encoding="utf-8"))
                write_layer_manifest(self.manifest_path, manifest, self.lib_path)

    def remove_legacy_manifest(self) -> None:
        if self.manifest_path.is_file():
            self.legacy_manifest.unlink(missing_ok=True)

    # ----- per game -----

    def status(self, appid: str) -> Dict[str, Any]:
        with self._lock:
            entry = self._read_state()["apps"].get(self._valid_appid(appid))
        return {"enabled": entry is not None, "resolution": entry["resolution"] if entry else ""}

    def _write_live(self, appid: str, resolution: Optional[str]) -> None:
        lines = ["# Written by Mako-Armada: CuNNy's switch for a running game."]
        if resolution:
            lines += [f"sr={MODEL}", f"res={LAYER_RES[resolution]}", f"temporal={TEMPORAL}", f"sharp={SHARPNESS}",
                      f"edgeaa={EDGE_AA}"]
        else:
            lines.append("sr=off")
        _write_atomic(self.live_dir / f"{appid}.ini", ("\n".join(lines) + "\n").encode(), 0o644)

    def enable(self, appid: str, resolution: str, previous_resolution: str, non_steam: bool) -> None:
        """Turns CuNNy on for a game (the caller then rewrites ~/.jedi-lsfg). `previous_resolution` is Steam's
        resolution for it before, which turning it off gives back."""
        normalized = self._valid_appid(appid)
        if resolution not in LAYER_RES:
            raise ValueError(f"No CuNNy HQ network for {resolution}")
        with self._lock:
            state = self._read_state()
            old = state["apps"].get(normalized)
            if old:   # already on: keep what Steam had before the first time
                previous_resolution = old["previous_resolution"]
            state["apps"][normalized] = {
                "resolution": resolution,
                "previous_resolution": "" if previous_resolution in LAYER_RES else str(previous_resolution or ""),
                "non_steam": bool(non_steam),
            }
            self._write_live(normalized, resolution)
            self._write_state(state)

    def disable(self, appid: str) -> Optional[str]:
        """Turns CuNNy off for a game; a running one lets its frames through at once. Returns Steam's resolution for
        it before CuNNy ("" for Steam's default), or None when it wasn't on."""
        normalized = self._valid_appid(appid)
        with self._lock:
            state = self._read_state()
            entry = state["apps"].pop(normalized, None)
            if entry is None:
                return None
            self._write_live(normalized, None)
            self._write_state(state)
            return entry["previous_resolution"]

    def wrapper_games(self) -> Dict[str, list]:
        """~/.jedi-lsfg's lines for each game turned on; none while the layer isn't installed, so the games start
        without it."""
        with self._lock:
            if not (self.lib_path.is_file() and self.manifest_path.is_file()):
                return {}
            apps = self._read_state()["apps"]
        games = {}
        for appid, entry in apps.items():
            settings = [
                ("VELA_NPUSR", "1"),
                ("VELA_NPUSR_MODEL", MODEL),
                ("VELA_NPUSR_RES", LAYER_RES[entry["resolution"]]),
                ("VELA_NPUSR_SHARP", SHARPNESS),
                ("VELA_NPUSR_EDGEAA", EDGE_AA),
                ("VELA_NPUSR_TEMPORAL", TEMPORAL),
                ("VELA_NPUSR_LIVE_FILE", str(self.live_dir / f"{appid}.ini")),
                ("ENABLE_GAMESCOPE_WSI", "1"),
                ("GAMESCOPE_WSI_FORCE_BYPASS", "1"),
            ]
            games[appid] = [
                f"# CuNNy HQ on the NPU, from {entry['resolution']} (Steam's resolution for the game) to the screen.",
                *(f"{name}={shlex.quote(value)}" for name, value in settings),
                "export " + " ".join(name for name, _ in settings),
                "unset DISABLE_GAMESCOPE_WSI",
                *prepend_layer_path(self.manifest_path.parent),
            ]
        return games

    def uninstall(self) -> None:
        with self._lock:
            self.manifest_path.unlink(missing_ok=True)
            self.legacy_manifest.unlink(missing_ok=True)
            self.lib_path.unlink(missing_ok=True)
            try:
                self.lib_path.parent.rmdir()
            except OSError:
                pass
            self.state_path.unlink(missing_ok=True)
            shutil.rmtree(self.live_dir, ignore_errors=True)
