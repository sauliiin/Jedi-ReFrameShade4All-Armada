# Jedi-Armada

**Frame generation and upscaling for [Armada](https://github.com/armada-os/armada) handhelds (Snapdragon, Adreno GPU), from one Decky panel. [MAKO Renderer](https://github.com/eugeniosegala/MAKO) 4.6.0, built for ARM64, runs [Lossless Scaling](https://store.steampowered.com/app/993090/Lossless_Scaling/)'s frame generation in your games, with a target FPS per game from 60 to 120. CuNNy HQ, from [Vela](https://github.com/zrprod9-cmyk/vela), upscales a game 2× on the NPU from half the screen.**

Formerly *Mako-Armada* and *Jedi ReFrameShade4All — Armada*.

## What you need

- **Armada**, or another ARM64 Linux with Decky Loader. On a Steam Deck or another x86_64 PC the panel says it doesn't run there.
- **For MAKO: Lossless Scaling, bought and installed from Steam.** Any branch works, the default one included. MAKO reads the frame generation model from its DLL; nothing of Lossless Scaling is bundled.
- **For Vela Frame Generation and CuNNy: Armada 20261206 or newer**, which lets apps use the NPU without root. CuNNy also needs a 1920×1080, 1920×1200 or 2560×1440 screen.
- **For FSR or XeSS:** a compatible Windows game running under Proton and a bubblewrap build with overlay support.

## Use

1. Open the plugin and **pick a game**.
2. Pick an **Upscaler**. **CuNNy HQ · NPU** is available alongside any FSR or XeSS options detected for the game.
3. For frame generation, set the **Target FPS** (60–120) and turn on the engine shown in the panel.
4. Start the game.

Selecting CuNNy uses Vela Frame Generation. Other upscaler selections, including **Off**, use MAKO. Changing engines keeps frame generation on when the receiving engine is already installed and has what it needs. Restart the game to load the selected engine. Games with a detected anti-cheat have both controls locked.

### MAKO

MAKO's Fractional Adaptive mode fills the gap between the game's own frame rate and the target with generated frames, in steps like 1.1×, 1.5× or 2.2×, up to 4×. A game that already runs at the target gets no generated frames. Changing the target while the game runs applies right away.

- Frame generation needs a steady base: cap the game's frame rate or turn VSync on if it doesn't show up.
- If MAKO can't start frame generation in a game, it keeps the game's own frames and **the game still runs**.

### FSR and XeSS

FSR 4.1 Lite uses Vela's **FSR 4 Fast** mode on the GPU. The **XeSS 3.0** option uses the Super Resolution DLL from Intel's XeSS 3.0 SDK with Vela's OptiScaler fork. Select the compatible upscaler listed in the panel in the game's graphics menu. Set quality or performance in the game and restart it after switching providers in the plugin.

**XeSS 2.0.2.53 · Test** downloads the older Super Resolution DLL from Intel's XeSS SDK 2.1.0 on first use. In **Silent Hill f**, select **FSR 3.1** in the game, choose the XeSS test option in the plugin, and restart the game. If the test crashes or the device restarts, the following launch skips the test runtime. Select **Off**, then reselect it to retry.

The plugin looks for the game's upscaler DLLs. Some games compile their upscaler into the executable and show CuNNy as a result. FSR and XeSS use a private bubblewrap overlay at launch to load OptiScaler. If the mount fails, the game starts with its usual files.

### FSR 4 for DirectX 12

Games with a detected DirectX 12 FSR 3.1 input also offer **FSR 4.0.2c INT8**, **Cyboman FSR 4.1.2 Lite Lossy**, and **HelixSR HLX FSR 4**. The AMD FSR 4.1.2 models and Valve FSR 4.1.1 INT8 are marked **Test** and still show diagnostic overlays. Those options need `7z`, `7zz`, `7za`, or `bsdtar` to open the FidelityFX SDK archive. The plugin downloads the selected runtime on first use.

In **Silent Hill f**, select **FSR 3.1** in the game's graphics menu, choose an FSR 4 option in the plugin and restart the game. If a launch crashes or the device restarts, the following launch skips the selected runtime. Select **Off**, then reselect the FSR 4 option to retry.

### CuNNy

CuNNy HQ is the highest-quality network of Vela's universal NPU upscaler. With it on, Steam's resolution for the game is set to half the screen (960×540 on a 1080p screen, 960×600 on 1200p, 1280×720 on 1440p), and the network upscales each frame 2× to the screen on the NPU, leaving the GPU to the game. Its settings are fixed: no extra sharpening, edge smoothing before and after the network, no temporal pass.

- CuNNy and Vela Frame Generation share the same NPU package and download both Vulkan layers from a single [Vela release ZIP](https://github.com/zrprod9-cmyk/vela/releases) on first use. The plugin reuses an installed Vela NPU package and starts the user service as needed.
- Turning CuNNy off gives the game back the resolution it had, and a running game shows its own frames at once.
- Vela's NPU package and layer are **Vela's**, under its licenses (GPL-3.0, with Qualcomm's QNN runtime in the package under Qualcomm's). This plugin downloads them on the device and doesn't redistribute them.

> ⚠️ **Experimental.** MAKO doesn't support Armada itself yet. This build is made here, and the Odin 3 and Thor (Adreno 830) are experimental on Armada's Turnip driver ([armada#748](https://github.com/armada-os/armada/issues/748), [armada#863](https://github.com/armada-os/armada/issues/863)). If a game doesn't start with MAKO on, turn it off for that game.

## Install and update

**New install:** Decky → Settings → Developer → **Install Plugin from URL**, with the zip of the [latest release](https://github.com/sauliiin/Jedi-ReFrameShade4All-Armada/releases/latest). Later releases install from the panel's **Updates** section.

**From Mako-Armada:** Use **Check for updates** to get the features and the new panel title. To show the new name in Decky's plugin list, install the ZIP named `Jedi-Armada-3.6.0-decky.zip` through Decky's **Install Plugin from URL**. Restart Decky if its plugin list still shows the old name.

**From Jedi ReFrameShade4All — Armada 2.x:**

1. In 2.x, press **Remove All** on every game that has OptiScaler or ReShade. 3.0.0 can't remove them.
2. Install 3.0.0 with Decky's **Install Plugin from URL**, as above. The panel's own update can't do this one: the plugin's name changed, and Decky keeps the file that holds the name read-only.
3. Restart Decky (or the device) to clear the old entry from the plugin list.

Games that had frame generation on keep it, all on MAKO, at a 60 FPS target. The lsfg-vk layer 2.x installed is deleted.

**The Updates section** checks this repository's releases and installs a newer plugin with one press. It also shows the upscalers' parts, installed and newest:

- **CuNNy**, **Vela OptiScaler** and **Vela's NPU package** from [Vela](https://github.com/zrprod9-cmyk/vela). An NPU package installed as a system extension is updated from Vela.
- **[Intel XeSS SDK](https://github.com/intel/xess)**, for XeSS 3.0. **Update upscalers** updates installed components when a new version is available.

GitHub's API allows 60 requests an hour per public IP, shared by the whole network. When it refuses, the check reads the same facts from github.com's release pages. A check answers within 40 seconds; one that takes longer says so.

## How it works

- **Launch options.** Turning MAKO or an upscaler on puts `~/.jedi-lsfg` right before `%command%`, or before Armada's `/usr/libexec/armada/armada-game-launch` when the game has it. Frame generation on Armada came up only in that order ([armada#509](https://github.com/armada-os/armada/issues/509)). Turning both controls off removes the wrapper.
- **The wrapper** (`~/.jedi-lsfg`) turns MAKO's layer on for the games enabled in the panel: `ENABLE_MAKO=1`, `MAKO_CONFIG`, `MAKO_PROFILE=jedi-<appid>`. It also turns gamescope's WSI layer off, which otherwise takes the frames past the frame generation layer in Game Mode, and turns other lsfg-vk layers off. For a CuNNy game it exports what Vela's own plugin sets: `VELA_NPUSR=1`, `VELA_NPUSR_MODEL=cunny_hq`, the resolution, the fixed settings, the live file and gamescope's WSI on. Other games pass straight through.
- **Anti-cheat.** A game counts as having one when its folder has the files of a known anti-cheat, or when it is on a short list of games whose anti-cheat lives elsewhere. MAKO is turned off at load for games that had it on before 3.2.0.
- **Files.**
  - `~/.local/lib/jedi-mako/`: MAKO's layer and the vkd3d-shader it loads.
  - `~/.local/share/vulkan/implicit_layer.d/VkLayer_JEDI_MAKO_render.json`: the layer's manifest.
  - `~/.config/jedi-lsfg-vk/mako-arm64.toml`: one MAKO profile per game. MAKO rereads it while the game runs.
  - `~/.config/jedi-lsfg-vk/arm-lsfg.json`: the plugin's own list of games.
  - `~/.local/lib/mako-armada/`: the CuNNy and Vela Frame Generation layers and their private manifests. The launch wrapper puts CuNNy above Frame Generation in the Vulkan layer order.
  - `~/.config/jedi-lsfg-vk/cunny.json` and `cunny-live/<appid>.ini`: CuNNy's games, and the switch the layer rereads while a game runs.
  - `~/.config/jedi-lsfg-vk/vela-fg-live/<appid>.ini`: frame generation switch and target FPS. The loaded layer rereads this file while the game runs.
  - `~/.local/share/mako-armada/optiscaler/`: OptiScaler and XeSS downloads, per-game settings and OptiScaler logs.
  - `~/.local/share/vela/npu/` and `~/.config/systemd/user/vela-npu.service`: Vela's NPU package and its service, in the same place Vela's plugin uses, so the two share one copy.

  Every file is written under a temporary name and then renamed into place, so a running game never reads a half-written file.
- **Lossless Scaling's default branch** ships DirectX shaders only. MAKO translates them to Vulkan with vkd3d-shader, in FP32.
- **Uninstall** leaves a passthrough `~/.jedi-lsfg`, so launch options that still name it keep working, and removes the rest. Vela's NPU package stays while Vela's plugin is installed.

## MAKO version and updates

The plugin runs **MAKO Renderer 4.6.0 only, and never downloads MAKO from MAKO's own repository**.

- **Why 4.6.0:** it is the last release before MAKO FG, whose model runs in a closed x86_64-only host. 4.6.0 is fully GPL and runs Lossless Scaling's model.
- **Where it comes from:** it is built from unmodified source by [`tools/mako-arm64/build.sh`](tools/mako-arm64/build.sh), together with [vkd3d-shader](https://gitlab.winehq.org/wine/vkd3d) 1.19. Both libraries are downloaded from this repository's [`mako-render-4.6.0-arm64`](https://github.com/sauliiin/Jedi-ReFrameShade4All-Armada/releases/tag/mako-render-4.6.0-arm64) release and checked against the SHA-256 in `package.json`.
- **New MAKO releases change nothing here.** A different build only arrives with a plugin release. A plugin update that brings one renames it into place, so a game that is running keeps the copy it loaded.
- **Lossless Scaling updates:** if one changes the shaders in a way MAKO 4.6.0 can't read, frame generation stays off and the game still runs.

### Building MAKO for ARM64

`tools/mako-arm64/build.sh [output dir]` runs on an x86_64 Linux host with Docker or Podman. It:

1. Fetches the MAKO `render-v4.6.0` and vkd3d 1.19 sources and checks them against pinned SHA-256s.
2. Cross-compiles in `ubuntu:22.04` with clang for `aarch64`.
3. Writes `libmako-render.so`, `libvkd3d-shader.so.1` and their `SHA256SUMS`.

The published libraries were built this way, and `package.json` pins their SHA-256.

## Project structure

```
main.py                            Decky backend: host detection, games, MAKO's and CuNNy's files, update check and plugin update
defaults/py_modules/mako_layer.py  wrapper, MAKO config and layer manifest, per-game state
defaults/py_modules/cunny.py       the CuNNy layer from Vela's zip, its per-game state and its lines in the wrapper
defaults/py_modules/optiscaler.py  upscaler detection, asset installation and per-game selection
defaults/py_modules/opti_launch.py private overlay and OptiScaler configuration for the game launch
defaults/py_modules/npu_pkg.py     Vela's NPU package: which one is installed, and the password-free install and service
defaults/py_modules/anticheat.py   whether a game has an anti-cheat
defaults/py_modules/releases.py    the newest GitHub release of a repository, from the API or github.com's pages
dist/index.js                      the panel, written by hand (no build step)
package.json                       version and the two ARM64 binaries (remote_binary)
tools/mako-arm64/                  the MAKO and vkd3d-shader ARM64 build, with their licenses
```

## Credits & licenses

- **[MAKO](https://github.com/eugeniosegala/MAKO)** `render-v4.6.0`, by Eugenio Segala and contributors (GPL-3.0-or-later).
- **[vkd3d](https://gitlab.winehq.org/wine/vkd3d)** 1.19, by the vkd3d project authors (LGPL-2.1-or-later).
- Both are built unmodified. Their source archives and licenses are on the `mako-render-4.6.0-arm64` release and in `tools/mako-arm64/licenses/`.
- **[Lossless Scaling](https://store.steampowered.com/app/993090/Lossless_Scaling/)**, by its developers. The frame generation model is read from your own install and isn't redistributed.
- **[Vela](https://github.com/zrprod9-cmyk/vela)** by zrpro (GPL-3.0): the CuNNy layer and the NPU package, downloaded on the device from Vela's releases. The package carries Qualcomm's QNN runtime, under Qualcomm's license. CuNNy's networks come from [funnyplanter's CuNNy](https://github.com/funnyplanter/CuNNy) (LGPL-3.0).
- **[OptiScaler](https://github.com/optiscaler/OptiScaler)** (GPL-3.0), via Vela's fork, and **[Intel XeSS](https://github.com/intel/xess)**, downloaded from their respective releases on the device.
- **[Armada](https://github.com/armada-os/armada)**, whose launch wrapper and Proton ARM64 this plugin works with.
- **[decky-lsfg-vk](https://github.com/xXJSONDeruloXx/decky-lsfg-vk)** by Kurt Himebauch, the start of the launch-wrapper approach, and the [Decky plugin template](https://github.com/SteamDeckHomebrew/decky-plugin-template).

The plugin's own code is BSD-3-Clause (see `LICENSE`).
