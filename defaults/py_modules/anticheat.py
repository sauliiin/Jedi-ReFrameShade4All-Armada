"""Games with an anti-cheat get neither MAKO nor CuNNy: an anti-cheat can take a Vulkan layer in the game's process
for a cheat, and the account is what pays.

A game counts as having one when its folder (or the folders below it, three levels deep) has a file or folder that
one installs, or when it is one of the games below, whose anti-cheat lives outside the game's folder or comes with an
update.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

# (name shown in the panel, lowercase pieces of the names of the files it installs)
MARKERS = (
    ("Easy Anti-Cheat", ("easyanticheat", "start_protected_game", "eac_launcher")),
    ("EA Javelin Anti-Cheat", ("eaanticheat",)),
    ("BattlEye", ("battleye", "beservice", "beclient")),
    ("Riot Vanguard", ("vgc.exe", "vgk.sys")),
    ("XIGNCODE3", ("xigncode",)),
    ("nProtect GameGuard", ("nprotect", "gameguard", "gamemon")),
    ("Anti-Cheat Expert", ("anticheatexpert", "ace-base")),
    ("mhyprot", ("mhyprot", "hoyokprotect")),
    ("EQU8", ("equ8",)),
    ("PunkBuster", ("pbsvc", "pbcl", "punkbuster")),
    ("Denuvo Anti-Cheat", ("denuvo-anti-cheat", "denuvo_anti_cheat")),
    ("NetEase anti-cheat", ("ngclient",)),
)
# Only these kinds of files count, so a texture or a sound with such a name doesn't block a game.
FILE_SUFFIXES = (".exe", ".dll", ".sys", ".des", ".bin", ".json", ".cfg")
# Folders an anti-cheat installs, by their whole name.
FOLDERS = {
    "easyanticheat": "Easy Anti-Cheat",
    "easyanticheat_eos": "Easy Anti-Cheat",
    "battleye": "BattlEye",
    "xigncode": "XIGNCODE3",
    "xigncode3": "XIGNCODE3",
    "gameguard": "nProtect GameGuard",
    "punkbuster": "PunkBuster",
    "equ8": "EQU8",
}
APPIDS = {
    "230410": "Warframe's anti-cheat",
    "252490": "Easy Anti-Cheat",          # Rust
    "359550": "BattlEye",                 # Rainbow Six Siege
    "393380": "Easy Anti-Cheat",          # Squad
    "553850": "nProtect GameGuard",       # Helldivers 2
    "578080": "BattlEye",                 # PUBG
    "1085660": "BattlEye",                # Destiny 2
    "1172470": "Easy Anti-Cheat",         # Apex Legends
    "1599340": "Easy Anti-Cheat",         # Lost Ark
    "1665460": "an anti-cheat",           # eFootball
    "1938090": "Ricochet",                # Call of Duty
    "2073850": "Easy Anti-Cheat",         # The Finals
    "2767030": "Anti-Cheat Expert",       # Marvel Rivals
}
DEPTH = 3
MAX_ENTRIES = 20000   # a game folder this big stops being searched, and counts as having none


def _named(name: str, is_dir: bool) -> str:
    lower = name.lower()
    if is_dir:
        return FOLDERS.get(lower, "")
    if not lower.endswith(FILE_SUFFIXES):
        return ""
    for label, pieces in MARKERS:
        if any(piece in lower for piece in pieces):
            return label
    return ""


def detect(appid: str, folders: Iterable[Path]) -> str:
    """The anti-cheat the game has, by name, or "" for none found. Never raises."""
    if str(appid) in APPIDS:
        return APPIDS[str(appid)]
    seen = 0
    for folder in folders:
        try:
            root = Path(folder)
            if not root.is_dir():
                continue
            for current, dirs, files in os.walk(root):
                depth = len(Path(current).relative_to(root).parts)
                for name in dirs:
                    if label := _named(name, True):
                        return label
                for name in files:
                    if label := _named(name, False):
                        return label
                seen += len(dirs) + len(files)
                if seen > MAX_ENTRIES:
                    return ""
                if depth >= DEPTH - 1:
                    dirs[:] = []
        except (OSError, ValueError):
            continue
    return ""
