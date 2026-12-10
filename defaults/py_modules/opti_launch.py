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


FSR_PROVIDER = "amd_fidelityfx_upscaler_vk.dll"
OPTIPATCHER = "OptiScaler/plugins/OptiPatcher.asi"
VELA_FILES = ("dxgi.dll", OPTIPATCHER, FSR_PROVIDER)
XESS_DLL = "libxess.dll"
PROVIDERS = ("fsr4lite", "xess")


class ProtectedGame(Exception):
    pass


def component(root, name):
    version = (root / f"{name}.version").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)+", version):
        raise ValueError(f"Invalid {name} version")
    return root / name / version


def wine_path(path):
    return "Z:" + str(path).replace("/", "\\")


def scaler_ini(choice, inputs, live, xess, log):
    fsr = choice == "fsr4lite"
    dx11, dx12, vk = ("sgsr3_12", "sgsr3", "sgsr3") if fsr else ("xess_12", "xess", "xess")
    spoof = str("DLSS" in inputs and not {"XeSS", "FSR 3.1"}.intersection(inputs)).lower()
    config = (
        f"[Upscalers]\nDx11Upscaler={dx11}\nDx12Upscaler={dx12}\nVulkanUpscaler={vk}\n"
        "[FrameGen]\nEnabled=false\nFGInput=nofg\nFGOutput=nofg\n"
        f"[Spoofing]\nDxgi={spoof}\n"
        "[Plugins]\nLoadAsiPlugins=true\n"
        "[Inputs]\nEnableDlssInputs=true\nEnableXeSSInputs=true\nEnableFfxInputs=true\n"
        "UseFfxInputs=true\nUseFsr2Inputs=true\nUseFsr3Inputs=true\n"
        "[Menu]\nDisableSplash=true\nShortcutKey=-1\nFGShortcutKey=-1\n"
        f"[Log]\nLogToFile=true\nLogLevel=2\nLogFileName={wine_path(log)}\n"
        f"[Vela]\nVelaLivePath={wine_path(live)}\n"
    )
    if xess:
        config += f"[Libraries]\nXeSSPath={wine_path(xess)}\n"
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
    vela = component(root, "vela")
    xess = component(root, "xess") / XESS_DLL if choice == "xess" else None
    if xess and not xess.is_file():
        raise ValueError("XeSS SDK is incomplete")
    sources = {name: vela / name for name in VELA_FILES if name != FSR_PROVIDER or not xess}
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
            live.write_text("model=fsr4fast\nnpu=0\n" if not xess else "", encoding="ascii")
            env["VELA_LIVE_PATH"] = wine_path(live)
            log = root / "games" / f"{appid}.log"
            config.write_text(scaler_ini(choice, set(settings["inputs"]), live, xess, log), encoding="utf-8")
            sources["OptiScaler.ini"] = config
            mounts = overlay_args(bwrap, game, layer, work, sources)
            started = scratch / "started"
            # Retry only when setup failed before the command began. A game exit stays a game exit.
            inside = 'touch -- "$1" || exit 125; shift; exec "$@"'
            result = subprocess.run([*mounts, "--", "/bin/sh", "-c", inside, "mako", str(started), *args], env=env)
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
