"""Mako-Armada: MAKO frame generation for Armada (ARM64), with a target FPS per game. See defaults/py_modules/mako_layer.py."""

import decky
import asyncio
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from pathlib import Path

# Decky leaves the plugin folder itself root-owned, so Plugin Update can't create a top-level py_modules/.
sys.path.insert(0, str(Path(__file__).resolve().parent / "defaults" / "py_modules"))
import anticheat  # noqa: E402
import fsr_preview  # noqa: E402
import npu_pkg  # noqa: E402
import optiscaler  # noqa: E402
import releases  # noqa: E402
from cunny import UNSUPPORTED_SCREEN, Cunny, resolution_for  # noqa: E402
from mako_layer import MakoLayer, TARGET_FPS_MIN, WRAPPER_TOKEN  # noqa: E402
from opti_launch import BASE_PROVIDERS, NPU_PROVIDER, PROVIDERS, prefer_fsr_input  # noqa: E402
from vela_framegen import VelaFrameGen  # noqa: E402
from vela_npu import VelaNpu  # noqa: E402

PLUGIN_NAME = "Jedi-Armada"

# Armada (github.com/armada-os/armada) runs Windows games with Proton ARM64 (Wine ARM64EC + FEX) on Turnip.
ARMADA_MARKERS = (
    "/usr/lib/armada/version", "/usr/libexec/armada/armada-game-launch", "/usr/libexec/armada/device-env",
)
ELF_MACHINE_AARCH64 = 183


def _pid1_is_aarch64() -> bool:
    """The host's init binary: FEX can't make it look like x86_64."""
    try:
        with open("/proc/1/exe", "rb") as init:
            header = init.read(20)
    except OSError:
        return False
    if len(header) < 20 or header[:4] != b"\x7fELF":
        return False
    return int.from_bytes(header[18:20], "little" if header[5] == 1 else "big") == ELF_MACHINE_AARCH64


def _detect_arm64_host() -> bool:
    forced = os.environ.get("JEDI_HOST_ARCH", "").strip().lower()
    if forced:
        return forced in ("aarch64", "arm64")
    # Decky running under FEX reports x86_64, so Armada's own files are checked first.
    if any(os.path.exists(path) for path in ARMADA_MARKERS):
        return True
    return os.uname().machine.lower() in ("aarch64", "arm64") or _pid1_is_aarch64()


HOST_ARM64 = _detect_arm64_host()
HOST_ARMADA = any(os.path.exists(path) for path in ARMADA_MARKERS)
HOST_ARCH = "aarch64" if HOST_ARM64 else "x86_64"

# MAKO Renderer 4.6.0's layer and the vkd3d-shader 1.19 it loads, built for aarch64 from unmodified source by
# tools/mako-arm64/build.sh and published with their sources on this repo's mako-render-4.6.0-arm64 release.
# Pinned by SHA-256 in package.json: a new MAKO build only arrives with a plugin release.
MAKO_LIB_NAME = "libmako-render-4.6.0-arm64.so"
VKD3D_LIB_NAME = "libvkd3d-shader-1.19-arm64.so.1"

NOT_ARM64_MESSAGE = f"{PLUGIN_NAME} runs on Armada and other ARM64 systems only."
LOSSLESS_MISSING_MESSAGE = (
    "Lossless Scaling not found: install it from Steam (paid). MAKO reads its frame generation model from it."
)
ANTICHEAT_MESSAGE = "Frame generation and upscaling are unavailable for games protected by {}."

# Plugin self-update from this repo's GitHub releases (pre-releases, like the MAKO binaries one, are skipped). How
# releases are read, the API's limit included: defaults/py_modules/releases.py.
PLUGIN_REPO = "sauliiin/Jedi-ReFrameShade4All-Armada"
PLUGIN_ZIP_RE = re.compile(r"^(?:Mako-Armada|Jedi-ReFrameShade4All(?:-Armada)?)-(\d+(?:\.\d+)+)\.zip$")
# Vela supplies OptiScaler, the FSR provider and CuNNy. Intel supplies the XeSS runtime.
VELA_REPO = "zrprod9-cmyk/vela"
VELA_ZIP_RE = re.compile(r"^vela-(\d+(?:\.\d+)+)\.zip$")
VELA_NPU_RE = re.compile(r"^vela-npu-user-(\d+)\.tar\.zst$")
XESS_REPO = "intel/xess"
XESS_ZIP_RE = re.compile(r"^XeSS_SDK_(3\.0(?:\.\d+)?)\.zip$")
RELEASES_CACHE_SECONDS = 600
# An update check reads up to three small pages per repository. Each gets CHECK_TIMEOUT, and a whole check answers
# within CHECK_DEADLINE whatever the network does; a lookup still running then fills the cache for the next check.
CHECK_TIMEOUT = 15
CHECK_DEADLINE = 40
REQUEST_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 900
USER_AGENT = "Mako-Armada"

# Steam entries that aren't games.
NOT_GAMES = ("Proton", "Steam Linux Runtime", "Steamworks Common Redistributables", "Lossless Scaling")

# Decky's loader is a PyInstaller bundle whose OpenSSL looks for CA certificates where its build distro keeps them.
# On Fedora-based systems such as Armada that finds none and every HTTPS request fails, so the system bundle is loaded.
CA_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
    "/etc/ssl/cert.pem",
    "/etc/ssl/ca-bundle.pem",
)


def _https_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if context.cert_store_stats().get("x509_ca"):
        return context
    for bundle in CA_BUNDLES:
        try:
            context.load_verify_locations(cafile=bundle)
        except (OSError, ssl.SSLError):
            continue
        if context.cert_store_stats().get("x509_ca"):
            break
    return context


urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=_https_context())))


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _curl(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    if not shutil.which("curl"):
        raise RuntimeError("curl isn't installed")
    # Without Decky's bundled libraries, which the system's curl can't load.
    env = {key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"}
    return subprocess.run(["curl", "-fsSL", "--retry", "2", "--connect-timeout", "20", *args],
                          capture_output=True, text=True, timeout=timeout, env=env)


_urllib_failed = threading.Event()   # set once urllib couldn't connect: later requests go to curl straight away


def _fetch(url: str, accept: str = "") -> tuple[str, str]:
    """GET with urllib, or with the system's curl when urllib can't connect. Returns the URL that redirects ended
    at, and the body."""
    headers = {"User-Agent": USER_AGENT, **({"Accept": accept} if accept else {})}
    if not _urllib_failed.is_set():
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=CHECK_TIMEOUT) as response:
                return response.geturl(), response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError:
            raise   # GitHub answered: curl would get the same answer.
        except Exception as error:
            if shutil.which("curl"):
                _urllib_failed.set()
            decky.logger.warning(f"[Mako-Armada] urllib request failed for {url}, trying curl: {error}")
    with tempfile.TemporaryDirectory(prefix="mako-armada-fetch-") as tmp:
        body = Path(tmp) / "body"
        accept_args = ["-H", f"Accept: {accept}"] if accept else []
        try:
            result = _curl([*accept_args, "-A", USER_AGENT, "--max-time", str(CHECK_TIMEOUT), "-o", str(body),
                            "-w", "%{url_effective}", url], CHECK_TIMEOUT + 5)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"no answer from {url.split('/')[2]} in {CHECK_TIMEOUT + 5} s") from None
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or f"curl exited with {result.returncode}")
        return result.stdout.strip(), body.read_text(encoding="utf-8", errors="replace")


def _panel_sizes() -> list[tuple[int, int]]:
    """The preferred modes of the connected built-in screens (DSI, eDP), from the kernel's DRM connectors."""
    sizes = []
    for status in sorted(Path("/sys/class/drm").glob("card*-*/status")):
        if not any(kind in status.parent.name for kind in ("-DSI-", "-eDP-", "-LVDS-")):
            continue
        try:
            if status.read_text().strip() != "connected":
                continue
            match = re.fullmatch(r"(\d+)x(\d+)\w*", (status.parent / "modes").read_text().split()[0])
        except (OSError, IndexError):
            continue
        if match:
            sizes.append((int(match.group(1)), int(match.group(2))))
    return sizes


class CheckTimeout(Exception):
    """An update check that took longer than CHECK_DEADLINE."""


def _download_file(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response, open(destination, "wb") as out:
            shutil.copyfileobj(response, out)
        return
    except Exception as error:
        decky.logger.warning(f"[Mako-Armada] urllib download failed for {url}: {error}")
    result = _curl(["-A", USER_AGENT, "-o", str(destination), url], DOWNLOAD_TIMEOUT)
    if result.returncode != 0 or not destination.is_file():
        raise RuntimeError(f"Could not download {url}: {result.stderr.strip() or result.returncode}")


def _parse_binary_vdf(data: bytes) -> dict:
    """Minimal parser for Steam's binary VDF (map / string / int32 / int64 nodes)."""
    pos = 0

    def read_cstring() -> str:
        nonlocal pos
        end = data.index(b"\x00", pos)
        value = data[pos:end].decode("utf-8", errors="replace")
        pos = end + 1
        return value

    def read_map() -> dict:
        nonlocal pos
        result: dict = {}
        while pos < len(data):
            node_type = data[pos]
            pos += 1
            if node_type == 0x08:
                return result
            key = read_cstring()
            if node_type == 0x00:
                result[key] = read_map()
            elif node_type == 0x01:
                result[key] = read_cstring()
            elif node_type == 0x02:
                result[key] = int.from_bytes(data[pos:pos + 4], "little", signed=False)
                pos += 4
            elif node_type == 0x07:
                result[key] = int.from_bytes(data[pos:pos + 8], "little", signed=False)
                pos += 8
            else:
                raise ValueError(f"Unsupported binary VDF node type 0x{node_type:02x} at {pos - 1}")
        return result

    return read_map()


class Plugin:
    _release_cache: dict = {}   # repo -> (fetched_at, its latest release's files)
    _install_lock = threading.Lock()
    _selection_lock = threading.RLock()

    # ----- paths -----

    @staticmethod
    def _home() -> Path:
        return Path(getattr(decky, "DECKY_USER_HOME", "") or decky.HOME)

    @staticmethod
    def _plugin_dir() -> Path:
        return Path(decky.DECKY_PLUGIN_DIR)

    def _layer(self) -> MakoLayer:
        with self._selection_lock:
            if getattr(self, "_mako", None) is None:
                mako = MakoLayer(self._home(), decky.logger)
                self._cunny_layer = Cunny(self._home(), decky.logger, mako._lock)
                self._vela_fg_layer = VelaFrameGen(self._home(), mako._lock)
                self._opti_layer = optiscaler.OptiScaler(self._home(), mako._lock)
                self._vela_npu_layer = VelaNpu(self._home(), mako._lock)
                self._opti_layer.npu_lines = self._vela_npu_layer.wrapper_lines
                mako.cunny_games = self._cunny_layer.wrapper_games
                mako.vela_fg_games = self._vela_fg_layer.wrapper_games
                mako.optiscaler_games = self._opti_layer.wrapper_games
                self._mako = mako
        return self._mako

    def _cunny(self) -> Cunny:
        self._layer()
        return self._cunny_layer

    def _opti(self) -> optiscaler.OptiScaler:
        self._layer()
        return self._opti_layer

    def _vela_fg(self) -> VelaFrameGen:
        self._layer()
        return self._vela_fg_layer

    def _vela_npu(self) -> VelaNpu:
        self._layer()
        return self._vela_npu_layer

    # ----- Steam -----

    def _steam_roots(self) -> list[Path]:
        home = self._home()
        roots = [
            home / ".local/share/Steam",
            home / ".steam/steam",
            home / ".steam/root",
            home / ".var/app/com.valvesoftware.Steam/home/.local/share/Steam",
            home / ".var/app/com.valvesoftware.Steam/home/.steam/steam",
        ]
        return list(dict.fromkeys(roots))

    def _steam_library_paths(self) -> list[Path]:
        libraries: dict[str, Path] = {}
        for root in self._steam_roots():
            if root.exists():
                libraries.setdefault(str(root), root)
            library_file = root / "steamapps" / "libraryfolders.vdf"
            if not library_file.is_file():
                continue
            try:
                for line in library_file.read_text(encoding="utf-8", errors="replace").splitlines():
                    if '"path"' in line:
                        path = Path(line.split('"path"', 1)[1].strip().strip('"').replace("\\\\", "/"))
                        libraries.setdefault(str(path), path)
            except OSError as error:
                decky.logger.error(f"[Mako-Armada] can't read {library_file}: {error}")
        return list(libraries.values())

    def _steam_games(self) -> list[dict]:
        games = []
        for library in self._steam_library_paths():
            for manifest in (library / "steamapps").glob("appmanifest_*.acf"):
                fields = {}
                try:
                    for line in manifest.read_text(encoding="utf-8", errors="replace").splitlines():
                        for key in ("appid", "name"):
                            if f'"{key}"' in line and key not in fields:
                                fields[key] = line.split(f'"{key}"', 1)[1].strip().strip('"')
                except OSError as error:
                    decky.logger.error(f"[Mako-Armada] skipping {manifest}: {error}")
                    continue
                if fields.get("appid") and fields.get("name") and not any(n in fields["name"] for n in NOT_GAMES):
                    games.append({"appid": fields["appid"], "name": fields["name"], "non_steam": False})
        return games

    def _shortcuts(self, with_folders: bool = False) -> list[dict]:
        """Non-Steam shortcuts (userdata/<id>/config/shortcuts.vdf): frame generation follows their AppID. With
        with_folders, each also has "folders": where its exe and its start folder are."""
        shortcuts = []
        files = {path.resolve(): path for root in self._steam_roots() if (root / "userdata").is_dir()
                 for path in (root / "userdata").glob("*/config/shortcuts.vdf") if path.is_file()}
        for path in files.values():
            try:
                parsed = _parse_binary_vdf(path.read_bytes())
            except (OSError, ValueError) as error:
                decky.logger.error(f"[Mako-Armada] can't read {path}: {error}")
                continue
            root = parsed.get("shortcuts") or parsed.get("Shortcuts") or {}
            for entry in root.values() if isinstance(root, dict) else []:
                if not isinstance(entry, dict):
                    continue
                fields = {str(key).lower(): value for key, value in entry.items()}
                name = str(fields.get("appname") or "").strip()
                exe = str(fields.get("exe") or "").strip()
                if not name:
                    continue
                appid = fields.get("appid")
                if not isinstance(appid, int) or not appid:
                    # Older Steam builds don't store it; it is derived the way Steam does.
                    appid = zlib.crc32((exe + name).encode("utf-8")) | 0x80000000
                shortcut = {"appid": str(appid & 0xFFFFFFFF), "name": name, "non_steam": True}
                if with_folders:
                    exe_path = Path(exe.strip('"'))
                    start = str(fields.get("startdir") or "").strip().strip('"')
                    shortcut["exe"] = exe_path
                    shortcut["folders"] = [path for path in (exe_path.parent if exe else None, Path(start) if start else None)
                                           if path]
                shortcuts.append(shortcut)
        return shortcuts

    def _game_folders(self, appid: str) -> list[Path]:
        """A Steam game's install folder, or a shortcut's exe and start folders."""
        folders = []
        for library in self._steam_library_paths():
            try:
                text = (library / "steamapps" / f"appmanifest_{appid}.acf").read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            match = re.search(r'"installdir"\s+"([^"]+)"', text)
            if match:
                folders.append(library / "steamapps" / "common" / match.group(1))
        if not folders:
            for shortcut in self._shortcuts(with_folders=True):
                if shortcut["appid"] == appid:
                    folders.extend(shortcut["folders"])
        return folders

    def _anticheat(self, appid: str) -> str:
        MakoLayer.valid_appid(appid)
        return anticheat.detect(appid, self._game_folders(appid))

    def _opti_target(self, appid: str) -> dict | None:
        if not shutil.which("bwrap"):
            return None
        try:
            if int(appid) & 0x80000000:
                for shortcut in self._shortcuts(with_folders=True):
                    exe = shortcut["exe"]
                    if shortcut["appid"] == appid and exe.is_absolute() and exe.suffix.lower() == ".exe" and exe.is_file():
                        return optiscaler.scan(shortcut["folders"], exe.resolve(), self._opti().scan_cache)
                return None
            return optiscaler.scan(self._game_folders(appid), cache=self._opti().scan_cache)
        except OSError as error:
            decky.logger.warning(f"[Mako-Armada] could not scan {appid} for upscalers: {error}")
            return None

    # ----- MAKO binaries (package.json's remote_binary, in bin/) -----

    def _bin_dir(self) -> Path:
        return self._plugin_dir() / "bin"

    @staticmethod
    def _host_binaries(entries: list) -> list[dict]:
        """An entry with an "arch" is only for that architecture."""
        return [entry for entry in entries if str(entry.get("arch") or HOST_ARCH) == HOST_ARCH]

    def _remote_binaries(self) -> list[dict]:
        package = json.loads((self._plugin_dir() / "package.json").read_text(encoding="utf-8"))
        return self._host_binaries(package.get("remote_binary") or [])

    def _fetch_remote_binaries(self, bin_dir: Path, binaries: list) -> None:
        """What Decky's installer does after unzipping: every remote binary in bin/, checked against its SHA256."""
        bin_dir.mkdir(parents=True, exist_ok=True)
        for binary in binaries:
            target = bin_dir / binary["name"]
            if target.is_file() and _file_sha256(target) == binary["sha256hash"].lower():
                continue
            part = bin_dir / f".{binary['name']}.part"
            try:
                decky.logger.info(f"[Mako-Armada] downloading {binary['name']}")
                _download_file(binary["url"], part)
                if _file_sha256(part) != binary["sha256hash"].lower():
                    raise RuntimeError(f"{binary['name']} doesn't match its SHA256.")
                os.replace(part, target)
            finally:
                part.unlink(missing_ok=True)

    def _remove_obsolete_binaries(self) -> None:
        """bin/ keeps only package.json's remote binaries: 2.x's OptiScaler, ReShade and lsfg-vk downloads go."""
        bin_dir = self._bin_dir()
        if not bin_dir.is_dir():
            return
        keep = {entry["name"] for entry in self._remote_binaries()}
        for path in bin_dir.iterdir():
            if path.name in keep:
                continue
            try:
                shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
                decky.logger.info(f"[Mako-Armada] removed old binary {path.name}")
            except OSError as error:
                decky.logger.warning(f"[Mako-Armada] can't remove {path}: {error}")

    def _ensure_mako(self) -> None:
        """MAKO's two libraries installed and the same as bin/'s (a plugin update can bring new ones)."""
        layer = self._layer()
        with self._install_lock:
            wanted = [entry for entry in self._remote_binaries() if entry["name"] in (MAKO_LIB_NAME, VKD3D_LIB_NAME)]
            if len(wanted) != 2:
                raise RuntimeError("package.json doesn't list MAKO's libraries.")
            self._fetch_remote_binaries(self._bin_dir(), wanted)
            source, vkd3d = self._bin_dir() / MAKO_LIB_NAME, self._bin_dir() / VKD3D_LIB_NAME
            if (layer.installed() and _file_sha256(layer.lib_path) == _file_sha256(source)
                    and _file_sha256(layer.vkd3d_path) == _file_sha256(vkd3d)):
                return
            layer.install(source, vkd3d)
            decky.logger.info("[Mako-Armada] MAKO Renderer 4.6.0 installed")

    # ----- frame generation -----

    def _reconcile_fg(self, appid: str, blocked: bool, non_steam: bool = False) -> None:
        layer, vela = self._layer(), self._vela_fg()
        mako_state, vela_state = layer.status(appid), vela.status(appid)
        if blocked:
            if vela_state["enabled"]:
                vela.set(appid, False)
            if mako_state["enabled"]:
                layer.disable(appid)
            elif vela_state["enabled"]:
                layer.refresh_wrapper()
        elif self._cunny().status(appid)["enabled"]:
            if mako_state["enabled"]:
                if not vela_state["enabled"] and vela.layer_version():
                    vela.set(appid, True, mako_state["target_fps"])
                layer.disable(appid)
        elif vela_state["enabled"]:
            if not mako_state["enabled"] and layer.installed():
                dll = layer.find_dll(self._steam_library_paths())
                if dll:
                    layer.enable(appid, vela_state["target_fps"], non_steam, dll)
            vela.set(appid, False)
            layer.refresh_wrapper()

    def _fg_status(self, appid: str) -> dict:
        blocked = self._anticheat(appid)
        target = self._opti_target(appid) if not blocked else None
        with self._selection_lock:
            self._reconcile_fg(appid, bool(blocked))
            return self._game_status(appid, target, blocked)

    def _game_status(self, appid: str, target: dict | None, blocked: str) -> dict:
        layer, vela = self._layer(), self._vela_fg()
        npu = npu_pkg.installed_package(self._home())
        cunny = self._cunny().status(appid)
        dll, problem = "", ""
        if not cunny["enabled"]:
            status = layer.status(appid)
            dll = layer.find_dll(self._steam_library_paths())
            if status["enabled"] and layer.current_dll() != dll:
                layer.repair(dll)
            problem = "" if dll else LOSSLESS_MISSING_MESSAGE
            if not status["enabled"]:
                status["target_fps"] = vela.status(appid)["target_fps"]
        else:
            status = {**vela.status(appid), "installed": bool(npu and vela.layer_version())}
            if not npu and not blocked:
                problem = npu_pkg.rootless_problem()
        opti = self._opti()
        provider = "cunny" if cunny["enabled"] else opti.selected(appid)
        inputs = target["inputs"] if target else []
        if target and (provider in fsr_preview.PACKS or prefer_fsr_input(appid, target)):
            inputs = ["FSR 3.1"]
        options = []
        if not blocked:
            options = self._upscalers_for(target)
        return {
            "status": "success", **status, "lossless_dll": dll, "problem": problem,
            "fg_engine": "vela" if cunny["enabled"] else "mako",
            "anticheat": ANTICHEAT_MESSAGE.format(blocked) if blocked else "",
            "cunny": cunny["enabled"], "cunny_resolution": cunny["resolution"],
            "cunny_ready": bool(npu and self._cunny().layer_version()),
            "upscaler": provider,
            "upscaler_options": options,
            "upscaler_inputs": inputs,
            "upscaler_attempt": provider in fsr_preview.PACKS and fsr_preview.trial_marker(opti.root, appid).is_file(),
            "opti_ready": bool(opti.version("vela")), "xess_ready": bool(opti.version("xess")),
            "fsr_npu_ready": bool(npu and self._vela_npu().layer_version()),
        }

    def _fg_enable(self, appid: str, target_fps, non_steam: bool) -> dict:
        with self._selection_lock:
            blocked = self._anticheat(appid)
            if blocked:
                raise RuntimeError(ANTICHEAT_MESSAGE.format(blocked))
            if self._cunny().status(appid)["enabled"]:
                return self._enable_vela_fg(appid, target_fps)
            return self._enable_mako(appid, target_fps, non_steam)

    def _enable_mako(self, appid: str, target_fps, non_steam: bool) -> dict:
        layer = self._layer()
        dll = layer.find_dll(self._steam_library_paths())
        if not dll:
            raise RuntimeError(LOSSLESS_MISSING_MESSAGE)
        self._ensure_mako()
        if self._vela_fg().status(appid)["enabled"]:
            self._vela_fg().set(appid, False)
        entry = layer.enable(appid, target_fps, non_steam, dll)
        return {"status": "success", "fg_engine": "mako", "target_fps": entry["target_fps"], "wrapper": WRAPPER_TOKEN}

    def _enable_vela_fg(self, appid: str, target_fps) -> dict:
        layer, vela = self._layer(), self._vela_fg()
        layer._wrapper_is_ours()
        self._vela_npu_setup()
        entry = vela.set(appid, True, target_fps)
        layer.disable(appid)
        layer.refresh_wrapper()
        return {"status": "success", "fg_engine": "vela", "target_fps": entry["target_fps"], "wrapper": WRAPPER_TOKEN}

    # ----- Vela's shared NPU package and Vulkan layers -----

    def _vela_npu_setup(self, update: bool = False, installed_only: bool = False) -> list[str]:
        """Install or update Vela's NPU layers from one Vela ZIP and reuse the shared NPU service."""
        done = []
        with self._install_lock:
            home = self._home()
            layers = (("CuNNy", self._cunny()), ("Vela Frame Generation", self._vela_fg()),
                      ("FSR 4 NPU layer", self._vela_npu()))
            versions = [layer.layer_version() for _, layer in layers]
            installed = npu_pkg.installed_package(home)
            want_npu = (installed is None and not installed_only) or bool(update and installed and installed["mode"] == "user")
            want_layers = (not installed_only and not all(versions)) or bool(update and any(versions))
            assets = self._release_assets(VELA_REPO, use_cache=not update) if want_npu or want_layers else []
            if want_npu:
                npu = releases.newest(assets, VELA_NPU_RE)
                if not npu:
                    raise RuntimeError("Vela's latest release has no password-free NPU package.")
                if installed is None or int(npu["version"]) > installed["package"]:
                    problem = npu_pkg.rootless_problem()
                    if problem:
                        raise RuntimeError(problem)
                    npu_pkg.install_user_package(home, npu, _download_file, decky.logger)
                    done.append(f"NPU package {npu['version']}")
            if installed and installed["mode"] == "user" and not done and not installed_only and not npu_pkg.service_active():
                npu_pkg.start_service()
            if want_layers:
                vela = releases.newest(assets, VELA_ZIP_RE)
                if not vela:
                    raise RuntimeError("Vela's latest release has no ZIP with the NPU layers.")
                pending = [(label, layer) for (label, layer), version in zip(layers, versions)
                           if not version or releases.is_newer(version, vela["version"])]
                if pending:
                    if not vela["sha256"]:
                        raise RuntimeError("GitHub gave no SHA256 for Vela's zip.")
                    with tempfile.TemporaryDirectory(prefix="mako-armada-vela-") as tmp:
                        archive = Path(tmp) / "vela.zip"
                        decky.logger.info(f"[Mako-Armada] downloading Vela {vela['version']} for the NPU layers")
                        _download_file(vela["url"], archive)
                        if _file_sha256(archive) != vela["sha256"]:
                            raise RuntimeError("The downloaded Vela zip doesn't match GitHub's SHA256.")
                        for label, layer in pending:
                            layer.install_layer(archive, vela["version"])
                            done.append(f"{label} from Vela {vela['version']}")
            if done:
                self._cunny().migrate_manifest()
                self._layer().refresh_wrapper()
                self._cunny().remove_legacy_manifest()
        return done

    def _cunny_enable(self, appid: str, non_steam: bool, screen, previous_resolution: str) -> tuple[str, list[str]]:
        sizes = ([screen] if screen else []) + _panel_sizes()
        resolution = resolution_for(sizes)
        if not resolution:
            shown = f" This one is {screen[0]}×{screen[1]}." if screen and len(screen) == 2 else ""
            raise RuntimeError(UNSUPPORTED_SCREEN + shown)
        installed = self._vela_npu_setup()
        self._cunny().enable(appid, resolution, previous_resolution, non_steam)
        return resolution, installed

    @staticmethod
    def _install_opti_component(opti, name: str, asset: dict, label: str) -> None:
        if not asset["sha256"]:
            raise RuntimeError(f"GitHub gave no SHA256 for {label}'s zip.")
        with tempfile.TemporaryDirectory(prefix=f"mako-armada-{name}-") as tmp:
            archive = Path(tmp) / "component.zip"
            _download_file(asset["url"], archive)
            if _file_sha256(archive) != asset["sha256"]:
                raise RuntimeError(f"The downloaded {label} zip does not match GitHub's SHA256.")
            opti.install(name, archive, asset["version"])

    def _opti_setup(self, provider: str, update: bool = False) -> list[str]:
        opti = self._opti()
        preview = provider in fsr_preview.PACKS
        installed = []
        with self._install_lock:
            for name, repo, pattern in (("vela", VELA_REPO, VELA_ZIP_RE), ("xess", XESS_REPO, XESS_ZIP_RE)):
                version = opti.version(name)
                needed = name == "vela" or provider == "xess"
                minimum = fsr_preview.MIN_VELA if preview and name == "vela" else ""
                too_old = minimum and version and releases.is_newer(version, minimum)
                if not (needed and not version or update and version or too_old):
                    continue
                latest = releases.newest(
                    self._release_assets(repo, use_cache=not update, every_release=name == "xess"), pattern)
                if not latest:
                    raise RuntimeError(f"No compatible asset found for {repo}.")
                if minimum and releases.is_newer(latest["version"], minimum):
                    raise RuntimeError(f"These FSR 4 options need Vela OptiScaler {minimum} or newer.")
                if version and not releases.is_newer(version, latest["version"]):
                    continue
                self._install_opti_component(opti, name, latest, repo)
                label = "Vela OptiScaler" if name == "vela" else "XeSS SDK"
                installed.append(f"{label} {latest['version']}")
            if preview:
                fsr_preview.install(opti.root, provider, _download_file, _file_sha256)
        return installed

    @staticmethod
    def _upscalers_for(target: dict | None) -> list[str]:
        if not target:
            return ["cunny"]
        if not target.get("ffx_dx12"):
            return [*BASE_PROVIDERS, "cunny"]
        return [*PROVIDERS, "cunny"]

    def _set_upscaler(self, appid, provider, non_steam, screen, previous_resolution):
        with self._selection_lock:
            layer, opti = self._layer(), self._opti()
            layer.valid_appid(appid)
            layer._wrapper_is_ours()
            if provider not in (*PROVIDERS, "cunny", "off"):
                raise ValueError("Unknown upscaler")
            blocked = self._anticheat(appid)
            if blocked and provider != "off":
                raise RuntimeError(ANTICHEAT_MESSAGE.format(blocked))
            target = self._opti_target(appid) if not blocked else None
            if provider == "cunny":
                resolution, installed = self._cunny_enable(appid, non_steam, screen, previous_resolution)
                opti.set(appid, "off")
            else:
                installed = []
                if provider != "off":
                    if not target:
                        raise RuntimeError("No compatible upscaler input was found for this game.")
                    if provider not in self._upscalers_for(target):
                        raise RuntimeError("These FSR 4 options need a detected DirectX 12 FSR 3.1 input.")
                    installed = self._opti_setup(provider)
                    if provider == NPU_PROVIDER:
                        installed += self._vela_npu_setup()
                opti.set(appid, provider, target)
                previous = self._cunny().disable(appid)
                resolution = (previous or "Default") if previous is not None else None
            self._reconcile_fg(appid, bool(blocked), non_steam)
            layer.refresh_wrapper()
            return {"status": "success", "upscaler": provider, "resolution": resolution, "installed": installed,
                    "wrapper": WRAPPER_TOKEN, "game": self._game_status(appid, target, blocked)}

    async def _run(self, what: str, work, *args) -> dict:
        if not HOST_ARM64:
            return {"status": "error", "message": NOT_ARM64_MESSAGE}
        try:
            return await asyncio.to_thread(work, *args)
        except Exception as error:
            decky.logger.error(f"[Mako-Armada] {what} failed: {error}")
            return {"status": "error", "message": str(error)}

    async def get_fg_status(self, appid) -> dict:
        return await self._run("status", self._fg_status, str(appid))

    async def enable_fg(self, appid, target_fps=TARGET_FPS_MIN, non_steam: bool = False) -> dict:
        return await self._run("enable", self._fg_enable, str(appid), target_fps, bool(non_steam))

    async def disable_fg(self, appid) -> dict:
        def work(appid):
            with self._selection_lock:
                if self._vela_fg().status(appid)["enabled"]:
                    self._vela_fg().set(appid, False)
                self._layer().disable(appid)
                return {"status": "success"}
        return await self._run("disable", work, str(appid))

    async def set_cunny(self, appid, enabled: bool, non_steam: bool = False, screen=None,
                        previous_resolution: str = "") -> dict:
        """CuNNy on or off for a game. On, `screen` is the panel's screen size and `previous_resolution` Steam's
        resolution for the game, which turning it off gives back; the answer's `resolution` is what to set in Steam."""
        if enabled:
            return await self.set_upscaler(appid, "cunny", non_steam, screen, previous_resolution)
        def disable(appid):
            with self._selection_lock:
                if not self._cunny().status(appid)["enabled"]:
                    return {"status": "success", "resolution": None}
                return self._set_upscaler(appid, "off", non_steam, None, "")
        return await self._run("CuNNy off", disable, str(appid))

    async def set_upscaler(self, appid, provider, non_steam=False, screen=None, previous_resolution="") -> dict:
        return await self._run("set upscaler", self._set_upscaler, str(appid), provider, bool(non_steam), screen,
                               str(previous_resolution or ""))

    async def update_upscalers(self) -> dict:
        def work():
            with self._selection_lock:
                opti = self._opti()
                installed = self._opti_setup("off", update=True) if opti.version("vela") or opti.version("xess") else []
                installed.extend(self._vela_npu_setup(update=True, installed_only=True))
                return {"status": "success", "installed": installed}
        return await self._run("upscaler update", work)

    async def set_fg_target_fps(self, appid, target_fps) -> dict:
        def work(appid, target_fps):
            with self._selection_lock:
                vela = self._vela_fg()
                entry = (vela.set(appid, True, target_fps) if vela.status(appid)["enabled"]
                         else self._layer().set_target_fps(appid, target_fps))
                return {"status": "success", "target_fps": entry["target_fps"]}
        return await self._run("target FPS", work, str(appid), target_fps)

    # ----- panel -----

    async def get_host_info(self) -> dict:
        return {"status": "success", "arch": HOST_ARCH, "arm64": HOST_ARM64, "armada": HOST_ARMADA,
                "message": "" if HOST_ARM64 else NOT_ARM64_MESSAGE}

    async def list_installed_games(self) -> dict:
        def work():
            games = {game["appid"]: game for game in self._steam_games() + self._shortcuts()}
            return {"status": "success", "games": sorted(games.values(), key=lambda game: game["name"].lower())}
        try:
            return await asyncio.to_thread(work)
        except Exception as error:
            decky.logger.error(f"[Mako-Armada] game list failed: {error}")
            return {"status": "error", "message": str(error)}

    async def log_error(self, error: str) -> None:
        decky.logger.error(f"FRONTEND: {error}")

    # ----- plugin update (GitHub releases) -----

    def _installed_version(self) -> str:
        version = str(getattr(decky, "DECKY_PLUGIN_VERSION", "") or "").strip()
        if version:
            return version
        try:
            return str(json.loads((self._plugin_dir() / "package.json").read_text()).get("version") or "")
        except (OSError, ValueError):
            return ""

    @staticmethod
    def _release_assets(repo: str, use_cache: bool = True, every_release: bool = False) -> list[dict]:
        cached = Plugin._release_cache.get(repo)
        if use_cache and cached and time.time() - cached[0] < RELEASES_CACHE_SECONDS:
            return cached[1]
        started = time.monotonic()
        assets = releases.latest_assets(repo, _fetch, every_release, decky.logger.warning)
        Plugin._release_cache[repo] = (time.time(), assets)
        decky.logger.info(f"[Mako-Armada] read {repo}'s latest release in {time.monotonic() - started:.1f} s")
        return assets

    @staticmethod
    async def _within_deadline(work, *args):
        """work(*args) in a thread, given up on after CHECK_DEADLINE (the thread carries on and fills the cache)."""
        try:
            return await asyncio.wait_for(asyncio.to_thread(work, *args), CHECK_DEADLINE)
        except asyncio.TimeoutError:
            raise CheckTimeout() from None

    @staticmethod
    def _check_failed(repo: str, error: Exception) -> str:
        """What the panel says for a repository that couldn't be read."""
        if isinstance(error, CheckTimeout):
            decky.logger.warning(f"[Mako-Armada] update check for {repo} took over {CHECK_DEADLINE} s")
            return f"GitHub didn't answer within {CHECK_DEADLINE} s. Try again in a moment."
        decky.logger.warning(f"[Mako-Armada] update check failed for {repo}: {error}")
        return f"Could not reach GitHub: {error}"

    def _latest_release(self, use_cache: bool = True) -> dict | None:
        """Newest published release (no drafts, no pre-releases) that carries the plugin zip."""
        return releases.newest(self._release_assets(PLUGIN_REPO, use_cache, every_release=True), PLUGIN_ZIP_RE)

    def _plugin_name(self) -> str:
        return getattr(decky, "DECKY_PLUGIN_NAME", "") or PLUGIN_NAME

    async def get_plugin_update_status(self, force: bool = False) -> dict:
        installed = self._installed_version()
        try:
            latest = await self._within_deadline(self._latest_release, not force)
        except Exception as error:
            return {"status": "error", "installed_version": installed, "message": self._check_failed(PLUGIN_REPO, error)}
        if not latest:
            return {"status": "success", "installed_version": installed, "latest_version": None, "update_available": False}
        return {
            "status": "success",
            "plugin_name": self._plugin_name(),
            "installed_version": installed,
            "latest_version": latest["version"],
            "update_available": releases.is_newer(installed, latest["version"]),
            "url": latest["url"],
            "size": latest["size"],
            "notes": latest["notes"],
        }

    async def get_component_updates(self, force: bool = False) -> dict:
        """The newest Vela release with its NPU package, and the newest XeSS SDK, both read at once. One that can't be
        read says why; the other still shows."""
        async def newest(repo: str, *patterns) -> tuple[list, str]:
            try:
                assets = await self._within_deadline(self._release_assets, repo, not force, repo == XESS_REPO)
            except Exception as error:
                return [None] * len(patterns), self._check_failed(repo, error)
            return [releases.newest(assets, pattern) for pattern in patterns], ""

        def installed() -> tuple:
            opti = self._opti()
            return (npu_pkg.installed_package(self._home()), self._cunny().layer_version(),
                    self._vela_fg().layer_version(), opti.version("vela"), opti.version("xess"))

        try:
            ((vela, npu), vela_error), ((xess,), xess_error), versions = await asyncio.gather(
                newest(VELA_REPO, VELA_ZIP_RE, VELA_NPU_RE),
                newest(XESS_REPO, XESS_ZIP_RE),
                asyncio.to_thread(installed),
            )
        except Exception as error:
            decky.logger.error(f"[Mako-Armada] component update check failed: {error}")
            return {"status": "error", "message": str(error)}
        installed_npu, layer, fg_layer, opti, xess_installed = versions
        npu_latest = int(npu["version"]) if npu else None
        update = (
            bool(vela and (layer or fg_layer) and any(releases.is_newer(version, vela["version"])
                                                     for version in (layer, fg_layer)))
            or bool(installed_npu and installed_npu["mode"] == "user" and npu_latest
                    and npu_latest > installed_npu["package"]))
        return {"status": "success", "components": [
            {
                "id": "vela",
                "name": "Vela",
                "latest_version": vela["version"] if vela else None,
                "npu_latest": npu_latest,
                "npu_installed": installed_npu["package"] if installed_npu else None,
                "npu_mode": installed_npu["mode"] if installed_npu else None,
                "layer_installed": layer or None,
                "fg_installed": fg_layer or None,
                "opti_installed": opti or None,
                "update_available": update or bool(opti and vela and releases.is_newer(opti, vela["version"])),
                "message": vela_error,
            },
            {"id": "xess", "name": "XeSS SDK", "latest_version": xess["version"] if xess else None,
             "installed_version": xess_installed or None, "message": xess_error,
             "update_available": bool(xess_installed and xess and releases.is_newer(xess_installed, xess["version"]))},
        ]}

    @staticmethod
    def _existing_parent(path: Path) -> Path:
        while not path.exists():
            path = path.parent
        return path

    def _remove_obsolete_plugin_files(self, plugin_dir: Path, keep: set) -> None:
        """Deletes what's in the plugin folder but not in `keep`, then the folders left empty. Files Decky keeps
        root-owned (directly in the plugin folder) can't be deleted and stay."""
        removed = []
        for root, dirs, names in os.walk(plugin_dir, topdown=False):
            root_path = Path(root)
            for name in names + [d for d in dirs if (root_path / d).is_symlink()]:
                path = root_path / name
                if path in keep:
                    continue
                try:
                    path.unlink()
                    removed.append(str(path.relative_to(plugin_dir)))
                except OSError as error:
                    decky.logger.warning(f"[Mako-Armada] can't remove old {path}: {error}")
            if root_path != plugin_dir and not root_path.is_symlink():
                try:
                    root_path.rmdir()
                except OSError:
                    pass
        if removed:
            decky.logger.info(f"[Mako-Armada] removed old plugin files: {removed}")

    def _apply_plugin_update(self, latest: dict) -> list[str]:
        """Writes the release zip over this plugin. Decky owns the plugin folder itself (only files already in it can
        be replaced) and plugin.json, so nothing is written until every file is known to be writable, the zip matches
        GitHub's SHA256 and the new package.json's remote binaries are in bin/. Files the release doesn't have go."""
        if not latest.get("sha256"):
            raise RuntimeError("GitHub gave no SHA256 for the release zip.")
        plugin_dir = self._plugin_dir()
        with tempfile.TemporaryDirectory(prefix="mako-armada-update-") as tmp:
            archive = Path(tmp) / "plugin.zip"
            _download_file(latest["url"], archive)
            if _file_sha256(archive) != latest["sha256"]:
                raise RuntimeError("The downloaded zip doesn't match GitHub's SHA256.")
            files, release_files = {}, set()
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    parts = Path(info.filename).parts[1:]   # drop the zip's top folder
                    if info.is_dir() or not parts:
                        continue
                    if ".." in parts or Path(info.filename).is_absolute():
                        raise RuntimeError(f"Unsafe path in the zip: {info.filename}")
                    data = zf.read(info)
                    target = plugin_dir.joinpath(*parts)
                    release_files.add(target)
                    if not (target.is_file() and _file_sha256(target) == hashlib.sha256(data).hexdigest()):
                        files[target] = data
        # Decky owns plugin.json because it controls backend permissions. Keep compatible manifests in place.
        # Decky's installer applies the Jedi-Armada rename when an updated manifest is read-only.
        manifest = plugin_dir / "plugin.json"
        if manifest in files and manifest.exists() and not os.access(manifest, os.W_OK):
            try:
                installed_manifest = json.loads(manifest.read_text(encoding="utf-8"))
                release_manifest = json.loads(files[manifest])
            except ValueError:
                installed_manifest, release_manifest = None, {}
            if isinstance(installed_manifest, dict) and isinstance(release_manifest, dict):
                old_name, new_name = installed_manifest.get("name"), release_manifest.get("name")
                same_plugin = old_name == new_name or (old_name, new_name) == ("Mako-Armada", PLUGIN_NAME)
                if same_plugin and all(installed_manifest.get(key) == release_manifest.get(key)
                                       for key in ("flags", "api_version")):
                    decky.logger.info("[Mako-Armada] Keeping the installed plugin.json")
                    del files[manifest]
        blocked = [
            str(path.relative_to(plugin_dir)) for path in files
            if not (os.access(path, os.W_OK) if path.exists() else os.access(self._existing_parent(path), os.W_OK))
        ]
        if blocked:
            raise RuntimeError("Can't write " + ", ".join(blocked) + ". Install the update from Decky's settings instead.")
        package = json.loads(files.get(plugin_dir / "package.json") or (plugin_dir / "package.json").read_bytes())
        binaries = self._host_binaries(package.get("remote_binary") or [])
        self._remove_obsolete_plugin_files(plugin_dir, release_files | {plugin_dir / "bin" / b["name"] for b in binaries})
        self._fetch_remote_binaries(plugin_dir / "bin", binaries)
        # main.py last: if anything fails before it, the plugin that runs is still the old one.
        for path in sorted(files, key=lambda p: (p == plugin_dir / "main.py", p == plugin_dir / "dist" / "index.js")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(files[path])
        return [str(path.relative_to(plugin_dir)) for path in files]

    async def install_plugin_update(self) -> dict:
        installed = self._installed_version()
        try:
            latest = await asyncio.to_thread(self._latest_release, False)
            if not latest or not releases.is_newer(installed, latest["version"]):
                return {"status": "error", "message": "No newer release to install."}
            changed = await asyncio.to_thread(self._apply_plugin_update, latest)
            decky.logger.info(f"[Mako-Armada] updated {installed} -> {latest['version']}: {changed}")
            return {"status": "success", "plugin_name": self._plugin_name(), "version": latest["version"]}
        except Exception as error:
            decky.logger.error(f"[Mako-Armada] plugin update failed: {error}")
            return {"status": "error", "message": str(error)}

    # ----- Decky lifecycle -----

    def _on_load(self) -> None:
        with self._selection_lock:
            self._remove_obsolete_binaries()
            layer, cunny = self._layer(), self._cunny()
            cunny.migrate_manifest()
            layer.remove_legacy()
            layer.repair(layer.find_dll(self._steam_library_paths()))
            for appid in set(layer.enabled_apps()) | self._vela_fg().enabled_apps():
                blocked = bool(self._anticheat(appid))
                self._reconcile_fg(appid, blocked)
            layer.refresh_wrapper()
            cunny.remove_legacy_manifest()

    async def _main(self):
        if HOST_ARM64:
            try:
                await asyncio.to_thread(self._on_load)
            except Exception as error:
                decky.logger.error(f"[Mako-Armada] load failed: {error}")
        decky.logger.info(f"Mako-Armada loaded (host {HOST_ARCH}, Armada: {HOST_ARMADA})")

    async def _unload(self):
        decky.logger.info("Mako-Armada unloaded")

    async def _uninstall(self):
        # On x86_64 ~/.jedi-lsfg belongs to the x86_64 Jedi plugins, if any: nothing of this one is there.
        if not HOST_ARM64:
            return
        try:
            self._layer().uninstall()
            self._cunny().uninstall()
            self._vela_fg().uninstall()
            self._vela_npu().uninstall()
            self._opti().uninstall()
            # The NPU package is shared with Vela's plugin: it stays while that one is installed.
            installed = npu_pkg.installed_package(self._home())
            if installed and installed["mode"] == "user" and not self._vela_plugin_installed():
                npu_pkg.remove_user_package(self._home(), decky.logger)
        except Exception as error:
            decky.logger.error(f"[Mako-Armada] uninstall cleanup failed: {error}")

    def _vela_plugin_installed(self) -> bool:
        for manifest in self._plugin_dir().parent.glob("*/plugin.json"):
            try:
                if json.loads(manifest.read_text(encoding="utf-8")).get("name") == "Vela":
                    return True
            except (OSError, ValueError, AttributeError):
                continue
        return False
