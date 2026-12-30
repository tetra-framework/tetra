import logging
import urllib.request
import base64
import hashlib
import json
import tarfile
import shutil
from typing import Any

from django.conf import settings
from pathlib import Path
import platform
import os
from . import default_settings

logger = logging.getLogger(__name__)

# The version of esbuild to use
ESBUILD_VERSION = "0.27.2"

# SHA-512 of the esbuild archive per platform, copied from the `dist.integrity`
# field of https://registry.npmjs.org/@esbuild/<platform>/<version>.
# These hashes belong to ESBUILD_VERSION and MUST be updated together with it.
ESBUILD_INTEGRITY = {
    "linux-x64": "sha512-uwp2Tip5aPmH+NRUwTcfLb+W32WXjpFejTIOWZFw/v7/KnpCDKG66u4DLcurQpiYTiYwQ9B7KOeMJvLCu/OvbA==",
    "linux-arm64": "sha512-hYxN8pr66NsCCiRFkHUAsxylNOcAQaxSSkHMMjcpx0si13t1LHFphxJZUiGwojB1a/Hd5OiPIqDdXONia6bhTw==",
    "darwin-x64": "sha512-ZxtijOmlQCBWGwbVmwOF/UCzuGIbUkqB1faQRf5akQmxRJ1ujusWsb3CVfk/9iZKr2L5SMU5wPBi1UWbvL+VQA==",
    "darwin-arm64": "sha512-davCD2Zc80nzDVRwXTcQP/28fiJbcOwvdolL0sOiOsbwBa72kegmVU0Wrh1MYrbuCL98Omp5dVhQFWRKR2ZAlg==",
    "windows-x64": "sha512-sRdU18mcKf7F+YgheI/zGf5alZatMUTKj/jNS6l744f9u3WFu4v7twcUI9vu4mknF4Y9aDlblIie0IM+5xxaqQ==",
    "windows-arm64": "sha512-Yaf78O/B3Kkh+nKABUF++bvJv5Ijoy9AN1ww904rOXZFLWVc5OLOfL56W+C8F9xn5JQZa3UX6m+IktJnIb1Jjg==",
}


def get_setting(name) -> Any:
    if hasattr(settings, name):
        return getattr(settings, name)
    return getattr(default_settings, name, None)


def download_esbuild(plat_key: str, dest_path: Path):
    """
    Downloads esbuild for the given platform.
    """
    platforms = {
        "linux-x64": "@esbuild/linux-x64",
        "linux-arm64": "@esbuild/linux-arm64",
        "darwin-x64": "@esbuild/darwin-x64",
        "darwin-arm64": "@esbuild/darwin-arm64",
        "windows-x64": "@esbuild/win32-x64",
        "windows-arm64": "@esbuild/win32-arm64",
    }

    if plat_key not in platforms:
        raise Exception(f"Unsupported platform for esbuild: {plat_key}")

    npm_package = platforms[plat_key]
    url = f"https://registry.npmjs.org/{npm_package}/-/{npm_package.split('/')[-1]}-{ESBUILD_VERSION}.tgz"

    logger.info(f"Tetra: Downloading esbuild for {plat_key} from {url}")

    temp_tgz = dest_path.parent / f"{plat_key}.tgz"
    try:
        urllib.request.urlretrieve(url, temp_tgz)

        digest = hashlib.sha512(temp_tgz.read_bytes()).digest()
        actual = "sha512-" + base64.b64encode(digest).decode()
        expected = ESBUILD_INTEGRITY[plat_key]
        if actual != expected:
            raise ValueError(
                f"Integrity check failed for esbuild {ESBUILD_VERSION} ({plat_key}) "
                f"downloaded from {url}: expected {expected}, got {actual}. "
                "Refusing to install — retry, or set TETRA_ESBUILD_PATH to your own binary."
            )

        # Extract
        extract_dir = dest_path.parent / f"temp_{plat_key}"
        if extract_dir.exists():
            shutil.rmtree(extract_dir)
        extract_dir.mkdir(parents=True)

        with tarfile.open(temp_tgz, "r:gz") as tar:
            tar.extractall(path=extract_dir, filter="data")

        bin_name = "esbuild.exe" if "windows" in plat_key else "esbuild"

        # Find the binary in extract_dir
        found_bin = None
        for p in extract_dir.rglob(bin_name):
            found_bin = p
            break

        if found_bin:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(found_bin), str(dest_path))
            if "windows" not in plat_key:
                dest_path.chmod(0o755)
            logger.info(f"Tetra: Installed esbuild to {dest_path}")
        else:
            raise Exception(f"Could not find {bin_name} in downloaded archive")

    finally:
        if temp_tgz.exists():
            temp_tgz.unlink()
        if "extract_dir" in locals() and extract_dir.exists():
            shutil.rmtree(extract_dir)


def get_esbuild_path() -> str:
    # User override in settings.py
    if hasattr(settings, "TETRA_ESBUILD_PATH"):
        return settings.TETRA_ESBUILD_PATH

    # Detect platform for bundled binary
    system = platform.system()
    machine = platform.machine()
    plat_key = None
    if system == "Linux":
        if machine == "x86_64":
            plat_key = "linux-x64"
        elif machine in ("aarch64", "arm64"):
            plat_key = "linux-arm64"
    elif system == "Darwin":
        if machine == "x86_64":
            plat_key = "darwin-x64"
        elif machine == "arm64":
            plat_key = "darwin-arm64"
    elif system == "Windows":
        if machine == "AMD64":
            plat_key = "windows-x64"
        elif machine == "ARM64":
            plat_key = "windows-arm64"

    bin_name = "esbuild"
    if system == "Windows":
        bin_name = "esbuild.exe"

    bundled_bin = None
    if plat_key:
        bundled_bin = Path(__file__).parent / "bin" / f"{bin_name}-{plat_key}"

        if bundled_bin.exists():
            return str(bundled_bin)

        # Try to download if it doesn't exist
        try:
            download_esbuild(plat_key, bundled_bin)
            if bundled_bin.exists():
                return str(bundled_bin)
        except Exception as e:
            logger.error(f"Tetra: Failed to download esbuild: {e}")

    # Fallback to node_modules
    if system == "Windows":
        bin_name = "esbuild.cmd"
    else:
        bin_name = "esbuild"

    if hasattr(settings, "BASE_DIR") and settings.BASE_DIR:
        node_bin = Path(settings.BASE_DIR) / "node_modules" / ".bin" / bin_name
        if node_bin.exists():
            return str(node_bin)

    return bin_name
