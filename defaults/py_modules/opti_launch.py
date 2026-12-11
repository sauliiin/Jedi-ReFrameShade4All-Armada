"""Run a Proton game with a private OptiScaler overlay."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import anticheat
import fsr_preview


FSR_PROVIDER = "amd_fidelityfx_upscaler_vk.dll"
OPTIPATCHER = "OptiScaler/plugins/OptiPatcher.asi"
VELA_FILES = ("dxgi.dll", OPTIPATCHER, FSR_PROVIDER)
XESS_DLL = "libxess.dll"
# FSR 4.1 Lite · NPU: Vela's FSR 4 Fast, with its network on the NPU through VK_LAYER_VELA_npu (vela_npu.py).
NPU_PROVIDER = "fsr4lite"
NPU_LOG_LIMIT = 1 << 20
BASE_PROVIDERS = (NPU_PROVIDER, "xess")
PROVIDERS = (*fsr_preview.PACKS, *BASE_PROVIDERS)


class ProtectedGame(Exception):
    pass


def prefer_fsr_input(appid, target):
    """Silent Hill f can flicker through DLSS. Prefer its FSR 3.1 input when detected."""
    return "FSR 3.1" in target["inputs"] and (
        appid == "2947440" or Path(target["exe"]).name.lower() in {"shf.exe", "shf-win64-shipping.exe"}
    )


def component(root, name):
    version = (root / f"{name}.version").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)+", version):
        raise ValueError(f"Invalid {name} version")
    return root / name / version


def npu_log(root, appid):
    return root / "games" / f"{appid}-npu.log"


def live_settings(choice, env):
    """Vela's live file, which its OptiScaler fork reads through VELA_LIVE_PATH. npu=2 makes the fork ask the FSR 4
    provider for the NPU, which the wrapper's VELA_NPU=1 loads the layer for; npuexact=1 is Vela's default schedule."""
    if choice != NPU_PROVIDER:
        return ""
    npu = "npu=2\nnpuexact=1\n" if env.get("VELA_NPU") == "1" else "npu=0\n"
    return "model=fsr4fast\n" + npu


def wine_path(path):
    return "Z:" + str(path).replace("/", "\\")


def scaler_ini(choice, inputs, live, xess, log, *, fsr_input_only=False, root=None, fsr_pattern=False):
    fsr = choice == NPU_PROVIDER
    preview = choice in fsr_preview.PACKS
    if preview:
        dx11, dx12, vk = "auto", fsr_preview.CUSTOM_NAME, "auto"
    else:
        dx11, dx12, vk = ("sgsr3_12", "sgsr3", "sgsr3") if fsr else ("xess_12", "xess", "xess")
    other_inputs = str(not fsr_input_only).lower()
    spoof = str(not fsr_input_only and "DLSS" in inputs and not {"XeSS", "FSR 3.1"}.intersection(inputs)).lower()
    config = (
        f"[Upscalers]\nDx11Upscaler={dx11}\nDx12Upscaler={dx12}\nVulkanUpscaler={vk}\n"
        "[FrameGen]\nEnabled=false\nFGInput=nofg\nFGOutput=nofg\n"
        f"[Spoofing]\nDxgi={spoof}\n"
        f"[Plugins]\nLoadAsiPlugins={other_inputs}\n"
        f"[Inputs]\nEnableDlssInputs={other_inputs}\nEnableXeSSInputs={other_inputs}\nEnableFfxInputs=true\n"
        "UseFfxInputs=true\nUseFsr2Inputs=true\nUseFsr3Inputs=true\n"
        f"Fsr2Pattern={'true' if fsr_pattern else 'auto'}\nFsr3Pattern={'true' if fsr_pattern else 'auto'}\n"
        "[Menu]\nDisableSplash=true\nShortcutKey=-1\nFGShortcutKey=-1\n"
        f"[Log]\nLogToFile=true\nLogLevel=2\nLogFileName={wine_path(log)}\n"
        f"[Vela]\nVelaLivePath={wine_path(live)}\n"
    )
    if xess:
        config += f"[Libraries]\nXeSSPath={wine_path(xess)}\n"
    if preview:
        pack = fsr_preview.pack_path(root, choice)
        config += f"[Libraries]\nOptiDllPath={wine_path(pack)}\n"
        config += "[FSR]\nUpscalerIndex=0\nFsr4EnableWatermark=false\n"
        config += f"[{fsr_preview.CUSTOM_NAME}]\nUpscalerIndex=0\n"
    return config


def target_dir(args, root, preferred):
    for arg in args:
        exe = Path(arg)
        if (exe.is_absolute() and exe.suffix.lower() == ".exe" and exe.is_file()
                and exe.resolve().is_relative_to(root)):
            if exe.name.lower() in {"playrdr2.exe", "playrdr.exe", "playgtav.exe", "playgtaiv.exe"}:
                raise ValueError(f"{exe.name} requires the Rockstar launcher")
            actual = exe.resolve().parent
            # Unreal often starts a root stub which then opens the shipping executable.
            if actual != root or preferred.parent == root:
                return actual
            break
    if not preferred.is_file():
        raise ValueError("Windows game executable not found")
    return preferred.parent


def overlay_args(bwrap, game, layer, work, sources):
    mounts = [bwrap, "--dev-bind", "/", "/", "--overlay-src", str(layer),
              "--overlay", str(game), str(work), str(game)]
    for relative, source in sources.items():
        # A symlink at a bind destination could redirect the mount outside the game.
        target = game
        for part in Path(relative).parts:
            target = target / part
            if target.is_symlink():
                raise ValueError(f"{target.name} is a symlink")
        if target.is_dir() or not source.is_file():
            raise ValueError(f"Cannot mount {relative}")
        placeholder = layer / relative
        placeholder.parent.mkdir(parents=True, exist_ok=True)
        placeholder.touch()
        mounts.extend(("--ro-bind", str(source), str(target)))
    return mounts


def run_preview(command, env, started, marker):
    """A power loss or failed game run leaves a one-shot launch marker."""
    try:
        with marker.open("x") as file:
            identity = os.fstat(file.fileno()).st_ino
            file.write("Upscaler test running\n")
            file.flush()
            os.fsync(file.fileno())
    except FileExistsError:
        raise ValueError("Previous upscaler test attempt did not finish. Select Off before retrying.") from None
    directory = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    result = subprocess.run(command, env=env)
    if result.returncode == 0 or not started.exists():
        try:
            if marker.stat().st_ino == identity:
                marker.unlink()
        except FileNotFoundError:
            pass
    return result


def launch(root, appid, settings, args):
    install = Path(settings["root"]).resolve(strict=True)
    preferred = Path(settings["exe"]).resolve(strict=True)
    if not preferred.is_relative_to(install):
        raise ValueError("Executable is outside its installation")
    game = target_dir(args, install, preferred)
    if anticheat.detect(appid, (install, game)):
        raise ProtectedGame
    if any(path.name.lower() in {"dxgi.dll", "optiscaler.ini"} for path in game.iterdir()):
        raise ValueError("The game already has a DXGI proxy or OptiScaler configuration")
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise ValueError("bubblewrap is unavailable")
    choice = settings["provider"]
    if choice not in PROVIDERS:
        raise ValueError("Unknown upscaler")
    preview = choice in fsr_preview.PACKS
    if preview and not settings.get("ffx_dx12"):
        raise ValueError("No DirectX 12 FSR 3.1 input was detected")
    if preview and not fsr_preview.installed(root, choice):
        raise ValueError("The FSR 4 runtime files are incomplete")
    vela = component(root, "vela")
    xess = component(root, "xess") / XESS_DLL if choice == "xess" else None
    if xess and not xess.is_file():
        raise ValueError("XeSS SDK is incomplete")
    sources = {name: vela / name for name in VELA_FILES if name != FSR_PROVIDER or choice == NPU_PROVIDER}
    env = dict(os.environ)
    overrides = env.get("WINEDLLOVERRIDES", "").split(";")
    for override in overrides:
        names, _, value = override.lower().partition("=")
        if "dxgi" in [name.strip() for name in names.split(",")]:
            if value.strip() not in ("n", "native", "n,b", "native,builtin"):
                raise ValueError("Wine launch options override DXGI")
            break
    else:
        env["WINEDLLOVERRIDES"] = ";".join([*filter(None, overrides), "dxgi=n,b"])
    if choice == NPU_PROVIDER:
        # The provider reads its Fast mode from Vela's own live file or from VELA_FAST, not from VELA_LIVE_PATH.
        env["VELA_FAST"] = "1"
        layer_log = npu_log(root, appid)
        if env.get("VELA_NPU") == "1" and layer_log.is_file() and layer_log.stat().st_size > NPU_LOG_LIMIT:
            layer_log.write_bytes(b"")   # the layer appends to it every run
    vkd3d = env.get("VKD3D_CONFIG", "").split(",")
    if not {"descriptor_heap", "no_descriptor_heap"}.intersection(v.strip() for v in vkd3d):
        env["VKD3D_CONFIG"] = ",".join([*filter(None, vkd3d), "no_descriptor_heap"])
    with tempfile.TemporaryDirectory(prefix=f".mako-{appid}-", dir=install.parent) as temporary:
        work = Path(temporary) / "work"
        work.mkdir()
        with tempfile.TemporaryDirectory(prefix="launch-", dir=root) as scratch:
            scratch = Path(scratch)
            layer = scratch / "layer"
            config = scratch / "OptiScaler.ini"
            live = scratch / "live.ini"
            live.write_text(live_settings(choice, env), encoding="ascii")
            env["VELA_LIVE_PATH"] = wine_path(live)
            log = root / "games" / f"{appid}.log"
            config.write_text(
                scaler_ini(choice, set(settings["inputs"]), live, xess, log,
                           fsr_input_only=preview or prefer_fsr_input(appid, settings), root=root,
                           fsr_pattern=bool(settings.get("fsr_pattern"))),
                encoding="utf-8",
            )
            sources["OptiScaler.ini"] = config
            mounts = overlay_args(bwrap, game, layer, work, sources)
            started = scratch / "started"
            # Retry only when setup failed before the command began. A game exit stays a game exit.
            inside = 'touch -- "$1" || exit 125; shift; exec "$@"'
            command = [*mounts, "--", "/bin/sh", "-c", inside, "mako", str(started), *args]
            if preview:
                result = run_preview(command, env, started, fsr_preview.trial_marker(root, appid))
            else:
                result = subprocess.run(command, env=env)
            return result.returncode if started.exists() else None


def main():
    _, folder, appid, *args = sys.argv
    root = Path(folder)
    try:
        settings = json.loads((root / "games" / f"{appid}.json").read_text(encoding="utf-8"))
        result = launch(root, appid, settings, args)
        if result is not None:
            return result if result >= 0 else 128 - result
        print("[Mako-Armada] OptiScaler mount failed", file=sys.stderr)
    except ProtectedGame:
        os.environ["DISABLE_MAKO"] = "1"
        print("[Mako-Armada] Anti-cheat detected", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"[Mako-Armada] OptiScaler: {error}", file=sys.stderr)
    os.execvp(args[0], args)


if __name__ == "__main__":
    sys.exit(main())
