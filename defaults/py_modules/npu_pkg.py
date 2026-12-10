"""Vela's NPU package (github.com/zrprod9-cmyk/vela, GPL-3.0): the runtime and networks for the Hexagon NPU of
Snapdragon handhelds, which CuNNy runs on. It carries Qualcomm's QNN runtime, which may only be distributed as part
of Vela, so it always comes from Vela's own releases, downloaded on the device.

Vela installs it one of two ways, and both keep the package number in a release file: as a system extension (sudo)
under /var/lib/extensions, or, password-free, in the home folder with a user service. This plugin reads either, and
installs or updates only the password-free one, in the same folder and under the same service name as Vela's plugin,
so the two plugins share one copy. The password-free package needs Armada's rootless FastRPC (Armada 20261206).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

USER_DIR = Path(".local/share/vela/npu")
USER_RELEASE = USER_DIR / "release.env"
USER_SERVICE = Path(".config/systemd/user/vela-npu.service")
SERVICE_NAME = "vela-npu.service"
SYSTEM_IMAGE = Path("/var/lib/extensions/armada-vela-npu.raw")
SYSTEM_RELEASES = (
    Path("/var/lib/extensions/armada-vela-npu-qnn/usr/lib/extension-release.d/extension-release.armada-vela-npu-qnn"),
    Path("/usr/lib/extension-release.d/extension-release.armada-vela-npu"),
)
PACKAGE_RE = re.compile(r"^(?:X_)?VELA_NPU_PACKAGE=(\d+)\s*$", re.MULTILINE)

# What Armada 20261206 (armada-os/armada#1035) provides for the NPU without root: the FastRPC device readable by the
# user, a DMA heap it can write, a udev rule or cdsprpcd drop-in that sets this up, and the DSP shell.
CDSP_DEVICE = Path("/dev/fastrpc-cdsp")
DMA_HEAP = Path("/dev/dma_heap/system")
FASTRPC_SETUP = (
    "/usr/lib/udev/rules.d/60-fastrpc.rules",
    "/usr/lib/udev/rules.d/60-armada-fastrpc.rules",
    "/usr/lib/udev/rules.d/61-armada-fastrpc.rules",
    "/usr/lib/systemd/system/cdsprpcd.service.d/10-armada.conf",
    "/usr/lib/systemd/system/cdsprpcd.service.d/armada-fastrpc.conf",
    "/etc/systemd/system/cdsprpcd.service.d/armada-fastrpc.conf",
)
HEXAGON_DIR = Path("/usr/share/hexagon-dsp")
HEXAGON_BOARDS = HEXAGON_DIR / "conf.d" / "armada.yaml"
DSP_SHELLS = (
    str(HEXAGON_BOARDS),
    "/usr/lib/rfsa/adsp/fastrpc_shell_unsigned_3",
    "/usr/share/qcom/fastrpc_shell_unsigned_3",
    "/usr/lib/firmware/qcom/fastrpc_shell_unsigned_3",
    "/usr/share/vela-npu/fastrpc_shell_unsigned_3",
)
STANDARD_DSP_DIRS = ("/usr/lib/rfsa/adsp", "/usr/share/qcom", "/usr/lib/firmware/qcom")
NEEDS_ARMADA = "The NPU needs Armada 20261206 or newer, which lets apps use it without root. Update Armada."
# fsr4npud's exit status when this board's NPU can't run its networks.
NPU_OFF_STATUS = "4"


def installed_package(home: Path) -> Optional[dict]:
    """{"package": 40, "mode": "system" | "user"} for the installed NPU package, else None. The system extension
    comes first: while it is there, the password-free install's service doesn't start."""
    for path, mode in [*((path, "system") for path in SYSTEM_RELEASES), (Path(home) / USER_RELEASE, "user")]:
        try:
            with open(path, encoding="utf-8", errors="replace") as file:
                match = PACKAGE_RE.search(file.read(8192))
        except OSError:
            continue
        if match:
            return {"package": int(match.group(1)), "mode": mode}
    return None


def rootless_problem() -> str:
    """"" when this user can run the NPU without root, else what to do about it."""
    if not CDSP_DEVICE.exists():
        return "This device has no NPU that Armada exposes (/dev/fastrpc-cdsp)."
    if not os.access(CDSP_DEVICE, os.R_OK) or (DMA_HEAP.exists() and not os.access(DMA_HEAP, os.R_OK | os.W_OK)):
        return NEEDS_ARMADA
    if not any(os.path.exists(path) for path in FASTRPC_SETUP) or not any(os.path.isfile(p) for p in DSP_SHELLS):
        return NEEDS_ARMADA
    return ""


def _board_model() -> str:
    for path in ("/proc/device-tree/model", "/sys/class/dmi/id/product_name"):
        try:
            with open(path, "rb") as file:
                model = file.read(256).split(b"\0", 1)[0].decode("utf-8", "ignore").strip()
        except OSError:
            continue
        if model:
            return model
    return ""


def board_dsp_dirs(model: str = "", boards: Path = HEXAGON_BOARDS) -> list[str]:
    """This board's DSP library folders from Armada's armada.yaml: a `machines:` map whose keys are device-tree models,
    each with a DSP_LIBRARY_PATH relative to /usr/share/hexagon-dsp."""
    model = model or _board_model()
    try:
        lines = boards.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    machine = None
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#") or text == "machines:":
            continue
        if len(line) - len(line.lstrip(" ")) <= 2 and text.endswith(":"):
            machine = text[:-1].strip().strip("\"'")
        elif model and machine == model and text.startswith("DSP_LIBRARY_PATH:"):
            relative = text.split(":", 1)[1].strip().strip("\"'")
            if not relative or relative.startswith("/") or ".." in relative.split("/"):
                return []
            base = HEXAGON_DIR / relative
            return [str(path) for path in (base / "cdsp", base) if path.is_dir()]
    return []


def render_service(npu_dir: Path) -> str:
    """The user unit that runs Vela's NPU daemon from the password-free package (the options Vela's plugin gives it)."""
    bin_dir, packs = npu_dir / "bin", npu_dir / "packs"
    graphs_file = npu_dir / "graphs.list"
    try:
        graphs = [name for name in re.split(r"[\s,]+", graphs_file.read_text(encoding="utf-8")) if name]
    except OSError:
        graphs = sorted(path.stem for path in (npu_dir / "graphs").glob("*.bin"))
    has_packs = any(packs.glob("*.wpack"))
    dsp_dirs = list(dict.fromkeys([str(npu_dir / "adsp"), *board_dsp_dirs(), *STANDARD_DSP_DIRS]))
    start = [str(bin_dir / "fsr4npud")]
    if graphs:
        start.append("--graphs " + ",".join(graphs))
    start.append(f"--graph-dir {npu_dir / 'graphs'}")
    if has_packs:
        start.append(f"--wpack-dir {packs} --cache-dir %C/vela-npu --compiler-bin {bin_dir / 'vela-npu-compile'} "
                     "--compile-timeout-ms 90000")
    start.append("--auto-chip-dir --max-loaded 6 --max-loaded-graphs 48 --graph-idle-ms 120000 --backend qnn "
                 "--max-clients 4 --alloc vk --exec-timeout-ms 2000 --exec-hard-timeout-ms 10000 --power-grace-ms 2000 "
                 "--power-preset auto --power-live %t/vela-npu/npu-power.ini --diag-dir %t/vela-npu/diag")
    lines = [
        "# Written by Mako-Armada for Vela's password-free NPU package (Vela's plugin writes the same unit).",
        "[Unit]",
        "Description=Vela NPU inference daemon (user-space)",
        "After=graphical-session.target",
        f"ConditionPathExists=!{SYSTEM_IMAGE}",
        "StartLimitIntervalSec=120",
        "StartLimitBurst=6",
        "",
        "[Service]",
        "Type=notify",
        "NotifyAccess=main",
        "RuntimeDirectory=vela-npu",
        "ExecStartPre=/usr/bin/mkdir -p %t/vela-npu/diag",
        *(["ExecStartPre=/usr/bin/mkdir -p %C/vela-npu"] if has_packs else []),
        "CPUAffinity=4 5",
        "ExecStart=" + " ".join(start),
        "Environment=MESA_SHADER_CACHE_DISABLE=true",
        "Environment=VELA_NPU_POWER_MODE=auto",
        f"Environment=LD_LIBRARY_PATH={npu_dir / 'lib'}",
        "Environment=ADSP_LIBRARY_PATH=" + ";".join(dsp_dirs),
        "Restart=on-failure",
        "RestartSec=3",
        f"RestartPreventExitStatus=2 {NPU_OFF_STATUS}",
        "TimeoutStartSec=40",
        "TimeoutStopSec=10",
        "KillMode=mixed",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)


def _system_env() -> dict:
    """For the system's tar and systemctl: without Decky's bundled libraries, and with the user's session bus."""
    env = {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = runtime
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    return env


def _run(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=_system_env())


def _systemctl(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return _run(["systemctl", "--user", *args], timeout)


def service_active() -> bool:
    try:
        return _systemctl("is-active", SERVICE_NAME, timeout=10).stdout.strip() == "active"
    except (OSError, subprocess.SubprocessError):
        return False


def _start_failure(result: subprocess.CompletedProcess) -> str:
    status = _systemctl("show", "-p", "ExecMainStatus", "--value", SERVICE_NAME, timeout=10).stdout.strip()
    if status == NPU_OFF_STATUS:
        return "Vela's NPU daemon says this device's NPU can't run its networks."
    detail = (result.stderr or result.stdout or "").strip().splitlines()
    return "Vela's NPU service didn't start" + (f": {detail[-1]}" if detail else ".")


def start_service() -> None:
    """Starts (and enables) the password-free package's service; raises with the reason when it doesn't start."""
    result = _systemctl("enable", "--now", SERVICE_NAME, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(_start_failure(result))


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_members(names: list[str]) -> None:
    if not names:
        raise RuntimeError("The NPU package is empty.")
    for name in names:
        parts = [part for part in name.replace("\\", "/").split("/") if part not in ("", ".")]
        if name.startswith(("/", "\\")) or "\0" in name or ".." in parts:
            raise RuntimeError(f"Unsafe path in the NPU package: {name}")


def _check_links(root: Path) -> None:
    real_root = os.path.realpath(root)
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(folder) / name
            if path.is_symlink():
                target = os.path.realpath(path)
                if target != real_root and not target.startswith(real_root + os.sep):
                    raise RuntimeError(f"A link in the NPU package points outside it: {name}")


def install_user_package(home: Path, asset: dict, download: Callable[[str, Path], None], log) -> int:
    """Installs or updates the password-free package from a Vela release file ({url, sha256, version}): extracted next
    to the installed one, swapped in, its service (re)started. Whatever fails before the service runs, the previous
    package and unit come back. Returns the package number."""
    if not shutil.which("tar") or not shutil.which("zstd"):
        raise RuntimeError("Installing the NPU package needs tar and zstd, which this system doesn't have.")
    if not asset.get("sha256"):
        raise RuntimeError("GitHub gave no SHA256 for the NPU package.")
    package = int(asset["version"])
    npu_dir = Path(home) / USER_DIR
    unit = Path(home) / USER_SERVICE
    npu_dir.parent.mkdir(parents=True, exist_ok=True)
    # On disk next to the package (not /tmp, which can be RAM), so the swap is a rename.
    staging = Path(tempfile.mkdtemp(prefix=".mako-armada-npu-", dir=str(npu_dir.parent)))
    old_dir = npu_dir.parent / f".{npu_dir.name}.mako-armada-old"
    old_unit = None
    swapped = had_old = False
    try:
        archive = staging / "package.tar.zst"
        log.info(f"[Mako-Armada] downloading NPU package {package}")
        download(asset["url"], archive)
        if _file_sha256(archive) != asset["sha256"]:
            raise RuntimeError("The downloaded NPU package doesn't match GitHub's SHA256.")
        listing = _run(["tar", "--zstd", "-tf", str(archive)], 120)
        if listing.returncode != 0:
            raise RuntimeError(f"Could not read the NPU package: {listing.stderr.strip()[:200]}")
        _check_members([line for line in listing.stdout.splitlines() if line.strip()])
        tree = staging / "tree"
        tree.mkdir()
        extract = _run(["tar", "--zstd", "--no-same-owner", "--no-same-permissions", "-xf", str(archive),
                        "-C", str(tree)], 300)
        if extract.returncode != 0:
            raise RuntimeError(f"Could not extract the NPU package: {extract.stderr.strip()[:200]}")
        archive.unlink()
        _check_links(tree)
        entries = [entry for entry in tree.iterdir() if not entry.name.startswith(".")]
        payload = entries[0] if len(entries) == 1 and entries[0].is_dir() and not (tree / "bin").exists() else tree
        if not (payload / "bin" / "fsr4npud").is_file():
            raise RuntimeError("The NPU package has no NPU daemon (bin/fsr4npud).")
        release = payload / "release.env"
        try:
            known = PACKAGE_RE.search(release.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            known = None
        if not known:
            with open(release, "a", encoding="utf-8") as file:
                file.write(f"X_VELA_NPU_PACKAGE={package}\n")

        _systemctl("stop", SERVICE_NAME, timeout=30)
        shutil.rmtree(old_dir, ignore_errors=True)
        had_old = npu_dir.exists()
        if had_old:
            os.replace(npu_dir, old_dir)
        try:
            os.replace(payload, npu_dir)
        except OSError:
            if had_old:
                os.replace(old_dir, npu_dir)
            raise
        swapped = True
        if unit.is_file():
            old_unit = unit.read_text(encoding="utf-8", errors="replace")
        unit.parent.mkdir(parents=True, exist_ok=True)
        temporary = unit.with_name(f".{unit.name}.new")
        temporary.write_text(render_service(npu_dir), encoding="utf-8")
        os.replace(temporary, unit)
        reload = _systemctl("daemon-reload")
        if reload.returncode != 0:
            raise RuntimeError(f"systemctl daemon-reload failed: {reload.stderr.strip()[:200]}")
        start_service()
        shutil.rmtree(old_dir, ignore_errors=True)
        log.info(f"[Mako-Armada] NPU package {package} installed in {npu_dir}")
        return package
    except BaseException:
        if swapped:
            log.warning("[Mako-Armada] NPU package install failed; putting the previous one back")
            try:
                _systemctl("stop", SERVICE_NAME, timeout=30)
                failed = npu_dir.parent / f".{npu_dir.name}.mako-armada-failed"
                shutil.rmtree(failed, ignore_errors=True)
                os.replace(npu_dir, failed)
                if had_old:
                    os.replace(old_dir, npu_dir)
                shutil.rmtree(failed, ignore_errors=True)
                if old_unit is not None:
                    unit.write_text(old_unit, encoding="utf-8")
                else:
                    unit.unlink(missing_ok=True)
                _systemctl("daemon-reload")
                if had_old:
                    _systemctl("restart", SERVICE_NAME, timeout=60)
            except Exception as error:
                log.warning(f"[Mako-Armada] couldn't put the previous NPU package back: {error}")
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def remove_user_package(home: Path, log) -> None:
    """Stops and removes the password-free package and its unit."""
    try:
        _systemctl("disable", "--now", SERVICE_NAME, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        log.warning(f"[Mako-Armada] couldn't stop {SERVICE_NAME}: {error}")
    (Path(home) / USER_SERVICE).unlink(missing_ok=True)
    shutil.rmtree(Path(home) / USER_DIR, ignore_errors=True)
    try:
        _systemctl("daemon-reload")
    except (OSError, subprocess.SubprocessError):
        pass
    log.info("[Mako-Armada] removed the NPU package")
