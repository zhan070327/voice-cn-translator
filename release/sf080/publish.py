"""Publish the exact separately verified 0.8.0 pair from a pre-staged draft."""
import argparse
from hashlib import sha256
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import urlsplit

import requests
from urllib.request import Request, urlopen

from packaging.version import Version

from scripts import cos_installer_multipart as upload
from scripts import publish_cos as cos
from scripts.publish_paired_release import _find_github_release, _stage_installer, verify_github_assets
from valorant_translator.updates.domestic import parse_manifest
from valorant_translator.updates.github import INSTALLERS, UpdateError
from valorant_translator.version import APP_VERSION

REPO = "zhan070327/voice-cn-translator"
SOURCE = "512a3ad15cb3f38bf15c74cd7817f75492eb358f"
TAG = "v0.8.0"
# SHA-256 commitments to the verified private run and ZIP, followed by public EXE locks.
BASELINE = "8d57a7dfd86cdbc52863a9dc7d6f33517ee493aca39738ccb27b5843094c2ad0"
CPU_RUN = "2ec9fc51f6763d756c56e203032919b1f373270abdbfd0497b71cc26435f3f11"
CPU_ARTIFACT = "c60ab548794682fe06114002f8e4d6d97266f93c1d6885925c1a98d77b22638b"
CPU = (CPU_RUN, CPU_ARTIFACT, 234138707, "6ed73816907bdba0a4b11eed187a30493dbac847c93f2ea937c1ca176d5bdf63")
GPU_RUN = "22063790254cf2b3df579599f80c609a723bb9020f032a223ada21a688d99abb"
GPU_ARTIFACT = "85dce7abe9013fbae9adbe7a58612f490337e4f814b60106c953b2270d1f6035"
GPU = (GPU_RUN, GPU_ARTIFACT, 1641924366, "934cbc83bb703248eabff2357f49edda9453b892aa1bda0d6c4c3a65c475061e")


def manifest_for(notes):
    if APP_VERSION != "0.8.0" or not notes or len(notes) > 800:
        raise UpdateError("Wrong source version or release notes.")
    entries = {}
    for edition, (run, artifact, size, digest) in (("cpu", CPU), ("gpu", GPU)):
        expected = (CPU_RUN, CPU_ARTIFACT) if edition == "cpu" else (GPU_RUN, GPU_ARTIFACT)
        if ((run, artifact) != expected
                or any(not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin)
                       or pin == "0" * 64 for pin in expected)
                or type(size) is not int or not 0 < size < 2**31
                or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
                or digest == "0" * 64):
            raise UpdateError(f"{edition}: verified artifact lock is incomplete.")
        entries[edition] = {
            "version": APP_VERSION, "size": size, "sha256": digest, "release_notes": notes,
            "download_url": f"{cos.ORIGIN}/releases/{APP_VERSION}/{INSTALLERS[edition]}",
        }
    if entries["gpu"]["size"] - entries["cpu"]["size"] <= 1_000_000_000:
        raise UpdateError("CPU/GPU size difference did not pass the existing release gate.")
    return {**entries["gpu"], "editions": {"cpu": entries["cpu"]}}


def api(endpoint, *args):
    return json.loads(subprocess.check_output(["gh", "api", endpoint, *args], text=True))


def verify_tag(*, must_exist=False):
    matches = api(f"repos/{REPO}/git/matching-refs/tags/{TAG}")
    exact = [ref["object"] for ref in matches if ref["ref"] == f"refs/tags/{TAG}"]
    if not exact and not must_exist:
        return
    if len(exact) != 1 or exact[0].get("type") != "commit" or exact[0].get("sha") != SOURCE:
        raise UpdateError("v0.8.0 tag missing or not a lightweight ref to the locked source.")


def draft_assets(manifest, notes):
    release = _find_github_release(REPO, TAG)
    if (not release or release["id"] != 482863682 or not release["draft"] or not release["prerelease"]
            or release["target_commitish"] != SOURCE or (release.get("body") or "").strip() != notes):
        raise UpdateError("Expected an invisible paired prerelease draft pinned to the source SHA and reviewed notes.")
    release_id = release["id"]
    assets = api(f"repos/{REPO}/releases/{release_id}/assets")
    verify_pair(assets, manifest)
    return release_id, assets


def verify_pair(assets, manifest):
    if sorted(asset["name"] for asset in assets) != sorted(INSTALLERS.values()):
        raise UpdateError("Draft must contain exactly one installer per edition.")
    verify_github_assets(assets, manifest)


def download_pair(assets, folder, manifest):
    entries = {INSTALLERS["gpu"]: manifest, INSTALLERS["cpu"]: manifest["editions"]["cpu"]}
    for asset in assets:
        name = asset["name"]
        path = folder / name
        with path.open("wb") as handle:
            subprocess.run(["gh", "api", f"repos/{REPO}/releases/assets/{asset['id']}",
                            "-H", "Accept: application/octet-stream"], stdout=handle, check=True)
        with path.open("rb") as handle:
            is_exe = handle.read(2) == b"MZ"
        entry = entries[name]
        if not is_exe or path.stat().st_size != entry["size"] or cos.digest_file(path) != entry["sha256"]:
            raise UpdateError(f"{name}: downloaded bytes do not match the verified release lock.")


def manifest_payload(manifest, previous, *, allow_identical=False):
    if not previous:
        raise UpdateError("COS latest.json baseline is missing.")
    payload = dict(manifest)
    try:
        old = json.loads(previous)
        for edition in INSTALLERS:
            if not parse_manifest(previous, cos.DOWNLOAD_HOSTS, "0", edition=edition):
                raise UpdateError(f"COS baseline lacks a valid {edition} entry.")
        old_version = Version(old["version"])
        for key, valid_type in (("model_manifest_url", str), ("model_bundle", dict)):
            if key not in old:
                raise UpdateError(f"Missing COS model routing field: {key}.")
            if not isinstance(old[key], valid_type) or not old[key]:
                raise UpdateError(f"Invalid COS baseline field: {key}.")
            payload[key] = old[key]
    except (ValueError, TypeError, KeyError) as exc:
        raise UpdateError("COS latest.json baseline is invalid.") from exc
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode()
    if old_version >= Version(APP_VERSION) and not (allow_identical and previous == data):
        raise UpdateError("COS already advertises this version or a newer one.")
    for edition in INSTALLERS:
        if not parse_manifest(data, cos.DOWNLOAD_HOSTS, "0", edition=edition):
            raise UpdateError(f"Invalid {edition} update entry.")
    return data


def evidence_for(release_id, assets, baseline_digest):
    return {"release_id": release_id, "asset_ids": {a["name"]: a["id"] for a in assets},
            "baseline_sha256": baseline_digest}


def published_assets(manifest, notes, release_id):
    verify_tag(must_exist=True)
    path = f"repos/{REPO}/releases/{release_id}"
    release = api(path)
    if (release["draft"] or not release["prerelease"] or release["tag_name"] != TAG
            or release["target_commitish"] != SOURCE or (release.get("body") or "").strip() != notes):
        raise UpdateError("Published GitHub release did not verify.")
    assets = api(f"{path}/assets")
    verify_pair(assets, manifest)
    return assets


def promote_manifest(client, previous, payload):
    if cos._read_remote_manifest(client) != previous:
        raise UpdateError("COS latest.json changed before promotion.")
    if previous != payload:
        client.put_object(Bucket=cos.BUCKET, Key="latest.json", Body=payload, EnableMD5=True,
                          ContentType="application/json; charset=utf-8", CacheControl=cos.MANIFEST_CACHE)
    if cos._read_remote_manifest(client) != payload:
        raise UpdateError("COS final read-back failed.")
    print("Both 0.8.0 channels verified.")


def verify_cos_pair(client, manifest, folder):
    for edition, entry in (("gpu", manifest), ("cpu", manifest["editions"]["cpu"])):
        name = INSTALLERS[edition]
        size, digest, crc = upload.fingerprint(folder / name)
        if (size, digest) != (entry["size"], entry["sha256"]):
            raise UpdateError(f"{edition}: local installer differs from its release lock.")
        key = f"releases/{APP_VERSION}/{name}"
        headers = upload._retry(lambda: cos._head_existing(client, key), f"HEAD {key}")
        if headers is None:
            raise UpdateError(f"Staged COS object missing: {key}.")
        upload._verify_head(headers, size, digest, crc, key)

        def public_head():
            url = entry["download_url"]
            with urlopen(Request(url, method="HEAD"), timeout=20) as response:
                if response.status != 200 or response.geturl() != url:
                    raise UpdateError(f"Public HTTPS verification failed: {key}.")
                upload._verify_head(response.headers, size, digest, crc, key)

        upload._retry(public_head, f"Public HEAD {key}")


def resume(manifest, notes, evidence, folder):
    release_id = evidence["release_id"]
    if release_id != 482863682:
        raise UpdateError("Unexpected recovery release ID.")
    assets = published_assets(manifest, notes, release_id)
    if evidence_for(release_id, assets, evidence["baseline_sha256"]) != evidence:
        raise UpdateError("Published release asset IDs differ from the original attempt.")
    download_pair(assets, folder, manifest)
    client = cos._make_client()
    upload.require_unversioned(client)
    previous = cos._read_remote_manifest(client)
    payload = manifest_payload(manifest, previous, allow_identical=True)
    if previous != payload and sha256(previous).hexdigest() != evidence["baseline_sha256"]:
        raise UpdateError("COS latest.json differs from the original baseline.")
    verify_cos_pair(client, manifest, folder)
    checked = published_assets(manifest, notes, release_id)
    if evidence_for(release_id, checked, evidence["baseline_sha256"]) != evidence:
        raise UpdateError("Published release changed while verifying COS.")
    public_downloads(checked)
    promote_manifest(client, previous, payload)


class LimitedParts(requests.adapters.HTTPAdapter):
    """Charge every attempted accelerated part before transmission, including retries."""

    def __init__(self):
        super().__init__(max_retries=0)
        self.lock = Lock()
        self.remaining = 2_400_000_000
        self.requests_left = 320

    def send(self, request, **kwargs):
        parsed = urlsplit(request.url)
        length = int(request.headers.get("Content-Length", "0"))
        if (parsed.scheme != "https" or parsed.hostname != f"{cos.BUCKET}.cos.accelerate.myqcloud.com"
                or request.method != "PUT" or not 0 < length <= upload.PART_BYTES):
            raise UpdateError("Unexpected accelerated request.")
        with self.lock:
            if length > self.remaining or not self.requests_left:
                raise UpdateError("Accelerated upload budget exhausted.")
            self.remaining -= length
            self.requests_left -= 1
        return super().send(request, **kwargs)


def limited_client():
    from qcloud_cos import CosS3Client
    # Use the pinned SDK's session hook so its own retries also count.
    config = cos._make_client(endpoint="cos.accelerate.myqcloud.com", timeout=300, retry=1)._conf
    session = requests.Session()
    adapter = LimitedParts()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return CosS3Client(config, retry=1, session=session)


def public_downloads(assets):
    for asset in assets:
        url = f"https://github.com/{REPO}/releases/download/{TAG}/{asset['name']}"
        if asset.get("browser_download_url") != url:
            raise UpdateError("Unexpected public GitHub URL.")

        def probe():
            with requests.head(url, allow_redirects=True, timeout=30) as response:
                if (response.status_code != 200 or not response.url.startswith("https://")
                        or response.headers.get("Content-Length") != str(asset["size"])):
                    raise UpdateError("Public GitHub installer is unavailable.")

        upload._retry(probe, "Public GitHub HEAD")


def publish(manifest, notes, release_id, assets, folder):
    client = cos._make_client()
    upload.require_unversioned(client)
    previous = cos._read_remote_manifest(client)
    if not previous or sha256(previous).hexdigest() != BASELINE:
        raise UpdateError("COS baseline changed since the preflight check.")
    payload = manifest_payload(manifest, previous)
    cos._probe_public_model(cos._channel())
    part_client = limited_client()
    for edition, entry in (("gpu", manifest), ("cpu", manifest["editions"]["cpu"])):
        _stage_installer(client, part_client, folder / INSTALLERS[edition], entry)
    verify_cos_pair(client, manifest, folder)
    verify_tag()
    checked_id, checked_assets = draft_assets(manifest, notes)
    # GitHub's mutable download counters may change during verification.
    if checked_id != release_id or {a["id"] for a in checked_assets} != {a["id"] for a in assets}:
        raise UpdateError("Draft changed while staging COS objects.")
    if cos._read_remote_manifest(client) != previous:
        raise UpdateError("COS latest.json changed during staging.")
    evidence = evidence_for(release_id, assets, sha256(previous).hexdigest())
    print("Recovery evidence: " + json.dumps(evidence), flush=True)
    path = f"repos/{REPO}/releases/{release_id}"
    api(path, "--method", "PATCH", "-F", "draft=false", "-F", "prerelease=true")
    checked = published_assets(manifest, notes, release_id)
    if evidence_for(release_id, checked, evidence["baseline_sha256"]) != evidence:
        raise UpdateError("Published asset IDs differ from the reviewed draft.")
    public_downloads(checked)
    promote_manifest(client, previous, payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--resume", help="Recovery evidence JSON from the original publish logs")
    args = parser.parse_args()
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != SOURCE:
        raise UpdateError("Source checkout differs from the 0.8.0 lock.")
    if subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip() != "02070cb2c0698c2b40927b6f6b1a8087e808bd71":
        raise UpdateError("Unexpected source tree.")
    notes = args.notes.read_bytes().decode("utf-8").removesuffix("\n")
    manifest = manifest_for(notes)
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        if args.resume is not None:
            evidence = json.loads(args.resume)
            if (not isinstance(evidence, dict) or type(evidence.get("release_id")) is not int
                    or evidence["release_id"] <= 0
                    or not re.fullmatch("[0-9a-f]{64}", str(evidence.get("baseline_sha256", "")))):
                raise UpdateError("Invalid recovery evidence.")
            resume(manifest, notes, evidence, folder)
            return
        verify_tag()
        release_id, assets = draft_assets(manifest, notes)
        download_pair(assets, folder, manifest)
        if args.publish:
            publish(manifest, notes, release_id, assets, folder)
        else:
            print("Draft target and both downloaded installer digests verified.")


if __name__ == "__main__":
    main()
