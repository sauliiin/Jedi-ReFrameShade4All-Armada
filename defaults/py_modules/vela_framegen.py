"""Vela's Vulkan NPU frame generator and its per-game live settings."""

from pathlib import Path
import re
import shlex
import shutil

from cunny import CONFIG_DIR, IMPLICIT_LAYERS_DIR, LIB_DIR, _write_atomic, install_vela_layer, prepend_layer_path
from mako_layer import MakoLayer, TARGET_FPS_MIN


LAYER_NAME = "VK_LAYER_VELA_npufg"


class VelaFrameGen:
    def __init__(self, home: Path, lock):
        self.lib_path = home / LIB_DIR / "libVkLayer_VELA_npufg.so"
        self.manifest = home / LIB_DIR / "layers" / "fg" / IMPLICIT_LAYERS_DIR / "VkLayer_VELA_npufg.json"
        self.version_path = self.manifest.parents[2] / "version"
        self.live_dir = home / CONFIG_DIR / "vela-fg-live"
        self.lock = lock

    def layer_version(self) -> str:
        if not self.lib_path.is_file() or not self.manifest.is_file():
            return ""
        try:
            return self.version_path.read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            return ""

    def install_layer(self, archive: Path, version: str) -> None:
        with self.lock:
            install_vela_layer(archive, LAYER_NAME, self.lib_path, self.manifest)
            _write_atomic(self.version_path, f"{version}\n".encode("ascii"), 0o644)

    def _live_path(self, appid: str) -> Path:
        return self.live_dir / f"{MakoLayer.valid_appid(appid)}.ini"

    def status(self, appid: str) -> dict:
        path = self._live_path(appid)
        try:
            lines = dict(line.split("=", 1) for line in path.read_text(encoding="ascii").splitlines() if "=" in line)
            return {"enabled": lines.get("fg") == "1",
                    "target_fps": MakoLayer.clamp_target_fps(lines.get("target_fps", TARGET_FPS_MIN))}
        except (OSError, ValueError, TypeError):
            return {"enabled": False, "target_fps": TARGET_FPS_MIN}

    def set(self, appid: str, on: bool, target_fps=None) -> dict:
        with self.lock:
            if target_fps is None:
                target_fps = self.status(appid)["target_fps"]
            fps = MakoLayer.clamp_target_fps(target_fps)
            data = f"fg={int(on)}\ntarget_fps={fps}\nlowfps_guard=1\n"
            _write_atomic(self._live_path(appid), data.encode("ascii"), 0o644)
            return {"enabled": on, "target_fps": fps}

    def enabled_apps(self) -> set[str]:
        return {file.stem for file in self.live_dir.glob("*.ini")
                if re.fullmatch(r"[1-9][0-9]*", file.stem) and self.status(file.stem)["enabled"]}

    def wrapper_games(self, standby=()) -> dict[str, list[str]]:
        with self.lock:
            if not self.layer_version():
                return {}
            active = self.enabled_apps()
            games = {}
            for appid in active | set(standby):
                live = shlex.quote(str(self._live_path(appid)))
                log = shlex.quote(str(self.live_dir / f"{appid}.log"))
                lines = [
                    f"VELA_NPUFG=1 VELA_NPUFG_ASYNC=1 VELA_NPUFG_LIVE_FILE={live} VELA_NPUFG_LOG_FILE={log}",
                    "export VELA_NPUFG VELA_NPUFG_ASYNC VELA_NPUFG_LIVE_FILE VELA_NPUFG_LOG_FILE",
                    *prepend_layer_path(self.manifest.parent),
                ]
                if appid in active:
                    lines.insert(0, "export DISABLE_MAKO=1 DISABLE_LSFG=1 DISABLE_LSFGVK=1 RP6FG=0")
                else:
                    lines = ['if [ "${RP6FG-0}" = 0 ] && [ "${ENABLE_MAKO-0}" != 1 ]; then',
                             *[f"  {line}" for line in lines], "fi"]
                games[appid] = lines
            return games

    def uninstall(self) -> None:
        with self.lock:
            for appid in self.enabled_apps():
                self.set(appid, False)
            self.lib_path.unlink(missing_ok=True)
            self.manifest.unlink(missing_ok=True)
            self.version_path.unlink(missing_ok=True)
            shutil.rmtree(self.live_dir, ignore_errors=True)
