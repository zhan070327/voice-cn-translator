import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location("sf090_publish", Path(__file__).with_name("publish.py"))
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)
NOTE = "reviewed notes"


@pytest.fixture
def manifest(monkeypatch):
    monkeypatch.setattr(publisher, "GPU", (publisher.GPU_RUN, publisher.GPU_ARTIFACT, 1_650_000_000, "a" * 64))
    return publisher.manifest_for(NOTE)


def test_unfilled_gpu_lock_blocks(monkeypatch):
    monkeypatch.setattr(publisher, "GPU", (publisher.GPU_RUN, None, None, None))
    with pytest.raises(publisher.UpdateError, match="GPU|gpu"):
        publisher.manifest_for(NOTE)


@pytest.mark.parametrize("kind,sha", [("commit", "f" * 40), ("tag", publisher.SOURCE)])
def test_rejects_wrong_tag(monkeypatch, kind, sha):
    monkeypatch.setattr(publisher, "api", lambda *_: [
        {"ref": "refs/tags/v0.9.0", "object": {"type": kind, "sha": sha}}
    ])
    with pytest.raises(publisher.UpdateError, match="tag"):
        publisher.verify_tag()


def test_missing_tag_is_only_allowed_before_publish(monkeypatch):
    monkeypatch.setattr(publisher, "api", lambda *_: [])
    publisher.verify_tag()
    with pytest.raises(publisher.UpdateError, match="tag"):
        publisher.verify_tag(must_exist=True)


@pytest.mark.parametrize("change", [{"target_commitish": "main"}, {"draft": False}, {"body": "different"}])
def test_rejects_wrong_draft(monkeypatch, manifest, change):
    release = {"id": 490060952, "draft": True, "prerelease": True, "target_commitish": publisher.SOURCE, "body": NOTE}
    monkeypatch.setattr(publisher, "_find_github_release", lambda *_: {**release, **change})
    with pytest.raises(publisher.UpdateError, match="draft"):
        publisher.draft_assets(manifest, NOTE)


def assets_for(manifest):
    return [
        {"name": publisher.INSTALLERS[edition], "size": entry["size"],
         "digest": f"sha256:{entry['sha256']}", "state": "uploaded", "id": index}
        for index, (edition, entry) in enumerate((("gpu", manifest), ("cpu", manifest["editions"]["cpu"])), 1)
    ]


def test_rejects_missing_and_mismatched_asset(manifest):
    assets = assets_for(manifest)
    with pytest.raises(publisher.UpdateError, match="exactly"):
        publisher.verify_pair(assets[:1], manifest)
    assets[0]["digest"] = "sha256:" + "b" * 64
    with pytest.raises(publisher.UpdateError, match="not verified"):
        publisher.verify_pair(assets, manifest)


def test_downloaded_exe_digest_is_independent(tmp_path, monkeypatch):
    name = publisher.INSTALLERS["gpu"]
    data = b"MZfixture"
    manifest = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "editions": {"cpu": {}}}
    body = [data]

    def stream(*_, stdout, **__):
        stdout.write(body[0])

    monkeypatch.setattr(publisher.subprocess, "run", stream)
    publisher.download_pair([{"id": 1, "name": name}], tmp_path, manifest)
    body[0] = b"MZ" + b"x" * (len(data) - 2)
    with pytest.raises(publisher.UpdateError, match="downloaded bytes"):
        publisher.download_pair([{"id": 1, "name": name}], tmp_path, manifest)


def valid_baseline(manifest):
    old = json.loads(json.dumps(manifest))
    old["version"] = old["editions"]["cpu"]["version"] = "0.6.3"
    old.update(model_manifest_url="https://example.invalid/models.json", model_bundle={"fixture": True})
    return old


@pytest.mark.parametrize("invalid", [None, b"", b"not JSON", b"[]", b'{"version":"0.6.3"}'])
def test_rejects_missing_or_invalid_cos_baseline(manifest, invalid):
    with pytest.raises(publisher.UpdateError):
        publisher.manifest_payload(manifest, invalid)


def test_preserves_model_routing(manifest):
    old = valid_baseline(manifest)
    old.update(model_manifest_url="https://example.invalid/models.json", model_bundle={"fixture": True})
    payload = json.loads(publisher.manifest_payload(manifest, json.dumps(old).encode()))
    assert all(payload[key] == old[key] for key in ("model_bundle", "model_manifest_url"))


@pytest.mark.parametrize("failure", ["baseline", "objects", "race", "post-tag", "public", None])
def test_manifest_write_waits_for_checks(monkeypatch, manifest, tmp_path, failure):
    client = Mock()
    monkeypatch.setattr(publisher, "limited_client", Mock())
    monkeypatch.setattr(publisher, "public_downloads", Mock())
    stage = Mock()
    monkeypatch.setattr(publisher, "verify_cos_pair", Mock())
    release = {"draft": False, "prerelease": True, "tag_name": publisher.TAG,
               "target_commitish": publisher.SOURCE, "body": NOTE}
    assets = assets_for(manifest)
    previous = json.dumps(valid_baseline(manifest)).encode()
    monkeypatch.setattr(publisher, "BASELINE", hashlib.sha256(previous).hexdigest())
    payload = publisher.manifest_payload(manifest, previous)

    def tag(*, must_exist=False):
        if must_exist and failure == "post-tag":
            raise publisher.UpdateError("wrong published tag")

    if failure == "public":
        publisher.public_downloads.side_effect = publisher.UpdateError("unavailable")
    if failure == "baseline":
        monkeypatch.setattr(publisher, "BASELINE", "0" * 64)
    if failure == "objects":
        publisher.verify_cos_pair.side_effect = publisher.UpdateError("bad COS object")
    reads = [previous, previous if failure != "race" else b"changed", previous, payload]
    monkeypatch.setattr(publisher, "verify_tag", tag)
    monkeypatch.setattr(publisher, "draft_assets", lambda *_: (1, assets))
    gh = Mock(side_effect=lambda path, *args: assets if path.endswith("/assets") else release)
    monkeypatch.setattr(publisher, "api", gh)
    monkeypatch.setattr(publisher, "_stage_installer", stage)
    monkeypatch.setattr(publisher.cos, "_make_client", lambda **_: client)
    monkeypatch.setattr(publisher.cos, "_read_remote_manifest", lambda _: reads.pop(0))
    monkeypatch.setattr(publisher.cos, "_probe_public_model", Mock())
    monkeypatch.setattr(publisher.upload, "require_unversioned", Mock())
    if failure:
        with pytest.raises(publisher.UpdateError):
            publisher.publish(manifest, NOTE, 1, assets, tmp_path)
        client.put_object.assert_not_called()
        assert gh.call_count == {"post-tag": 1, "public": 3}.get(failure, 0)
    else:
        publisher.publish(manifest, NOTE, 1, assets, tmp_path)
        assert client.put_object.call_args.kwargs["Body"] == payload
        assert client.put_object.call_args.kwargs["Key"] == "latest.json"
    assert stage.call_count == (0 if failure == "baseline" else 2)


@pytest.mark.parametrize("scenario", ["same", "baseline", "changed", "ids", "objects"])
def test_resume_can_only_promote_canonical_manifest(monkeypatch, manifest, tmp_path, scenario):
    baseline = json.dumps(valid_baseline(manifest)).encode()
    target = publisher.manifest_payload(manifest, baseline)
    assets = assets_for(manifest)
    evidence = publisher.evidence_for(490060952, assets, hashlib.sha256(baseline).hexdigest())
    if scenario == "ids":
        assets[0]["id"] += 1
    if scenario == "changed":
        baseline += b" "
    live = [target if scenario == "same" else baseline]
    client = Mock()
    monkeypatch.setattr(publisher, "limited_client", Mock())
    monkeypatch.setattr(publisher, "public_downloads", Mock())
    client.put_object.side_effect = lambda **values: live.__setitem__(0, values["Body"])
    forbidden = Mock(side_effect=AssertionError("resume attempted staging or GitHub mutation"))
    monkeypatch.setattr(publisher, "api", forbidden)
    monkeypatch.setattr(publisher, "_stage_installer", forbidden)
    monkeypatch.setattr(publisher, "published_assets", lambda *_: assets)
    monkeypatch.setattr(publisher, "download_pair", Mock())
    monkeypatch.setattr(publisher.cos, "_make_client", lambda: client)
    monkeypatch.setattr(publisher.upload, "require_unversioned", Mock())
    monkeypatch.setattr(publisher.cos, "_read_remote_manifest", lambda _: live[0])
    verify_objects = Mock(side_effect=publisher.UpdateError("missing COS object") if scenario == "objects" else None)
    monkeypatch.setattr(publisher, "verify_cos_pair", verify_objects)
    if scenario in ("same", "baseline"):
        publisher.resume(manifest, NOTE, evidence, tmp_path)
        assert live[0] == target
        assert client.put_object.call_count == (scenario == "baseline")
    else:
        with pytest.raises(publisher.UpdateError):
            publisher.resume(manifest, NOTE, evidence, tmp_path)
        client.put_object.assert_not_called()
    forbidden.assert_not_called()

@pytest.mark.parametrize("missing", ["model_bundle", "model_manifest_url"])
def test_missing_model_fields_block(manifest, missing):
    old = valid_baseline(manifest)
    del old[missing]
    with pytest.raises(publisher.UpdateError):
        publisher.manifest_payload(manifest, json.dumps(old).encode())


def test_unknown_build_provenance_blocks(monkeypatch):
    monkeypatch.setattr(publisher, "CPU", (publisher.CPU_RUN, "a" * 64, *publisher.CPU[2:]))
    with pytest.raises(publisher.UpdateError):
        publisher.manifest_for(NOTE)

def test_limit_blocks_before_retry(monkeypatch):
    adapter = publisher.LimitedParts()
    req = publisher.requests.Request("PUT", f"https://{publisher.cos.BUCKET}.cos.accelerate.myqcloud.com/foo",
                                     data=b"abc").prepare()
    send = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(publisher.requests.adapters.HTTPAdapter, "send", send)
    adapter.remaining = 5
    with pytest.raises(TimeoutError):
        adapter.send(req)
    with pytest.raises(publisher.UpdateError):
        adapter.send(req)
    assert send.call_count == 1


def test_request_limit_blocks_before_transfer(monkeypatch):
    adapter = publisher.LimitedParts()
    adapter.requests_left = 0
    req = publisher.requests.Request("PUT", f"https://{publisher.cos.BUCKET}.cos.accelerate.myqcloud.com/foo",
                                     data=b"abc").prepare()
    with pytest.raises(publisher.UpdateError):
        adapter.send(req)

def test_reject_unexpected_part_endpoint(monkeypatch):
    req = publisher.requests.Request("PUT", f"https://{publisher.cos.BUCKET}.cos.ap-guangzhou.myqcloud.com/foo",
                                     data=b"abc").prepare()
    send = Mock()
    monkeypatch.setattr(publisher.requests.adapters.HTTPAdapter, "send", send)
    with pytest.raises(publisher.UpdateError):
        publisher.LimitedParts().send(req)
    send.assert_not_called()
