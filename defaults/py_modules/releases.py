"""The newest published release of a GitHub repository and its files, for the update check.

GitHub's API is read first. It allows 60 unauthenticated requests an hour per public IP, shared by the whole network
(and, behind an ISP's CGNAT, by strangers), so when it refuses, the same facts are read from github.com's release pages:
the latest release (GitHub's: not a draft, not a pre-release), and the list of its files with each one's SHA-256, a
fragment the release page loads separately.

The network is the caller's: `fetch(url, accept)` returns the URL that redirects ended at, and the body.
"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from typing import Callable, Optional, Pattern

API_RELEASES = "https://api.github.com/repos/{repo}/releases"
PAGE_RELEASES = "https://github.com/{repo}/releases"
API_ACCEPT = "application/vnd.github+json"
PAGE_SIZE_UNITS = {"Bytes": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}
NOTES_LIMIT = 1500

Fetch = Callable[[str, str], "tuple[str, str]"]


def parse_version(version: str) -> tuple[int, ...]:
    """(3, 1, 0) for "3.1.0", (40,) for "40", () for anything else."""
    if not version or not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return ()
    return tuple(int(part) for part in version.split("."))


def _version_order(version: str):
    base, _, suffix = version.partition("-")
    numbers = parse_version(base)
    if numbers and not suffix and base == version:
        return numbers, 1, 0
    preview = re.fullmatch(r"test\.(\d+)", suffix)
    if numbers and preview:
        return numbers, 0, int(preview[1])
    return None


def is_newer(installed: str, latest: str) -> bool:
    installed_order, latest_order = _version_order(installed), _version_order(latest)
    if installed_order is None or latest_order is None:
        return installed != latest
    return installed_order < latest_order


def _asset(name: str, url, size, sha256: str, notes: str, tag: str) -> dict:
    return {"name": name, "url": url, "size": size, "sha256": sha256, "notes": notes, "tag": tag}


def assets_from_api(answer) -> list[dict]:
    """The files of the published releases in an API answer (one release, or a list of them)."""
    assets = []
    for release in answer if isinstance(answer, list) else [answer]:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        notes, tag = str(release.get("body") or ""), str(release.get("tag_name") or "")
        for asset in release.get("assets") or []:
            digest = str(asset.get("digest") or "")
            assets.append(_asset(str(asset.get("name") or ""), asset.get("browser_download_url"), asset.get("size"),
                                 digest[7:] if digest.startswith("sha256:") else "", notes, tag))
    return assets


def notes_from_page(page: str) -> str:
    """The release's list items as Markdown bullets: the panel shows only those of the notes."""
    start = page.find('data-test-selector="body-content"')
    if start < 0:
        return ""
    end = page.find("expanded_assets", start)
    items = re.findall(r"<li[^>]*>(.*?)</li>", page[start:end if end > 0 else None], re.S)
    return "\n".join("- " + " ".join(html.unescape(re.sub(r"<[^>]+>", "", item)).split()) for item in items)


def assets_from_page(page_url: str, page: str, fragment: str) -> list[dict]:
    """The files of a release page (its URL and HTML) and of its asset-list fragment."""
    notes = notes_from_page(page)
    tag = urllib.parse.unquote(page_url.rsplit("/releases/tag/", 1)[-1]) if "/releases/tag/" in page_url else ""
    assets = []
    for row in fragment.split("<li")[1:]:
        link = re.search(r'href="([^"]*/releases/download/[^"]+)"', row)
        if not link:
            continue
        url = urllib.parse.urljoin(page_url, html.unescape(link.group(1)))
        digest = re.search(r"sha256:([0-9a-f]{64})", row)
        size = re.search(r">\s*([\d.]+) (Bytes|KB|MB|GB)\s*<", row)
        assets.append(_asset(urllib.parse.unquote(url.rsplit("/", 1)[1]), url,
                             round(float(size.group(1)) * PAGE_SIZE_UNITS[size.group(2)]) if size else None,
                             digest.group(1) if digest else "", notes, tag))
    return assets


def _assets_from_pages(repo: str, fetch: Fetch) -> list[dict]:
    page_url, page = fetch(f"{PAGE_RELEASES.format(repo=repo)}/latest", "")
    if "/releases/tag/" not in page_url:
        return []   # no release yet
    _, fragment = fetch(page_url.replace("/releases/tag/", "/releases/expanded_assets/", 1), "")
    return assets_from_page(page_url, page, fragment)


def latest_assets(repo: str, fetch: Fetch, every_release: bool = False,
                  warn: Optional[Callable[[str], None]] = None) -> list[dict]:
    """The files of the repository's latest published release. With every_release, those of its last 20 published
    releases (the API only: the pages give the latest)."""
    url = f"{API_RELEASES.format(repo=repo)}?per_page=20" if every_release else f"{API_RELEASES.format(repo=repo)}/latest"
    try:
        return assets_from_api(json.loads(fetch(url, API_ACCEPT)[1]))
    except Exception as api_error:
        if warn:
            warn(f"[Mako-Armada] GitHub API failed for {repo} ({api_error}); reading the release pages instead")
        try:
            return _assets_from_pages(repo, fetch)
        except Exception as page_error:
            raise RuntimeError(f"{api_error}; release page: {page_error}") from page_error


def newest(assets: list[dict], pattern: Pattern) -> Optional[dict]:
    """The file whose name matches `pattern` with the highest version (the pattern's first group)."""
    best = None
    for asset in assets:
        match = pattern.match(asset["name"])
        if match and (not best or parse_version(match.group(1)) > parse_version(best["version"])):
            best = {**asset, "version": match.group(1), "notes": asset["notes"][:NOTES_LIMIT]}
    return best
