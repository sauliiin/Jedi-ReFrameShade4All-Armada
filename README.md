# Jedi ReFrameShade4All — Armada (ARM64)

**A fork of [Jedi ReFrameShade4All](https://github.com/sauliiin/Jedi-ReFrameShade4All) for [Armada](https://github.com/armada-os/armada) handhelds (Snapdragon, Adreno GPU): OptiScaler upscaling (SGSR 2) and Lossless Scaling frame generation from one Decky panel, with the setups Armada's own store plugins use. On x86_64 it is still OptiScaler, MAKO and ReShade on the same game without them fighting over the same DLL.**

It fuses two mature Decky plugins into a single panel:

- **Upscaling** — based on [Decky‑Framegen](https://github.com/xXJSONDeruloXx/Decky-Framegen). On Armada it uses the ARM64EC build of OptiScaler (see below). On a Steam Deck or another x86_64 PC it behaves like the original plugin: the bundled, hash‑verified OptiScaler `0.9.4` base with an OptiScaler 10 injector, FSR 4 and MAKO.
- **ReShade with add‑ons** — based on [LetMeReShade(All)](https://github.com/itsOwen/LetMeReShade) (downloads ReShade from reshade.me, shader packs, AutoHDR).

## On Armada (ARM64)

Armada runs Windows games with Proton ARM64 (Wine ARM64EC + FEX) on the Turnip driver. The plugin detects Armada (`/usr/lib/armada/version`, `/usr/libexec/armada/device-env`) or any `aarch64` system (Decky itself runs under FEX there and reports x86_64, so the host's init binary is checked too) and switches to what works there:

| | On Armada |
|---|---|
| **OptiScaler** | OptiScaler 10.0.0.1 built for ARM64EC with SGSR 2 ([justradical/Sloptiscaler](https://github.com/justradical/Sloptiscaler), release `finally`, `f80e4da3`), pinned by SHA‑256: the build Armada's own OptiScaler plugin ([decky-optiscaler-arm64ec](https://github.com/justradical/decky-optiscaler-arm64ec)) installs, run on an Adreno 740 in Hi‑Fi Rush, Pacific Drive and Baldur's Gate 3. Patch puts it in as `dxgi.dll` next to the game's executable with `WINEDLLOVERRIDES="dxgi=n,b"`, Armada's recipe. **Upscaler: SGSR 2**, for DX12 and DX11 games. **Turn on DLSS, FSR or XeSS in the game's graphics settings**: OptiScaler takes that input and runs SGSR 2 instead. FSR 3/4, XeSS and DLSS themselves have no ARM64EC runtime. GPU spoofing and ASI plugins are off. OptiScaler writes `OptiScaler.log` next to the game's executable. |
| **Proton** | The ARM64EC build only loads with an **ARM64 Proton**: Armada's defaults (Proton Experimental ARM64, Proton 11 ARM64, Proton‑CachyOS ARM64), or any Proton with `files/bin-arm64`. On an x86_64 Proton (Wine run through FEX) it would stop the game from starting, so **Patch** refuses a game set to one, after taking out what older releases put there, and says how to switch it in **Properties → Compatibility**. |
| **FSR 4.1.2** | **Not on ARM64 for now.** 2.1.x added HLX FSR 4 (HelixSR's FSR 4.1.2), but it needs the x64 FidelityFX runtimes, which the working ARM64EC build can't load, and the Adreno 830 (Odin 3, Thor) has had Turnip compute crashes and GPU hangs ([armada#748](https://github.com/armada-os/armada/issues/748), [armada#863](https://github.com/armada-os/armada/issues/863)). 2.2.0 removes it and its files. |
| **Frame generation** | **Lossless Scaling FG** toggle under the game picker, with an **FG engine** picker above it. Both engines run Lossless Scaling's frame generation model, read from the DLL of **[Lossless Scaling](https://store.steampowered.com/app/993090/Lossless_Scaling/) bought and installed from Steam**. A **Multiplier** slider (2×, 3×, 4×) sets the frames generated per real frame, and a change reaches a running game. On: `~/.jedi-lsfg` goes **in front of** Armada's `armada-game-launch` (the order that worked in [armada#509](https://github.com/armada-os/armada/issues/509)) and turns the engine's layer on for that game only, with gamescope's WSI layer off (in Game Mode it otherwise takes the frames past the frame generation layer: [lsfg-vk's troubleshooting](https://github.com/PancakeTAS/lsfg-vk), MAKO's launcher and the [Odin 3 build](https://github.com/razoomnik/lsfg-vk2-arm64-odin3) do the same) and every other lsfg-vk layer off, so frames aren't generated twice. Steam's performance overlay doesn't count generated frames. |
| **· MAKO 4.6.0** (default) | [MAKO Renderer](https://github.com/eugeniosegala/MAKO) `render-v4.6.0`, the last release before MAKO FG, **built for ARM64 from its unmodified source** by [`tools/mako-arm64/build.sh`](tools/mako-arm64/build.sh), with [vkd3d-shader](https://gitlab.winehq.org/wine/vkd3d) 1.19. **Works with Lossless Scaling's default branch**: when `Lossless.dll` carries no Vulkan shaders, MAKO translates its DirectX ones with vkd3d-shader (FP32). If frame generation can't start, MAKO turns it off and **the game still opens**. Profile in `~/.config/jedi-lsfg-vk/mako-arm64.toml`; files in `~/.local/lib/jedi-mako`. Experimental: built here, not by MAKO, which doesn't support Armada yet. |
| **· lsfg-vk** | [lsfg-vk](https://github.com/FrankBarretta/lsfg-vk-android)'s layer built for ARM64 ([Janleyx's build](https://github.com/Janleyx/decky-lsfg-vk-for-Ayn-Odin-2/releases/tag/arm64-layer-3e89e54), the same file Armada's Decky LSFG‑VK ships), pinned by SHA‑256. **It needs Lossless Scaling's `lsfg-vk` beta branch** (Properties → Game Versions & Betas → `lsfg-vk`): the layer reads its 96 shaders out of the DLL (`Lossless.dll`, or `lsfg-vk.dll` on that branch) when the game starts, and when one is missing it **exits the game before it opens**. So the plugin checks the DLL first: it won't turn lsfg-vk on, and keeps it off at load, until a DLL with all of them is there. Profile in `~/.config/jedi-lsfg-vk/lsfg-vk.toml`, presenting with FIFO (VSync). |
| **Hotkeys** | **Insert** opens OptiScaler's menu (pinned in every game's `OptiScaler.ini`). On a handheld without a keyboard, map it to a button in Steam Input. |
| **ReShade** | Not part of **Patch** on ARM64: an x64 ReShade DLL in an ARM64EC game isn't known to start, and on an Odin 3 games patched by 2.1.x with ReShade didn't open. It is still in **Advanced controls → ReShade Management**, as an experiment, with **Remove only ReShade** if the game stops starting. Armada has no 7‑Zip, so the installer is unpacked with `unzip` or `python3`. |
| **Launch options** | Patch sets `WINEDLLOVERRIDES="dxgi=n,b" SteamDeck=0 %command%` and keeps Armada's `/usr/libexec/armada/armada-game-launch` wrapper right before `%command%`. Armada Control puts it there; it applies the game's FEX, Turnip and performance settings. |
| **Hidden** | MAKO FG and its Renderer updates (MAKO FG runs in MAKO's closed x86_64 host), AMD's FSR 4 and FSR 4.1.2 Lite DLLs, the HelixSR panel, and the Proton‑CachyOS FSR4 toggles. Proton's FSR 4 upgrade can't work on Adreno even with Armada's Proton‑CachyOS ARM64: vkd3d‑proton runs FSR 4 on `VK_KHR_cooperative_matrix`, which Turnip doesn't have. |

The first OptiScaler patch downloads the ARM64EC build (6 MB) from GitHub. Each patched game gets its own copy, about 20 MB.

**On ARM64, Patch first cleans the game**: whatever 2.0–2.1.x put there (the older ARM64EC build on `winmm.dll` and its `OptiScaler/` runtimes, HLX FSR 4, ReShade) comes out before OptiScaler goes in as `dxgi.dll`. Games patched by 2.1.x need **Patch** pressed once more.

> ⚠️ **Odin 3 / Thor (Snapdragon 8 Elite, Adreno 830) are experimental on Armada's Turnip** ([supported devices](https://armadaos.dev/)). Test each game, and use **Remove All** if one doesn't start. If it still fails, `OptiScaler.log` next to the game's executable says why. OptiScaler's own frame generation (FSR 3 FG, XeFG) doesn't run on Adreno: use **Lossless Scaling FG**. If frame generation doesn't show up, set the game to VSync or a capped frame rate. With MAKO, keep Lossless Scaling on its default branch.

> ⚠️ **Community fan‑merge.** This is an unofficial combination of two separate projects. It builds cleanly and the UI/back‑end are wired together, but the two injectors were never designed to coexist — **test it per game** and read the *Coexistence* and *Safety* sections below.

---

## How it works — and why the two mods don't conflict

### Proxy‑DLL injection (the "door")

Both OptiScaler and ReShade get into a game the same way: **proxy‑DLL injection**. They drop a file named after a Windows system DLL that the game already loads (e.g. `dxgi.dll`) right next to the game's `.exe`. When the game starts, it loads that file thinking it's the real system DLL — and the mod rides in with it. Think of the proxy DLL as a **door**: it's only how the mod *gets into* the process; it is not where the mod does its work.

### The conflict

A folder can only contain **one** `dxgi.dll`. Out of the box **both mods default to `dxgi.dll`**, so installing both means one overwrites the other and only one ever loads.

### The fix: put each mod on a different slot

A game loads many system DLLs, not just `dxgi`. So this plugin puts each mod on a **different door**:

| Mod | Proxy slot used | Why |
|-----|-----------------|-----|
| **ReShade** | `dxgi.dll` (auto‑detects the graphics API) | it owns the graphics DLL + ships its own `d3dcompiler_47.dll` |
| **Frame Generation (OptiScaler)** | `winmm.dll` | a non‑graphics slot ReShade never touches → no collision |

Why `winmm` is safe: ReShade only ever uses the graphics‑family slots `d3d8 d3d9 d3d11 ddraw dinput8 dxgi opengl32`. `winmm` is **not** in that list, and OptiScaler officially supports it — so the two never fight over the same file.

### Is `winmm.dll` real? Won't using it instead of `dxgi.dll` cost performance?

**It's a real, standard Windows DLL — not invented here.** `winmm.dll` is the **Windows Multimedia API** (multimedia timers like `timeGetTime`/`timeBeginPeriod`, `PlaySound`/`waveOut` audio, MIDI, joystick). Practically every game loads it, and it exists in Proton/Wine. It is also one of OptiScaler's **officially supported** proxy slots (`dxgi, winmm, dbghelp, version, wininet, winhttp, OptiScaler.asi`) — we just pick `winmm` to leave `dxgi` free for ReShade. OptiScaler‑on‑`winmm` + ReShade‑on‑`dxgi` is the well‑known community combo for running both together.

**There is no FPS penalty.** The proxy DLL is only the *loader*. Once OptiScaler is inside the process — via **any** slot — it installs its real hooks at runtime on the APIs that matter: `nvngx` (DLSS) and the **DXGI swap‑chain** (present / frame generation). Those hooks are identical whether OptiScaler was loaded through `dxgi.dll` or `winmm.dll`. The proxy itself just thin‑forwards calls to the real system DLL; `winmm`'s functions (timers/audio) are rare and trivial, so the overhead is microseconds — it does not affect frame rate.

The only thing the slot choice affects is **whether the game loads that DLL at all** (i.e. whether injection happens), not speed. `winmm` is loaded by the vast majority of games; for the rare title that doesn't, switch the slot (`version`, `dbghelp`, …) in the **Coexistence / DLL slots** section.

### Merged launch options

Each proxy only activates if Proton/Wine is told to load the local DLL instead of the system one. With two mods, the launch options must enable **both** — the plugin builds and sets this for you automatically:

```
WINEDLLOVERRIDES="d3dcompiler_47=n;dxgi=n,b;winmm=n,b" SteamDeck=0 %command%
```

(`dxgi` → ReShade, `winmm` → OptiScaler, `d3dcompiler_47` → ReShade's shader compiler.)

### Install order matters

ReShade installs its `dxgi.dll` as a **symlink**. OptiScaler's patch routine **backs up any pre‑existing proxy DLL** (including `dxgi`) by moving it to `*.b`. So if OptiScaler ran *after* ReShade, it would move ReShade's `dxgi.dll` → `dxgi.dll.b` and ReShade would silently stop loading (the "HOME does nothing" symptom). **Patch All** therefore applies **Frame Generation (`winmm`) first, then ReShade (`dxgi`)** — ReShade never touches `winmm`, so neither one displaces the other.

### Same folder

Both mods must land in the **same folder** (the one the game loads DLLs from). The plugin resolves the target executable **once** and passes that exact path to both installers, so they always land together.

### Runtime note (not a file conflict)

At runtime both mods hook the DXGI swap‑chain — ReShade for post‑processing, OptiScaler for frame generation. They generally coexist, but **load order can be game‑specific**; if a particular title misbehaves, the manual slot picker in **Coexistence / DLL slots** is the escape hatch.

---

## Features

**One‑button flow**
- **Patch All**: pick a Steam game **or a non‑Steam shortcut** → installs OptiScaler + ReShade if missing, patches both into the game, and sets the merged launch options automatically. **Remove All** reverts everything: it looks through every folder of the game, so nothing either mod put there is left behind, and gives back your own launch options. Detailed per‑engine controls live under an **Advanced controls** toggle.
- **Non‑Steam shortcuts** are read from `userdata/<id>/config/shortcuts.vdf` and listed next to Steam games when they point straight at a Windows `.exe`; they get the full one‑button flow, including launch options set on the shortcut automatically. Shortcuts that start a launcher (Heroic, Lutris, Bottles, …) aren't listed: the game folder can't be known from the shortcut.
- **Plugin Update**: the panel checks this plugin's newest GitHub release, lists its changes above the update button and installs it itself (zip checked against GitHub's SHA256, missing binaries fetched), then Decky reloads the plugin.

**MAKO** (merged from [Jedi LSFG-VK](https://github.com/sauliiin/Jedi-LSFG-VK))
- **MAKO** toggle, right below the game picker: frame generation through [MAKO Renderer](https://github.com/eugeniosegala/MAKO) with its own **MAKO FG** model (`frame_generation_model = "mako-fg"`), bundled with the Renderer since 5.0.0. Lossless Scaling isn't needed. Turning it on with a Renderer older than 5.0.0 installed updates it first.
- **MAKO Renderer updates are offered, not forced**: the first game turned on installs the newest `render-v*` release on GitHub (`MAKO-Renderer-v<version>-linux.tar.xz`, checked against GitHub's SHA-256, its installer run into `~/.local`). After that, picking a game compares the installed renderer (`~/.local/share/mako-render/active-renderer.json`) with GitHub (at most every 10 minutes) and shows **Update MAKO Renderer to v…** under the toggle whenever a newer `render-v*` release is out. Offline, the installed renderer keeps working.
- On: adds `~/.jedi-lsfg` right before `%command%` in the game's launch options and saves a MAKO profile for the game in `~/.config/jedi-lsfg-vk/conf.toml`. Off: removes both. A `~/.lsfg` or `mako-run` wrapper already in the launch options is replaced, since two frame generation layers don't work together.
- **Target FPS** slider (60–120), shown while the toggle is on, saved as soon as the slider stops. The target is a floor, not a cap: a game that runs above it keeps its real FPS, and generation only fills the gap below it, in fractional steps up to 4x. Every 3 seconds MAKO checks whether the game can run faster on its own. Use a target no higher than the display's refresh rate.
- Patch All, Remove All and the per-engine apply/remove buttons keep `~/.jedi-lsfg` in the launch options.
- Same files as the standalone Jedi LSFG-VK plugin, so games turned on there show as on here. Uninstalling the standalone plugin from Decky removes those profiles: turn the toggle on again afterwards. Flatpak apps aren't supported here.

**Frame Generation / OptiScaler** (FRAMEGEN MANAGEMENT)
- Bundled with the plugin, so there's nothing to install or uninstall: a patch unpacks it to `~/fgmod` when it's missing, incomplete or changed by a plugin update, and uninstalling the plugin removes that folder. Patched games keep their own copies.
- **One upscaler setup for every game**, picked in OptiScaler's menu (Insert): Patch All gives the game an OptiScaler 10 injector built from master `ccf3b8c` (nightly 2026-11-15) plus [a small patch](https://github.com/sauliiin/Jedi-ReFrameShade4All/releases/tag/optiscaler-10-ccf3b8c-jedi1) that also takes AMD driver DLLs, which loads custom upscalers from `custom/<name>/ffx` and `custom/<name>/dlss` next to `OptiScaler.ini`. The menu then lists:
  - **FSR 4** — FSR 4.1.2 from AMD's unmodified, signed `amdxcffx64.dll` / `amdvkffx64.dll` 2.4.0.4370 (Adrenalin 26.10.1) with the 4.1.1 SDK upscaler. It starts on the INT8 Lite model made for APUs (`FSR.Fsr4GpuSupport=4`, `FSR.Fsr4Model=3`); that DLL also has the full INT8 and the RDNA2 INT8 models, which OptiScaler's **FSR4 Model** combo switches to in the game. It is the selected upscaler after patching (`Upscalers.Dx12Upscaler=ffx`, `FSR.UpscalerIndex=0`).
  - **FSR 4.1.2 Lite Lossy** (single-player games only) — [Cyboman's](https://github.com/zgauthier2000/fsr4-shader-performance-overrides) faster shaders for AMD's FSR 4.1.2 Lite (GPL-2.0), in `custom/FSR 4.1.2 Lite Lossy/ffx/`. It runs the network every other frame with retrained weights: about 18% faster, with a picture close to Lite's but not the same. (Cyboman's Lite Exact isn't offered: on the Steam Deck it matches AMD's Lite and is only a few percent faster.) It isn't bundled: Patch All downloads the newest `dll-*` release's archive for the GPU (`igpu-rdna2` on a Steam Deck; none on RX 5000 or RX 9000), checks GitHub's SHA-256 and keeps it in `~/fgmod-cyboman`. It looks for a newer release at most every 15 minutes; offline, the copy already there is used. Anti-cheat can take a changed DLL as tampering.
  - **FSR 4.1.1** (experimental) — Valve's `amdxcffx64.dll` 2.3.0.2913 (the old **4.1.1 Valve RDNA2 Compatibility** runtime), in `custom/FSR 4.1.1/ffx/`. It runs its INT8 model even with INT8 Lite selected, as it has no Lite model. Valve's `amdxc64.dll` isn't installed with it.
  - **FSR 4.0.2c** — the bundled INT8 4.0.2c upscaler, in `custom/FSR 4.0.2c/ffx/`.
  - **HLX FSR 4** (experimental, when HelixSR 3.2+ is installed) — HelixSR's own pipeline for AMD's FSR 4.1.2 Lite network, built in HelixSR's zip, in `custom/HLX FSR 4/ffx/` (DX12) and `ffx_vk/` (Vulkan), with AMD's FSR SDK 2.4.0 upscaler next to it as its fallback. A HelixSR release installed before 1.1.36 has only the DX12 DLL: update HelixSR to get the fallback and the Vulkan DLL.
  - **HLX DLSS** (experimental, when HelixSR 3.x is installed) — [HelixSR](https://github.com/lonewolf0622/HelixSR) runs NVIDIA's DLSS Model E network as D3D12 compute shaders (DX12 games only), in `custom/HLX DLSS/dlss/`. Releases ship no NVIDIA files, so the panel only checks whether the **newest** HelixSR release (pre-releases included) is installed, showing releases by their full name (e.g. *HelixSR 3.2.0 (pre-release)*; a zip uploaded again under the same tag shows as *re-uploaded <date>*) and, if not, downloads it (verified against GitHub's SHA256) and runs HelixSR's own setup, which builds the network on the device (about 7–10 minutes on a Steam Deck; downloads NVIDIA's DLSS DLL after you confirm). The build lives in `~/fgmod-helixsr/current` and replaces the older one only once it succeeds. After installing or updating HelixSR, press **Patch All** again.
  - **Show upscaler in game** (shown once a game is patched) turns on OptiScaler's FPS overlay in that game's `OptiScaler.ini` (`[Menu] ShowFps=true`, `FpsOverlayType=1`): its line ends with the input and the upscaler that runs, e.g. `DLSS -> FSR 4.1.2`. Off sets `ShowFps=false` and the overlay type back to auto.
  - Frame generation is Nukems FG (`FGInput=NvngxFG` + `FGNvngxReplacement=Nukems`). Unpatching removes the `custom/` folders and puts back the previous values. Games patched with an older runtime keep it until they are patched again.
  - FSR 4 can silently fall back to FSR3 on unsupported hardware; set `FSR_Fsr4EnableWatermark=true` to confirm the active path (`FSR4`, `FSR4-i8`, `FSR4L-i8` or `FSR3`).
- **Proton-CachyOS FSR4** toggle (under **Advanced controls**, in the **Proton-CachyOS** section, for the game picked above): downloads the latest Proton-CachyOS and enables its built-in FSR4. It sets **Proton-CachyOS Latest** for the game and adds `FSR4_UPGRADE=1` to the launch options (`FSR4_UPGRADE=1 %command%`). Proton-CachyOS Latest is the newest Proton-CachyOS release (x86_64, SHA-512 checked) as it comes, installed into `compatibilitytools.d/proton-cachyos-jedi-latest`. Each time the toggle is turned on it checks the newest release first: if the copy is already that release it is only set for the game; if a newer one is out it replaces the copy in place (skipped while a game runs on it; offline, the copy stays). Steam lists a new Proton only after a restart, so the first time a dialog offers **Restart Steam** and the plugin sets the Proton by itself after it. With the Lite toggle on, the game stays on the Lite Proton (the same release, patched). Turning it off removes `FSR4_UPGRADE=1` and puts back the game's previous Proton.
- **Show FSR watermark** toggle (below it, also under **Advanced controls**): adds `PROTON_FSR4_INDICATOR=1`, so AMD's FSR watermark shows top left which FSR runs. It shows for games Steam runs with Proton-CachyOS or with one of the toggles above on. With OptiScaler, its own watermark is `FSR_Fsr4EnableWatermark=true`.
- **Proton FSR4 → 4.1.2 Lite** toggle (experimental, any Proton, no need to have Proton-CachyOS installed): runs the game with FSR 4.1.2 Lite (`FSR4L-i8`) without OptiScaler. Released Proton-CachyOS ignores a DLL path in `PROTON_FSR4_UPGRADE`, so the toggle installs the newest Proton-CachyOS release (x86_64, about 330 MB, SHA-512 checked) into `compatibilitytools.d` as **Proton-CachyOS … (FSR4 Lite)**, with `protonfixes/upscalers.py` patched to copy that DLL into the prefix. Each time the toggle is turned on it checks Proton-CachyOS's newest release: when it's newer than the copy, it downloads it, patches it the same way and replaces the copy (skipped while a game runs on it; offline, or if the new release can't be patched, the working copy stays). The copy's internal name is always `proton-cachyos-jedi-fsr4lite`, so Steam lists one **Proton-CachyOS … (FSR4 Lite)** and games set to it keep it after an update; its label shows the new release after a Steam restart. The toggle then sets that Proton for the game and adds `PROTON_FSR4_UPGRADE=<Lite DLL>` to the launch options (that Proton turns `FSR4_UPGRADE` on by itself, so **Proton-CachyOS FSR4** and the watermark stay their own toggles). A dialog asks you to check the game's Proton in **Properties → Compatibility**. Steam lists a new Proton only after a restart, so the first time the dialog offers **Restart Steam**, and the plugin sets the Proton by itself when it loads after that restart. Turning it off removes the variable and puts back the game's previous Proton (or Proton-CachyOS Latest, while **Proton-CachyOS FSR4** is on); the copy stays in `compatibilitytools.d/proton-cachyos-jedi-fsr4lite`. Games with native FSR 3.1, DX12 only. While it runs, a small box below the toggle shows each step and the download's progress.
- Per‑game patch/unpatch.
- Installs always unpack the complete bundled `0.9.4` into `~/fgmod`. **Framegen Management** shows the injector patched games run, `10.0.0-ccf3b8c-jedi1`, which OptiScaler's own menu calls `v10.0.0-dev (ccf3b8c)`.

**ReShade**
- ReShade **with add‑on support** (toggle) and optional **AutoHDR** (OLED‑oriented).
- Downloads ReShade from reshade.me with an **installed vs. latest** version widget. Patched games link to it, so `~/.local/share/reshade` stays when the plugin is uninstalled: delete it by hand if you no longer want it.
- Shader pack selection (AstrayFX, MartyMcFly, prod80, SweetFX, RetroArch…).
- Per‑game patch/unpatch, with the API auto‑detected.

**Coexistence**
- Automatic, conflict‑free default slots (ReShade `dxgi`, Frame Gen `winmm`) + a **manual slot override** per game.

---

## Installation

### Option A — sideload the release zip (easiest)
1. Download `Jedi-ReFrameShade4All-<version>.zip` from the project's [Releases](https://github.com/sauliiin/Jedi-ReFrameShade4All-Armada/releases).
2. In Decky: ⚙ → **Developer Mode** → **Install Plugin from ZIP**, and pick the zip. The zip has one top folder and a plain version number, the layout the Armada Store expects for Decky plugins.
3. Open the plugin, pick a Steam game and press **Patch** (**Patch All** on x86_64).

The plugin updates itself from this repository's releases (**Plugin Update** at the bottom of the panel).

### Option B — build from source
See [Building](#building) below, then zip the folder (with `bin/` + `dist/`) and sideload as in Option A.

---

## Usage

**The simple path — one button:**

1. **Steam Game — Patch All**: pick a game, then press **Patch All**. It installs OptiScaler and ReShade if they aren't yet, applies both to the game, and sets the launch options automatically. **Remove All** reverts it.
2. In‑game: press **HOME** for the ReShade overlay, **INSERT** for OptiScaler's menu.

**On Armada:** the button is **Patch (OptiScaler)**. Close the game, press it, start the game, turn on DLSS, FSR or XeSS in its graphics settings and press **INSERT** to see OptiScaler running SGSR 2. For frame generation, leave **FG engine** on MAKO 4.6.0 (or pick lsfg-vk with Lossless Scaling's `lsfg-vk` branch), turn on **Lossless Scaling FG**, pick a multiplier and play with VSync on.

**Advanced controls** (toggle near the top) expose the original per‑engine UIs when you need them:
- OptiScaler: proxy DLL, **Apply only OptiScaler** / **Remove only OptiScaler**.
- ReShade: add‑ons (on by default) and AutoHDR toggles, shader pack selection, **Apply only ReShade** / **Remove only ReShade**.
- Coexistence / DLL slots: inspect what's active and override the Frame Generation slot per game.

> **Removing one mod keeps the other one working.** OptiScaler's cleanup puts back the game DLLs it had set aside, so **Remove only OptiScaler** re‑links ReShade afterwards; both partial removals then rewrite the launch options for whatever stays behind (and give back your own when nothing does). Removing ReShade also deletes `ReShadePreset.ini`.

> **Patch All puts ReShade on `dxgi`**, which covers DX11/DX12 (most games). For DX9/Vulkan/OpenGL titles, use **Advanced → ReShade**, which auto‑detects the API.

> OptiScaler is never updated from GitHub: new builds arrive with plugin releases.

---

## Building

Requirements: **Node.js ≥ 18** and **pnpm**.

```bash
pnpm install
pnpm build      # outputs dist/index.js
```

The OptiScaler binaries (`bin/`) and ReShade assets are **not committed** — they are listed under `remote_binary` in `package.json` and fetched by Decky's build tooling, or you can drop the OptiScaler runtime files into `bin/` manually for a self‑contained sideload zip.

> **Filesystem note:** pnpm uses symlinks. If your working copy lives on NTFS/exFAT (no symlink support), build in an ext4/`/tmp` location and copy `dist/` back.

---

## Project structure

```
Jedi-ReFrameShade4All-Armada/
├─ main.py                  # merged back-end: _OptiScalerMixin + _ReShadeMixin + _HelixSRMixin + _LsfgMixin → Plugin
├─ defaults/py_modules/lsfg_vk/  # MAKO services from Jedi LSFG-VK (MAKO install, profiles, ~/.jedi-lsfg wrapper); arm_layer.py: MAKO 4.6.0 or lsfg-vk on ARM64
├─ plugin.json              # Decky manifest (name/id: Jedi-ReFrameShade4All-Armada)
├─ package.json             # version and remote_binary list
├─ defaults/assets/         # fgmod*.sh + reshade-*.sh install/patch scripts
├─ bin/                     # OptiScaler binaries (gitignored; via remote_binary)
└─ dist/index.js            # the frontend, edited directly (no build step)
```

The panel is two parallel sections under an **Advanced controls** toggle — **FRAMEGEN MANAGEMENT**, showing the bundled OptiScaler's version, and **RESHADE MANAGEMENT**, showing install state, version, and *up to date / update available* with an Install/Update button.

**Back‑end architecture:** the two original `main.py` files are combined into one Decky‑safe `Plugin` class using mixins (`_OptiScalerMixin`, `_ReShadeMixin`). Method‑name collisions (`_main`, `_unload`, `list_installed_games`, `log_error`) are resolved in the final `Plugin`, which also adds the one‑button flow (`patch_all_game` / `unpatch_all_game`) and the coexistence layer (`patch_game` slot override, `get_combined_game_status`). `patch_all_game` applies Frame Generation (winmm) **before** ReShade (dxgi) so OptiScaler's proxy cleanup can't displace ReShade's DLL.

**OptiScaler updates** arrive with plugin releases: install and reinstall use the hash-pinned bundled build, and the plugin makes no OptiScaler update requests.

---

## Safety & disclaimers

- **Anti‑cheat:** ReShade **with add‑ons** can trip anti‑cheat in online games. Use add‑ons only where it's allowed; the toggle ships **off** with a warning.
- **Runtime conflicts:** both mods hook the DXGI swap‑chain (Frame Gen for generation, ReShade for post‑processing). It usually works, but load order can be game‑specific — the manual slot picker is the escape hatch.
- This project ships/manages third‑party binaries (OptiScaler, ReShade, FSR/XeSS/DLSS‑to‑FSR components). Their licenses live in `defaults/assets/licenses/`.

---

## Credits & licenses

- **OptiScaler Frame Generation** — [Decky‑Framegen](https://github.com/xXJSONDeruloXx/Decky-Framegen) by xXJSONDeruloXx, and the [OptiScaler](https://github.com/optiscaler/OptiScaler) project.
- **OptiScaler for ARM64EC** — [Sloptiscaler](https://github.com/justradical/Sloptiscaler) by justradical (OptiScaler, GPL‑3.0; downloaded unmodified, never bundled), with Qualcomm's SGSR 2 (BSD‑3‑Clause) and AMD's FSR 2 (MIT). Its licenses come in its zip and land in `~/fgmod/licenses/`. The ARM64 install recipe (`dxgi.dll`, `dxgi=n,b`, no spoofing) follows justradical's [decky-optiscaler-arm64ec](https://github.com/justradical/decky-optiscaler-arm64ec). 2.0–2.1.x used [leeford/optiscaler-arm64ec](https://github.com/leeford/optiscaler-arm64ec).
- **Armada** — [armada-os/armada](https://github.com/armada-os/armada), whose launch wrapper and Proton ARM64 this fork works with.
- **Frame generation on ARM64** — [lsfg-vk](https://github.com/FrankBarretta/lsfg-vk-android) (MIT; lsfg-vk by PancakeTAS, Android/ARM64 work by FrankBarretta), the ARM64 build and its Armada integration from [decky-lsfg-vk-for-Ayn-Odin-2](https://github.com/Janleyx/decky-lsfg-vk-for-Ayn-Odin-2) by Janleyx (downloaded unmodified, never bundled); [MAKO](https://github.com/eugeniosegala/MAKO) `render-v4.6.0` by Eugenio Segala and contributors (GPL-3.0-or-later) and [vkd3d](https://gitlab.winehq.org/wine/vkd3d) 1.19 by the vkd3d project authors (LGPL-2.1-or-later), built for ARM64 from unmodified source by `tools/mako-arm64/build.sh` and published with their source archives on this repo's [`mako-render-4.6.0-arm64`](https://github.com/sauliiin/Jedi-ReFrameShade4All-Armada/releases/tag/mako-render-4.6.0-arm64) release (licenses in `tools/mako-arm64/licenses/`); and the [Lossless Scaling](https://store.steampowered.com/app/993090/Lossless_Scaling/) developers.
- **HelixSR runtime** — [HelixSR](https://github.com/lonewolf0622/HelixSR) by lonewolf0622 (HelixSR Freeware License; downloaded unmodified, never bundled). Release check, download, setup and OptiScaler integration ported from [DeckyHelixSRManager](https://github.com/PeroTuncay/DeckyHelixSRManager) by PeroTuncay (The Unlicense).
- **ReShade integration** — [LetMeReShade](https://github.com/itsOwen/LetMeReShade) by itsOwen, and [ReShade](https://reshade.me) by crosire.
- **MAKO** — [Jedi LSFG-VK](https://github.com/sauliiin/Jedi-LSFG-VK), based on [decky-lsfg-vk](https://github.com/xXJSONDeruloXx/decky-lsfg-vk) by Kurt Himebauch (BSD-3-Clause, `defaults/py_modules/lsfg_vk/LICENSE`); [MAKO](https://github.com/eugeniosegala/MAKO) by Eugenio Segala and contributors (GPL-3.0-or-later; MAKO Renderer is downloaded unmodified from its newest release, never bundled); [lsfg-vk](https://lsfg-vk.dev/) by PancakeTAS; and the [Lossless Scaling](https://store.steampowered.com/app/993090/Lossless_Scaling/) developers.
- Built on the Decky plugin template.

Both upstream plugins are **BSD‑3‑Clause**; this merge is distributed under the same terms (see `LICENSE`). All trademarks and bundled components belong to their respective owners.
