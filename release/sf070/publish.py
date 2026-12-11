"""Publish the exact separately verified 0.7.0 pair from a pre-staged draft."""
import argparse
from hashlib import sha256
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from packaging.version import Version

from scripts import cos_installer_multipart as upload
from scripts import publish_cos as cos
from scripts.publish_paired_release import _find_github_release, _stage_installer, verify_github_assets
from valorant_translator.updates.domestic import parse_manifest
from valorant_translator.updates.github import INSTALLERS, UpdateError
from valorant_translator.version import APP_VERSION

REPO = "zhan070327/voice-cn-translator"
SOURCE = "4f9d5c9b480091ad2da0670566721336d1250f83"
TAG = "v0.7.0"
CPU = (48580348947, 16421418670, 234046620, "6ffb5bbf57cbff4d3ab2fdd2e8ace80f2f06f509064d3150e7fda95aaacac8df")
GPU_RUN = 48709765739
GPU = (GPU_RUN, 16487082159, 1641810980, "20e4ffb50865fd56bde6eb9522873f8d819552e4a427596727979c8a2de1ef42")


def manifest_for(notes):
    if APP_VERSION != "0.7.0" or not notes or len(notes) > 800:
        raise UpdateError("Wrong source version or release notes.")
    entries = {}
    for edition, (run, artifact, size, digest) in (("cpu", CPU), ("gpu", GPU)):
        expected_run = 48580348947 if edition == "cpu" else GPU_RUN
        if (run != expected_run or type(artifact) is not int or artifact <= 0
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
        raise UpdateError("v0.7.0 tag missing or not a lightweight ref to the locked source.")


def draft_assets(manifest, notes):
    release = _find_github_release(REPO, TAG)
    if (not release or not release["draft"] or not release["prerelease"]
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
            if key in old:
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
    print("Both 0.7.0 channels verified.")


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
    promote_manifest(client, previous, payload)


def publish(manifest, notes, release_id, assets, folder):
    client = cos._make_client()
    upload.require_unversioned(client)
    previous = cos._read_remote_manifest(client)
    payload = manifest_payload(manifest, previous)
    cos._probe_public_model(cos._channel())
    part_client = cos._make_client(endpoint="cos.accelerate.myqcloud.com", timeout=300, retry=1)
    for edition, entry in (("gpu", manifest), ("cpu", manifest["editions"]["cpu"])):
        _stage_installer(client, part_client, folder / INSTALLERS[edition], entry)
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
    promote_manifest(client, previous, payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--resume", help="Recovery evidence JSON from the original publish logs")
    args = parser.parse_args()
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != SOURCE:
        raise UpdateError("Source checkout differs from the 0.7.0 lock.")
    notes = args.notes.read_text(encoding="utf-8").strip()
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
