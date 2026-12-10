"""Vela's NPU package (github.com/zrprod9-cmyk/vela, GPL-3.0): the runtime and networks for the Hexagon NPU of
Snapdragon handhelds, which CuNNy and FSR 4 on the NPU run on. It carries Qualcomm's QNN runtime, which may only be
distributed as part of Vela, so it always comes from Vela's own releases.

For now the plugin only reads which package is installed, and where Vela installed it. Both of Vela's installs keep
the package number in a release file: the password-free one in the home folder, the system extension (sudo) under
/var/lib/extensions or, once merged, /usr/lib/extension-release.d.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

USER_RELEASE = Path(".local/share/vela/npu/release.env")
SYSTEM_RELEASES = (
    Path("/var/lib/extensions/armada-vela-npu-qnn/usr/lib/extension-release.d/extension-release.armada-vela-npu-qnn"),
    Path("/usr/lib/extension-release.d/extension-release.armada-vela-npu"),
)
PACKAGE_RE = re.compile(r"^(?:X_)?VELA_NPU_PACKAGE=(\d+)\s*$", re.MULTILINE)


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
