"""Pinned third-party FSR 4 providers for DirectX 12."""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import tempfile
import zipfile


DX12_SR = "amd_fidelityfx_upscaler_dx12.dll"
CUSTOM_NAME = "Armada FSR Preview"
CUSTOM_FOLDER = f"custom/{CUSTOM_NAME}/ffx"
MIN_VELA = "0.25.1"


@dataclass(frozen=True)
class Asset:
    url: str
    sha256: str
    files: tuple[tuple[str, str], ...]


RELEASES = "https://github.com"
PACKS = {
    "int8402c": Asset(
        f"{RELEASES}/xXJSONDeruloXx/OptiScaler-Bleeding-Edge/releases/download/opti-9-2-a/{DX12_SR}",
        "c7720bc16bede334f59a1a32cd22edbcbbb159685ed5240e61350a5fb0bc8a94",
        (("", f"{CUSTOM_FOLDER}/{DX12_SR}"),),
    ),
    "cyboman412": Asset(
        f"{RELEASES}/zgauthier2000/fsr4-shader-performance-overrides/releases/download/dll-2026-11-22/"
        "fsr4.1.2-igpu-cyboman-rdna2-2026-11-22.zip",
        "882e92490c46a37f4a63b60897f794b2016020e69d9a41a35ca8cf1238bf917a",
        ((f"4.1.2l-lossy/{DX12_SR}", f"{CUSTOM_FOLDER}/{DX12_SR}"),),
    ),
    "helixfsr4": Asset(
        f"{RELEASES}/lonewolf0622/HelixSR/releases/download/v3.4.1/HelixSR-3.4.1.zip",
        "31ab3fcee0aa385712c123c6717dc579c60aeaeff40f705dbe91753f96ac46da",
        (
            (f"HelixSR-3.4.1/HLX-FSR4/{DX12_SR}", f"{CUSTOM_FOLDER}/{DX12_SR}"),
            ("HelixSR-3.4.1/helixsr-scaler/OptiScaler/amd_fidelityfx_upscaler_dx12.amd.dll",
             f"{CUSTOM_FOLDER}/amd_fidelityfx_upscaler_dx12.amd.dll"),
        ),
    ),
}


def pack_path(root: Path, name: str) -> Path:
    return root / "fsr4-preview-1" / name


def trial_marker(root: Path, appid: str) -> Path:
    return root / "games" / f"{appid}.fsr4-attempt"


def installed(root: Path, name: str) -> bool:
    return all((pack_path(root, name) / destination).is_file() for _, destination in PACKS[name].files)


def install(root: Path, name: str, download, sha256) -> None:
    """Cache only the verified files used by the selected preview."""
    if installed(root, name):
        return
    asset = PACKS[name]
    destination = pack_path(root, name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="install-", dir=destination.parent) as temporary:
        folder = Path(temporary)
        archive = folder / asset.url.rsplit("/", 1)[-1]
        download(asset.url, archive)
        if sha256(archive) != asset.sha256:
            raise RuntimeError(f"The {archive.name} download did not match its SHA-256.")
        for member, filename in asset.files:
            staged = folder / "provider" / filename
            staged.parent.mkdir(parents=True, exist_ok=True)
            if archive.suffix == ".zip":
                with zipfile.ZipFile(archive) as zipped, zipped.open(member) as source, staged.open("wb") as output:
                    shutil.copyfileobj(source, output)
            else:
                shutil.copyfile(archive, staged)
            with staged.open("rb") as binary:
                if binary.read(2) != b"MZ":
                    raise RuntimeError(f"{filename} is not a Windows DLL.")
        if not destination.exists():
            (folder / "provider").rename(destination)
        else:
            for _, filename in asset.files:
                path = destination / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(folder / "provider" / filename, path)
