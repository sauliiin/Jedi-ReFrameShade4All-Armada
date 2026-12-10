"""Pinned third-party FSR 4 providers for the opt-in DX12 preview."""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


DX12_FFX = "amd_fidelityfx_dx12.dll"
DX12_SR = "amd_fidelityfx_upscaler_dx12.dll"
AMD_DRIVER = "amdxcffx64.dll"
CUSTOM_NAME = "Armada FSR Preview"
CUSTOM_FOLDER = f"custom/{CUSTOM_NAME}/ffx"
MIN_VELA = "0.25.1"


@dataclass(frozen=True)
class Asset:
    url: str
    sha256: str
    files: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Preview:
    pack: str
    model: int | None = None
    support: int | None = None
    diagnostics: bool = True

    @property
    def driver(self) -> bool:
        return self.model is not None


PREVIEWS = {
    "int8402c": Preview("int8402c", diagnostics=False),
    "cyboman412": Preview("cyboman412", diagnostics=False),
    "helixfsr4": Preview("helixfsr4", diagnostics=False),
    "amd412lite": Preview("amd412", model=3, support=4),
    "amd412full": Preview("amd412", model=1, support=2),
    "amd412rdna2": Preview("amd412", model=2, support=3),
    "valve411": Preview("valve411", model=1, support=2),
}

RELEASES = "https://github.com"
PACKS = {
    "sdk": Asset(
        f"{RELEASES}/optiscaler/OptiScaler/releases/download/v0.9.4/Optiscaler_0.9.4-final.20260718._MM.7z",
        "575cb4df866116093df75af607e37fd70e10f5163e0f23fd5c804142e80ef0ad",
        ((DX12_FFX, DX12_FFX), (DX12_SR, DX12_SR)),
    ),
    "amd412": Asset(
        f"{RELEASES}/sauliiin/Jedi-ReFrameShade4All/releases/download/fsr-4-1-2-lite/amdxcffx64_4.1.2_2.4.0.4370.dll",
        "c33a287f3048bf02311cae430b6a977500b94ca7b315cd7bff751e6b03e483e3",
        (("", AMD_DRIVER),),
    ),
    "valve411": Asset(
        f"{RELEASES}/xXJSONDeruloXx/OptiScaler-Bleeding-Edge/releases/download/fsr-4-1-1-rdna2/amdxcffx64.dll",
        "4e7dc37aebea3a90e3d3cc43e24cb2b54176b2535315f20dbe63b3b7cfc56b1e",
        (("", AMD_DRIVER),),
    ),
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


def packs_for(choice: str) -> tuple[str, ...]:
    preview = PREVIEWS[choice]
    return ("sdk", preview.pack) if preview.driver else (preview.pack,)


def installed(root: Path, name: str) -> bool:
    return all((pack_path(root, name) / destination).is_file() for _, destination in PACKS[name].files)


def _extract_7z(archive: Path, member: str, destination: Path) -> None:
    seven_zip = shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")
    if seven_zip:
        command = [seven_zip, "x", "-so", str(archive), member]
    elif shutil.which("bsdtar"):
        command = ["bsdtar", "-xOf", str(archive), member]
    else:
        raise RuntimeError("The AMD and Valve FSR previews need 7-Zip or bsdtar for their SDK archive.")
    env = {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}
    with destination.open("wb") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.PIPE, timeout=120, env=env)
    if result.returncode:
        raise RuntimeError(f"Could not extract {member} from the FidelityFX SDK archive.")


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
            elif archive.suffix == ".7z":
                _extract_7z(archive, member, staged)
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
