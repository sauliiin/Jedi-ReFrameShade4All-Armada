"""Vela's FSR 4 NPU layer (VK_LAYER_VELA_npu, github.com/zrprod9-cmyk/vela, GPL-3.0) for FSR 4.1 Lite · NPU.

Vela's FSR 4 provider, loaded by its OptiScaler fork, hands the FSR 4 network to this layer, and the layer runs it on
the Hexagon NPU through Vela's NPU service (npu_pkg). The library and manifest come from Vela's release zip,
downloaded on the device. The layer loads only with VELA_NPU=1, which ~/.jedi-lsfg exports for games set to
FSR 4.1 Lite · NPU. Without the service, or for outputs above 1920x1080, the provider runs the network on the GPU.
"""

from pathlib import Path
import shlex

from cunny import IMPLICIT_LAYERS_DIR, LIB_DIR, _write_atomic, install_vela_layer, prepend_layer_path


LAYER_NAME = "VK_LAYER_VELA_npu"


class VelaNpu:
    def __init__(self, home: Path, lock):
        self.lib_path = home / LIB_DIR / "libVkLayer_VELA_npu.so"
        self.manifest = home / LIB_DIR / "layers" / "npu" / IMPLICIT_LAYERS_DIR / "VkLayer_VELA_npu.json"
        self.version_path = self.manifest.parents[2] / "version"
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

    def wrapper_lines(self, log: Path) -> list[str]:
        """Shell lines that turn the layer on for one game, or none while it isn't installed."""
        if not self.layer_version():
            return []
        return [
            f"VELA_NPU=1 VELA_NPU_LOG_FILE={shlex.quote(str(log))}",
            "export VELA_NPU VELA_NPU_LOG_FILE",
            *prepend_layer_path(self.manifest.parent),
        ]

    def uninstall(self) -> None:
        with self.lock:
            self.lib_path.unlink(missing_ok=True)
            self.manifest.unlink(missing_ok=True)
            self.version_path.unlink(missing_ok=True)
