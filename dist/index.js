// Mako-Armada's panel. Hand-written (this file is the frontend's source); React and Decky's UI come from the loader.
// @ts-ignore

const PLUGIN_TITLE = "Mako-Armada";
// Decky imports this file from /plugins/<plugin.json's name>/dist/index.js, and calls go to the plugin by that name.
// Read from there, so the panel works whatever name the installed plugin.json has: Plugin Update can't replace it.
const PLUGIN_NAME = (() => {
    try {
        const match = /\/plugins\/([^/]+)\/dist\//.exec(new URL(import.meta.url).pathname);
        if (match)
            return decodeURIComponent(match[1]);
    }
    catch (e) { }
    return PLUGIN_TITLE;
})();
const API_VERSION = 2;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as as the loader API was not initialized. This is likely a bug in Decky Loader.');
}
// Version 1 throws on a version mismatch.
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, PLUGIN_NAME);
}
catch {
    api = internalAPIConnection.connect(1, PLUGIN_NAME);
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version 1. Some features may not work.`);
}
const callable = api.callable;
const toaster = api.toaster;
const definePlugin = (fn) => (...args) => fn(...args);
const h = SP_REACT.createElement;

const logError = callable("log_error");
const getHostInfo = callable("get_host_info");
const listInstalledGames = callable("list_installed_games");
const getFgStatus = callable("get_fg_status");
const enableFg = callable("enable_fg");
const disableFg = callable("disable_fg");
const setFgTargetFps = callable("set_fg_target_fps");
const getPluginUpdateStatus = callable("get_plugin_update_status");
const installPluginUpdate = callable("install_plugin_update");
const getComponentUpdates = callable("get_component_updates");
const setGameUpscaler = callable("set_upscaler");
const updateUpscalers = callable("update_upscalers");

// The backend answers an update check within 40 s and the host question at once: a call that takes longer than this
// means the backend isn't running, and the panel says so instead of waiting for good.
const HOST_WAIT_MS = 30000;
const CHECK_WAIT_MS = 60000;
const NO_BACKEND = "Mako-Armada's backend isn't answering. Restart Decky; if that doesn't help, reinstall the plugin from Decky's settings.";

// The call's answer, or {status: "error", message} when it fails or doesn't answer within `ms`. Never rejects.
function answerWithin(promise, ms, where) {
    let timer;
    const late = new Promise((resolve) => {
        timer = setTimeout(() => resolve({ status: "error", message: NO_BACKEND }), ms);
    });
    const answer = promise.catch((e) => {
        void logError(`${where}: ${String(e)}`);
        return { status: "error", message: String(e) };
    });
    return Promise.race([answer, late]).finally(() => clearTimeout(timer));
}

// MAKO's target FPS. The slider only saves the value it settles on (each save rewrites MAKO's config).
const FPS_MIN = 60;
const FPS_MAX = 120;
const FPS_NOTCHES = [60, 90, 120].map((value, notchIndex) => ({ notchIndex, label: String(value), value }));
const SAVE_DEBOUNCE_MS = 300;

// Material Design's "auto awesome motion" icon (Apache-2.0).
function FgIcon() {
    return h("svg", { viewBox: "0 0 24 24", width: "1em", height: "1em", fill: "currentColor", stroke: "currentColor", strokeWidth: 0 },
        h("path", { d: "M14 2H4c-1.1 0-2 .9-2 2v10h2V4h10V2zm4 4H8c-1.1 0-2 .9-2 2v10h2V8h10V6zm2 4h-8c-1.1 0-2 .9-2 2v8c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2v-8c0-1.1-.9-2-2-2zm0 10h-8v-8h8v8z" }));
}

// ----- Steam launch options -----

// Steam's cached details for an app, which can lag behind; null when it has none.
function cachedAppDetails(appId) {
    try {
        return window.appDetailsStore?.GetAppDetails?.(appId) || null;
    }
    catch (e) {
        return null;
    }
}
/** The launch options of an app. Rejects when Steam doesn't say: "" would wipe them on the next write. */
function getLaunchOptions(appId) {
    return new Promise((resolve, reject) => {
        let done = false;
        let reg = null;
        let timer = null;
        const finish = (details) => {
            if (done)
                return;
            done = true;
            clearTimeout(timer);
            try {
                reg?.unregister();
            }
            catch (e) { }
            if (details)
                resolve(details.strLaunchOptions || "");
            else
                reject(new Error("Steam didn't return the launch options. Try again."));
        };
        timer = setTimeout(() => finish(cachedAppDetails(appId)), 1500);
        try {
            reg = SteamClient.Apps.RegisterForAppDetails(appId, finish);
            if (done)
                reg?.unregister();
        }
        catch (e) {
            finish(cachedAppDetails(appId));
        }
    });
}
// The launch wrapper the backend writes; Steam runs it in front of the game.
const WRAPPER = "~/.jedi-lsfg";
// Wrappers from decky-lsfg-vk and MAKO Decky: two frame generation layers on one game don't work together.
const OTHER_FG_WRAPPER = /^(?:~\/\.?lsfg|~\/\.local\/bin\/(?:lsfg|lsfg-vk-experimental|mako-run|mako-launch)|mako-run|mako-launch|\/home\/[^/]+\/(?:\.?lsfg|\.local\/bin\/(?:lsfg|lsfg-vk-experimental|mako-run|mako-launch)))$/;
// Armada's launch wrapper applies the game's FEX, Turnip and performance settings from Armada Control, right before
// %command%. ~/.jedi-lsfg goes in front of it: frame generation on Armada came up only in that order (armada#509).
const ARMADA_WRAPPER = "/usr/libexec/armada/armada-game-launch";
function wrapperSlot(tokens) {
    const command = tokens.indexOf("%command%");
    if (command > 0 && tokens[command - 1] === ARMADA_WRAPPER)
        return command - 1;
    return command;
}
function hasWrapper(opts) {
    const tokens = (opts || "").trim().split(/\s+/);
    const slot = wrapperSlot(tokens);
    return slot > 0 && tokens[slot - 1] === WRAPPER;
}
// Puts ~/.jedi-lsfg in its slot (on) or takes it out (off), keeping the rest of the launch options.
function withWrapper(opts, enabled) {
    const tokens = (opts || "").trim().split(/\s+/).filter((t) => t && t !== WRAPPER && !OTHER_FG_WRAPPER.test(t));
    if (enabled) {
        let command = tokens.indexOf("%command%");
        if (command < 0) {
            // Like Steam: leading NAME=value assignments stay in front of the command.
            command = 0;
            while (command < tokens.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(tokens[command]))
                command++;
            tokens.splice(command, 0, "%command%");
        }
        tokens.splice(wrapperSlot(tokens), 0, WRAPPER);
    }
    const next = tokens.join(" ");
    return next === "%command%" ? "" : next;
}

// ----- Steam's per-game resolution (Gamescope renders the game at it) -----

// "" when Steam doesn't say: turning CuNNy off then goes back to Steam's default.
async function getResolution(appId) {
    try {
        const r = await SteamClient.Apps.GetResolutionOverrideForApp(appId);
        return r === undefined || r === null ? "" : String(r);
    }
    catch (e) {
        return "";
    }
}
async function setResolution(appId, resolution) {
    try {
        await SteamClient.Apps.SetAppResolutionOverride(appId, resolution || "Default");
    }
    catch (e) {
        await logError(`setResolution(${appId}, ${resolution}): ${String(e)}`);
    }
}
// The screen in pixels, landscape; the backend also reads the built-in screen's own size.
function screenSize() {
    try {
        const scale = window.devicePixelRatio || 1;
        const a = Math.round(window.screen.width * scale), b = Math.round(window.screen.height * scale);
        return a && b ? [Math.max(a, b), Math.min(a, b)] : null;
    }
    catch (e) {
        return null;
    }
}

// ----- look -----

const COLORS = { ok: "#22d3ee", warn: "#fde047", error: "#ff5c93", title: "#c084fc", muted: "#9aa7bd" };
// Scoped to the panel: the Quick Access menu is shared with other plugins. If a Steam update renames its classes,
// these parts go back to Steam's look. The outline is an image on the button's border (a ::before layer doesn't show
// on the device).
function panelCss() {
    const title = DFL.quickAccessControlsClasses?.PanelSectionTitle;
    const button = (state = "") => `.mako-panel .DialogButton:not(.DialogDropDown)${state}`;
    const corners = "polygon(0 0, calc(100% - 9px) 0, 100% 9px, 100% 100%, 9px 100%, 0 calc(100% - 9px))";
    const outline = `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' width='30' height='30'><path d='M.5 .5H20.5L29.5 9.5V29.5H9.5L.5 20.5Z' fill='none' stroke='${COLORS.title}'/></svg>`)}") 9 / 9px`;
    return `
${title ? `.mako-panel .${title} { color: ${COLORS.title} !important; padding-bottom: 4px; border-bottom: 1px solid transparent; border-image: linear-gradient(90deg, ${COLORS.ok}, ${COLORS.error}) 1; }` : ""}
${button()} { background: transparent !important; color: #e8ebf0 !important; border: 1px solid transparent !important; border-image: ${outline} !important; border-radius: 0 !important; box-shadow: none !important; letter-spacing: 0.3px; clip-path: ${corners}; }
${button(".gpfocus")}, ${button(":focus")} { background: ${COLORS.ok} !important; color: #0b0f1a !important; border-image: none !important; }
${button(".gpfocus *")}, ${button(":focus *")} { color: inherit !important; }
${button("[disabled]")}, ${button(".Disabled")} { opacity: 0.5; }
`;
}
// What happened stays in the panel until the next action. `done` also shows a toast, for what can finish with the
// menu closed.
function useNotice() {
    const [notice, setNotice] = SP_REACT.useState(null);
    const ok = (text) => setNotice({ text, success: true });
    return [notice, {
            progress: (text) => setNotice({ text }),
            ok,
            done: (text) => {
                ok(text);
                toaster.toast({ title: PLUGIN_TITLE, body: text.split("\n")[0] });
            },
            fail: (text) => setNotice({ text, error: true }),
            clear: () => setNotice(null),
        }];
}
function NoticeRow({ notice }) {
    if (!notice)
        return null;
    return h(DFL.PanelSectionRow, null,
        h("div", { style: { padding: "12px", marginTop: "8px", backgroundColor: "var(--decky-selected-ui-bg)", borderRadius: "4px", whiteSpace: "pre-wrap", wordBreak: "break-word", color: notice.error ? COLORS.error : notice.success ? COLORS.ok : undefined } }, `${notice.error ? "❌ " : notice.success ? "✅ " : ""}${notice.text}`));
}
function TextRow({ children, color, size = "0.85em" }) {
    return h(DFL.PanelSectionRow, null, h("div", { style: { fontSize: size, color, wordBreak: "break-word" } }, children));
}

// ----- frame generation -----

const FSR_PREVIEW_LABELS = {
    amd412lite: "AMD FSR 4.1.2 Lite · Test",
    amd412full: "AMD FSR 4.1.2 INT8 · Test",
    amd412rdna2: "AMD FSR 4.1.2 RDNA2 INT8 · Test",
    valve411: "Valve FSR 4.1.1 INT8 · Test",
    int8402c: "FSR 4.0.2c INT8 · Test",
    cyboman412: "Cyboman FSR 4.1.2 Lite Lossy · Test",
    helixfsr4: "HelixSR HLX FSR 4 · Test",
};
const UPSCALER_LABEL = { off: "Off", cunny: "CuNNy HQ · NPU", fsr4lite: "FSR 4.1 Lite", xess: "XeSS 3.0", ...FSR_PREVIEW_LABELS };
function upscalerNote(fg) {
    if (fg.anticheat)
        return h("span", { style: { color: COLORS.warn } }, fg.anticheat);
    if (fg.upscaler_attempt)
        return "FSR 4 test in progress or interrupted. If the game is closed, select Off, then reselect the test to retry.";
    if (FSR_PREVIEW_LABELS[fg.upscaler])
        return "Select FSR 3.1 in the game’s graphics settings. Restart the game to apply.";
    if (fg.upscaler_inputs.length) {
        const input = fg.upscaler_inputs.join(" or ");
        return fg.upscaler === "off"
            ? "FSR 4.1 Lite uses Vela’s FSR 4 Fast mode. MAKO can run with either option."
            : `Select ${input} in the game’s graphics settings. Restart the game to apply changes.`;
    }
    if (fg.cunny)
        return `Renders at ${fg.cunny_resolution || "half the screen"}, upscaled 2× on the NPU.`;
    return `CuNNy HQ upscales from half the screen.${fg.cunny_ready ? "" : " First use downloads Vela's NPU package and layers."}`;
}
function FrameGenSection() {
    const [games, setGames] = SP_REACT.useState([]);
    const [appid, setAppid] = SP_REACT.useState("");
    // The picked game's status from the backend; null while it loads.
    const [fg, setFg] = SP_REACT.useState(null);
    const [fps, setFps] = SP_REACT.useState(FPS_MIN);
    const [busy, setBusy] = SP_REACT.useState(false);
    const [notice, say] = useNotice();
    const vela = fg?.fg_engine === "vela";
    // The game picked last: an answer for an earlier pick that arrives late is dropped.
    const picked = SP_REACT.useRef("");
    const saveTimer = SP_REACT.useRef(null);
    SP_REACT.useEffect(() => () => clearTimeout(saveTimer.current), []);
    // The panel stays mounted with the menu closed, so the list is read again whenever the dropdown opens.
    const refreshGames = async () => {
        try {
            const r = await listInstalledGames();
            if (r.status === "success")
                setGames((current) => (JSON.stringify(current) === JSON.stringify(r.games || []) ? current : r.games || []));
        }
        catch (e) {
            await logError(`FrameGenSection -> list: ${String(e)}`);
        }
    };
    SP_REACT.useEffect(() => {
        void refreshGames();
    }, []);
    // On only while the backend has the game and ~/.jedi-lsfg is in its launch options.
    const load = async (id) => {
        try {
            const [r, current] = await Promise.all([getFgStatus(id), getLaunchOptions(parseInt(id, 10)).catch(() => "")]);
            if (picked.current !== id)
                return;
            if (r.status !== "success") {
                say.fail(r.message || "Could not read this game's frame generation.");
                return;
            }
            const wrapped = hasWrapper(current);
            const on = r.enabled && wrapped;
            const options = r.upscaler_options || ["cunny"];
            let selected = r.upscaler || (r.cunny ? "cunny" : "off");
            if (selected !== "off" && !options.includes(selected)) {
                const cleared = await setGameUpscaler(id, "off");
                if (cleared.status !== "success") {
                    if (picked.current === id)
                        say.fail(cleared.message || "Could not turn the previous upscaler off.");
                    return;
                }
                if (cleared.resolution)
                    await setResolution(parseInt(id, 10), cleared.resolution);
                if (wrapped && !on)
                    SteamClient.Apps.SetAppLaunchOptions(parseInt(id, 10), withWrapper(current, false));
                selected = "off";
            }
            if (picked.current !== id)
                return;
            // 2.1.x put ~/.jedi-lsfg after Armada's wrapper; it goes in front, where frame generation comes up.
            if (on || (wrapped && selected !== "off")) {
                const fixed = withWrapper(current, true);
                if (fixed !== current.trim())
                    SteamClient.Apps.SetAppLaunchOptions(parseInt(id, 10), fixed);
            }
            const upscaler = wrapped ? selected : "off";
            setFg({ ...r, enabled: on, upscaler, cunny: upscaler === "cunny", upscaler_options: options,
                upscaler_inputs: r.upscaler_inputs || [] });
            setFps(r.target_fps || FPS_MIN);
        }
        catch (e) {
            await logError(`FrameGenSection -> status: ${String(e)}`);
        }
    };
    // A target still waiting to be saved goes to the game it was set for.
    const pick = (id) => {
        picked.current = id;
        setAppid(id);
        setFg(null);
        say.clear();
        void load(id);
    };
    const toggle = async (enabled) => {
        const id = parseInt(appid, 10);
        try {
            setBusy(true);
            const current = await getLaunchOptions(id);
            if (!enabled) {
                const r = await disableFg(appid);
                if (r.status !== "success") {
                    say.fail(r.message || "Could not turn frame generation off.");
                    return;
                }
                SteamClient.Apps.SetAppLaunchOptions(id, withWrapper(current, fg.upscaler !== "off"));
                setFg({ ...fg, enabled: false });
                say.ok("Frame generation off.");
                return;
            }
            if (!fg?.installed)
                say.progress(vela ? "Preparing Vela Frame Generation…" : "Downloading MAKO Renderer…");
            const nonSteam = !!games.find((g) => g.appid === appid)?.non_steam;
            const r = await enableFg(appid, fps, nonSteam);
            if (r.status !== "success") {
                say.fail(r.message || "Could not turn frame generation on.");
                return;
            }
            SteamClient.Apps.SetAppLaunchOptions(id, withWrapper(current, true));
            if (r.cunny_off)
                await setResolution(id, r.resolution);
            setFg({ ...fg, installed: true, enabled: true, problem: "", fg_engine: r.fg_engine || fg.fg_engine,
                cunny: fg.cunny && !r.cunny_off, cunny_resolution: r.cunny_off ? "" : fg.cunny_resolution,
                upscaler: r.cunny_off ? "off" : fg.upscaler, cunny_ready: fg.cunny_ready || r.fg_engine === "vela" });
            setFps(r.target_fps);
            say.ok(`${r.fg_engine === "vela" ? "Vela Frame Generation" : "MAKO"} on, ${r.target_fps} FPS target.`);
        }
        catch (e) {
            say.fail(String(e));
            await logError(`FrameGenSection -> toggle: ${String(e)}`);
        }
        finally {
            setBusy(false);
        }
    };
    const setUpscaler = async (choice) => {
        if (!fg || choice === fg.upscaler)
            return;
        const id = parseInt(appid, 10);
        try {
            setBusy(true);
            const current = await getLaunchOptions(id);
            const cunny = choice === "cunny";
            const preview = !!FSR_PREVIEW_LABELS[choice];
            if (cunny && !fg.cunny_ready)
                say.progress("Preparing Vela's NPU package and layers…");
            else if (preview)
                say.progress(`Preparing ${FSR_PREVIEW_LABELS[choice]}…`);
            else if ((choice === "xess" && (!fg.xess_ready || !fg.opti_ready)) || (choice === "fsr4lite" && !fg.opti_ready))
                say.progress(`Downloading components for ${UPSCALER_LABEL[choice]}…`);
            const nonSteam = !!games.find((g) => g.appid === appid)?.non_steam;
            const r = await setGameUpscaler(appid, choice, nonSteam, cunny ? screenSize() : null, cunny ? await getResolution(id) : "");
            if (r.status !== "success") {
                say.fail(r.message || "Could not set this game's upscaler.");
                return;
            }
            const fgEnabled = fg.enabled && !r.mako_off && !r.vela_off;
            SteamClient.Apps.SetAppLaunchOptions(id, withWrapper(current, choice !== "off" || fgEnabled));
            if (r.resolution)
                await setResolution(id, r.resolution);
            setFg({ ...fg, enabled: fgEnabled, upscaler: choice, cunny, upscaler_attempt: false,
                cunny_resolution: cunny ? r.resolution : "", cunny_ready: fg.cunny_ready || cunny,
                opti_ready: fg.opti_ready || preview || choice === "fsr4lite" || choice === "xess", xess_ready: fg.xess_ready || choice === "xess" });
            if (cunny)
                say.ok(`CuNNy on at ${r.resolution}, upscaled 2× on the NPU.`);
            else if (choice === "off")
                say.ok(fg.cunny ? "CuNNy off." : "Upscaler off. Restart the game to apply.");
            else
                say.ok(`${UPSCALER_LABEL[choice]} selected. Restart the game to apply.`);
        }
        catch (e) {
            say.fail(String(e));
            await logError(`FrameGenSection -> upscaler: ${String(e)}`);
        }
        finally {
            setBusy(false);
        }
    };
    // Off, the value is what turning it on uses; on, it is saved and reaches a running game.
    const changeFps = (value) => {
        setFps(value);
        clearTimeout(saveTimer.current);
        if (!fg?.enabled)
            return;
        const id = appid;
        saveTimer.current = setTimeout(async () => {
            const r = await setFgTargetFps(id, value).catch((e) => ({ status: "error", message: String(e) }));
            if (r.status !== "success")
                say.fail(r.message || "Could not save the target FPS.");
        }, SAVE_DEBOUNCE_MS);
    };
    const gameLabel = (game) => (game.non_steam ? `${game.name} · non-Steam` : game.name);
    return h(DFL.PanelSection, { title: "Game" },
        h(DFL.PanelSectionRow, null,
            h(DFL.DropdownItem, { rgOptions: games.map((g) => ({ data: g.appid, label: gameLabel(g) })), selectedOption: appid, disabled: busy, onMenuOpened: () => void refreshGames(), onChange: (o) => pick(o.data), strDefaultLabel: "Select a game..." })),
        appid && fg && h(DFL.PanelSectionRow, null,
            h(DFL.ToggleField, { label: vela ? "Vela Frame Generation" : "MAKO", description: fg.anticheat || fg.problem
                    ? h("span", { style: { color: COLORS.warn } }, fg.anticheat || fg.problem)
                    : vela ? "NPU frame generation with or without CuNNy. The layer loads when the game starts."
                        : "Lossless Scaling frame generation via MAKO 4.6.0, up to 4× to reach the target FPS.",
                checked: fg.enabled, disabled: busy || (!!fg.anticheat && !fg.enabled), onChange: (v) => void toggle(v) })),
        appid && fg && h(DFL.PanelSectionRow, null,
            h(DFL.SliderField, { label: `Target FPS · ${fps}`, value: fps, min: FPS_MIN, max: FPS_MAX, step: 1, notchCount: FPS_NOTCHES.length, notchLabels: FPS_NOTCHES, notchTicksVisible: true, showValue: false, disabled: busy, onChange: changeFps })),
        appid && fg && h(DFL.PanelSectionRow, null,
            h(DFL.DropdownItem, { label: "Upscaler", description: upscalerNote(fg),
                rgOptions: ["off", ...fg.upscaler_options].map((data) => ({ data, label: UPSCALER_LABEL[data] })),
                selectedOption: fg.upscaler, disabled: busy || !!fg.anticheat, onChange: (o) => void setUpscaler(o.data) })),
        h(NoticeRow, { notice }));
}

// ----- plugin update -----

// Survives the reload after an update, so the reloaded panel can say it worked.
const UPDATED_KEY = "mako-armada-updated-to";
// The bullets of a release's notes, without their markdown.
const releaseNotePoints = (notes) => String(notes || "")
    .split(/\r?\n/)
    .filter((line) => /^\s*[-*]\s+/.test(line))
    .map((line) => line.replace(/^\s*[-*]\s+/, "").replace(/\*\*|`/g, ""));
// Components installed on the device and their latest releases.
function componentLines(c) {
    if (c.message)
        return [`${c.name}: ${c.message}`];
    if (c.id !== "vela")
        return [componentVersion(c.name, c.installed_version, c.latest_version)];
    const layer = !c.layer_installed ? `CuNNy: not installed${c.latest_version ? ` (Vela ${c.latest_version})` : ""}`
        : c.latest_version && c.latest_version !== c.layer_installed ? `CuNNy from Vela ${c.layer_installed} · Vela ${c.latest_version} available`
            : `CuNNy from Vela ${c.layer_installed} (latest)`;
    const newer = c.npu_latest && c.npu_installed != null && c.npu_latest > c.npu_installed;
    const npu = c.npu_installed == null ? `NPU package: not installed${c.npu_latest ? ` (${c.npu_latest})` : ""}`
        : c.npu_mode === "system" ? `NPU package ${c.npu_installed}, Vela's system install${newer ? ` · ${c.npu_latest} available in Vela` : ""}`
            : `NPU package ${c.npu_installed}${newer ? ` · ${c.npu_latest} available` : " (latest)"}`;
    return [layer, componentVersion("Vela Frame Generation", c.fg_installed, c.latest_version),
        npu, componentVersion("Vela OptiScaler", c.opti_installed, c.latest_version)];
}
function componentVersion(name, installed, latest) {
    if (!installed)
        return `${name}: not installed${latest ? ` (${latest})` : ""}`;
    return `${name} ${installed}${latest && latest !== installed ? ` · ${latest} available` : ""}`;
}
function PluginUpdateSection() {
    const [info, setInfo] = SP_REACT.useState(null);
    const [components, setComponents] = SP_REACT.useState(null);
    const [checking, setChecking] = SP_REACT.useState(false);
    const [updating, setUpdating] = SP_REACT.useState(false);
    const [notice, say] = useNotice();
    const checks = SP_REACT.useRef(0);
    const updateParts = async () => {
        try {
            setUpdating(true);
            say.progress("Updating components…");
            const r = await updateUpscalers();
            if (r.status !== "success") {
                say.fail(r.message || "Could not update the components.");
                return;
            }
            say.done(r.installed?.length ? `Installed ${r.installed.join(" and ")}.` : "Components are up to date.");
            void refresh(true);
        }
        catch (e) {
            say.fail(String(e));
            await logError(`PluginUpdateSection -> upscalers: ${String(e)}`);
        }
        finally {
            setUpdating(false);
        }
    };
    // The plugin's line and the upscalers' show each as soon as its own answer comes; a newer check drops older answers.
    const refresh = async (force = false) => {
        const check = ++checks.current;
        setChecking(true);
        const plugin = answerWithin(getPluginUpdateStatus(force), CHECK_WAIT_MS, "PluginUpdateSection -> status").then((status) => {
            if (check !== checks.current)
                return;
            setInfo(status);
            let updatedTo = null;
            try {
                updatedTo = localStorage.getItem(UPDATED_KEY);
                if (updatedTo)
                    localStorage.removeItem(UPDATED_KEY);
            }
            catch (e) { }
            if (updatedTo && updatedTo === status?.installed_version)
                say.done(`Updated to v${updatedTo}.`);
        });
        const parts = answerWithin(getComponentUpdates(force), CHECK_WAIT_MS, "PluginUpdateSection -> components").then((answer) => {
            if (check === checks.current)
                setComponents(answer);
        });
        await Promise.all([plugin, parts]);
        if (check === checks.current)
            setChecking(false);
    };
    SP_REACT.useEffect(() => {
        void refresh();
    }, []);
    const update = async () => {
        try {
            setUpdating(true);
            say.progress(`Downloading v${info.latest_version}…`);
            const r = await installPluginUpdate();
            if (r.status !== "success") {
                say.fail(`${r.message || "Update failed."}\n${info.url}`);
                return;
            }
            say.progress(`v${r.version} installed. Reloading…`);
            try {
                localStorage.setItem(UPDATED_KEY, r.version);
            }
            catch (e) { }
            try {
                await window.DeckyBackend.call("loader/reload_plugin", r.plugin_name || PLUGIN_NAME);
            }
            catch (e) {
                say.fail(`v${r.version} installed. Restart Decky to load it.`);
                await logError(`PluginUpdateSection -> reload: ${String(e)}`);
            }
        }
        catch (e) {
            say.fail(String(e));
            await logError(`PluginUpdateSection -> install: ${String(e)}`);
        }
        finally {
            setUpdating(false);
        }
    };
    const statusLine = !info
        ? "Checking for updates…"
        : info.status !== "success"
            ? info.message || "Could not check for updates."
            : info.update_available
                ? `Plugin v${info.installed_version} installed — v${info.latest_version} available`
                : `Plugin v${info.installed_version || "?"} installed (${info.installed_version?.includes("-test.") ? "test build" : "latest"})`;
    const size = info?.size ? ` (${Math.max(1, Math.round(info.size / 1048576))} MB)` : "";
    const notePoints = info?.update_available ? releaseNotePoints(info.notes) : [];
    const parts = components?.status === "success" ? components.components || [] : [];
    const partLines = components?.status === "success" ? parts.flatMap(componentLines)
        : components && components.message !== NO_BACKEND ? [components.message || "Could not check the upscalers' components."] : [];
    const partsUpdate = parts.some((c) => c.update_available);
    return h(DFL.PanelSection, { title: "Updates" },
        h(TextRow, { color: info?.update_available ? COLORS.warn : undefined }, statusLine),
        notePoints.length > 0 && h(TextRow, { color: COLORS.muted }, notePoints.map((point, i) => h("div", { key: i, style: { marginTop: i ? "4px" : 0 } }, `• ${point}`))),
        partLines.length > 0 && h(TextRow, { color: COLORS.muted },
            h("div", null, "Components"),
            partLines.map((line, i) => h("div", { key: i, style: { marginTop: "4px" } }, `• ${line}`))),
        partsUpdate && h(DFL.PanelSectionRow, null,
            h(DFL.ButtonItem, { layout: "below", onClick: () => void updateParts(), disabled: updating }, updating ? "Updating…" : "Update components")),
        h(DFL.PanelSectionRow, null, info?.update_available
            ? h(DFL.ButtonItem, { layout: "below", onClick: () => void update(), disabled: updating }, updating ? "Updating…" : `Update to v${info.latest_version}${size}`)
            : h(DFL.ButtonItem, { layout: "below", onClick: () => void refresh(true), disabled: checking || updating }, checking ? "Checking…" : "Check for updates")),
        h(NoticeRow, { notice }));
}

function MainContent() {
    // ARM64 or not, from the backend; null until it answers.
    const [host, setHost] = SP_REACT.useState(null);
    SP_REACT.useEffect(() => {
        void answerWithin(getHostInfo(), HOST_WAIT_MS, "MainContent -> host")
            .then((r) => setHost(r && r.status === "success" ? r : { arm64: false, message: r?.message }));
    }, []);
    return h("div", { className: "mako-panel" },
        h("style", null, panelCss()),
        host === null
            ? h(DFL.PanelSection, null, h(TextRow, null, "Loading…"))
            : host.arm64
                ? h(FrameGenSection, null)
                : h(DFL.PanelSection, null, h(TextRow, { color: COLORS.warn }, host.message || "Mako-Armada runs on Armada and other ARM64 systems only.")),
        h(PluginUpdateSection, null));
}

var index = definePlugin(() => ({
    name: PLUGIN_TITLE,
    titleView: h("div", null, PLUGIN_TITLE),
    alwaysRender: true,
    content: h(MainContent, null),
    icon: h(FgIcon, null),
}));

export { index as default };
