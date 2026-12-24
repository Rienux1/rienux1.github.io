"""Publish an APK mirror only after its complete bytes have been verified."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import urllib.request
import zipfile

REPO = "Rienux1/rienux1.github.io"
SITE = "https://rienux1.github.io"
NAME = re.compile(r"Spendly-([0-9]+(?:\.[0-9]+){1,2})-V([0-9]+)\.apk", re.I)


def select_asset(release):
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("Only published stable releases can become website downloads")
    candidates = [a for a in release.get("assets", [])
                  if NAME.fullmatch(a.get("name", "")) and a.get("state") == "uploaded"]
    if not candidates:
        raise ValueError("The latest release has no uploaded Spendly APK; keeping current downloads")
    asset = max(candidates, key=lambda a: int(NAME.fullmatch(a["name"])[2]))
    match = NAME.fullmatch(asset["name"])
    version, revision = match[1], int(match[2])
    tag = release.get("tag_name", "")
    if not re.fullmatch(r"V" + str(revision), tag, re.I):
        raise ValueError("APK revision and release tag disagree")
    expected_url = f"https://github.com/{REPO}/releases/download/{tag}/{asset['name']}"
    if asset.get("browser_download_url") != expected_url:
        raise ValueError("Unexpected APK origin")
    digest = asset.get("digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("GitHub has not supplied a SHA-256 digest; keeping current downloads")
    size = asset.get("size")
    if type(size) is not int or not 1_000_000 <= size < 100 * 1024 * 1024:
        raise ValueError("APK does not fit the repository mirror size limit")
    return {"version": version, "revision": revision, "tag": tag,
            "filename": asset["name"], "size": size, "sha256": digest[7:],
            "github_url": expected_url}


def verify_apk(path, metadata):
    if path.stat().st_size != metadata["size"]:
        raise ValueError("Incomplete APK download")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != metadata["sha256"]:
        raise ValueError("APK SHA-256 mismatch")
    with zipfile.ZipFile(path) as apk:
        if "AndroidManifest.xml" not in apk.namelist() or not any(
                n.endswith(".dex") for n in apk.namelist()):
            raise ValueError("File is not an Android application")
        if apk.testzip() is not None:
            raise ValueError("Damaged APK ZIP entries")


def prepare_index(source, metadata):
    """Keep the no-JavaScript links and baked-in fallback on a verified release."""
    revision = metadata["revision"]
    current = re.search(r"let release=\{version:'[^']+',rev:'([0-9]+)'", source)
    if not current or revision < int(current[1]):
        raise ValueError("Refusing to replace newer website downloads with an older release")
    local = f"{SITE}/downloads/{metadata['filename']}"
    remote = metadata["github_url"]
    replacements = [
        (r'(<a\b[^>]*\bdata-download=""[^>]*\bhref=")[^"]+', lambda m: m[1] + local),
        (r'(<a\b[^>]*\bdata-download-alt\b[^>]*\bhref=")[^"]+', lambda m: m[1] + remote),
        (r"(?<![A-Za-z])fallback='[^']+'", lambda m: "fallback='" + local + "'"),
        (r"githubFallback='[^']+'", lambda m: "githubFallback='" + remote + "'"),
        (r"let release=\{version:'[^']+',rev:'[0-9]+',size:'[^']*',url:fallback,alt:githubFallback\}",
         lambda m: "let release={version:'" + metadata["version"] + "',rev:'" + str(revision)
         + "',size:' · " + f"{metadata['size']/1_000_000:.2f}"
         + " MB',url:fallback,alt:githubFallback}"),
    ]
    for pattern, replacement in replacements:
        source, count = re.subn(pattern, replacement, source)
        if count != 1:
            raise ValueError("Website download markup changed; refusing a partial update")
    source = re.sub(r'(<span data-release="">[^<]*<bdi>)[^<]+',
                    lambda m: m[1] + metadata["version"] + " · V" + str(revision), source)
    source = re.sub(r'("softwareVersion"\s*:\s*")[^"]+',
                    lambda m: m[1] + metadata["version"], source)
    return source


def publish(root, downloaded, metadata):
    """Validate everything before changing any public download references."""
    verify_apk(downloaded, metadata)
    index = root / "index.html"
    updated = prepare_index(index.read_text(), metadata)
    output = root / "downloads"
    output.mkdir(exist_ok=True)
    target = output / metadata["filename"]
    staging = output / (metadata["filename"] + ".tmp")
    shutil.copyfile(downloaded, staging)
    os.replace(staging, target)
    index.write_text(updated)
    (output / "latest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")


def request(url, authenticated=False):
    headers = {"User-Agent": "Spendly-download-mirror", "Accept": "application/vnd.github+json"}
    if authenticated and os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)


def main():
    root = Path.cwd()
    # A release can be published while GitHub is still finishing its uploaded assets.
    for attempt in range(4):
        try:
            with request(f"https://api.github.com/repos/{REPO}/releases/latest", True) as response:
                metadata = select_asset(json.load(response))
            break
        except Exception as error:
            if attempt == 3:
                raise
            print(f"Release not ready: {type(error).__name__}; retrying", flush=True)
            time.sleep(5 * (attempt + 1))
    with tempfile.TemporaryDirectory() as folder:
        downloaded = Path(folder) / metadata["filename"]
        for attempt in range(3):
            try:
                with request(metadata["github_url"]) as response, downloaded.open("wb") as stream:
                    shutil.copyfileobj(response, stream)
                verify_apk(downloaded, metadata)
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(3 * (attempt + 1))
        publish(root, downloaded, metadata)
    print(f"Verified V{metadata['revision']}: {metadata['size']} bytes; download references updated")


if __name__ == "__main__":
    main()
