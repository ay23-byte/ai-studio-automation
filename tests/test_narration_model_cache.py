"""Regression coverage for the real HTTP 429 and pinned shared-model cache."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.narration_model_cache import (
    QWEN_MODEL, QWEN_REVISION, QWEN_FILES, QWEN_SHARD_SHA256,
    retry_hub, provision_qwen, verify_qwen_snapshot,
)


class HubFailure(RuntimeError):
    def __init__(self, status, headers=None):
        self.response = SimpleNamespace(status_code=status, headers=headers or {})


class ModelCacheTests(unittest.TestCase):
    def test_actual_hub_429_respects_retry_after_and_reset(self):
        operation=Mock(side_effect=[HubFailure(429,{"Retry-After":"125"}),
                                    HubFailure(429,{"RateLimit":'"api";r=0;t=87'}),
                                    "/verified"])
        sleep=Mock()
        self.assertEqual(retry_hub(operation,sleep=sleep),"/verified")
        self.assertEqual([c.args[0] for c in sleep.call_args_list],[125,87])
        self.assertEqual(operation.call_count,3)

    def test_unauthorized_missing_and_large_reset_fail_closed(self):
        for status in (401,403,404):
            operation=Mock(side_effect=HubFailure(status))
            sleep=Mock()
            with self.assertRaises(HubFailure):
                retry_hub(operation,sleep=sleep)
            sleep.assert_not_called()
            self.assertEqual(operation.call_count,1)
        sleep=Mock()
        operation=Mock(side_effect=HubFailure(429,{"Retry-After":"1000"}))
        with self.assertRaisesRegex(RuntimeError,"wait budget"):
            retry_hub(operation,sleep=sleep)
        sleep.assert_not_called()

    def test_wrapped_transient_failure_is_retried_but_not_unknown_errors(self):
        error=RuntimeError("hub wrapper")
        error.__cause__=HubFailure(503)
        operation=Mock(side_effect=[error,"ok"])
        sleep=Mock()
        self.assertEqual(retry_hub(operation,sleep=sleep),"ok")
        sleep.assert_called_once_with(30)
        operation=Mock(side_effect=ValueError("bad weights"))
        with self.assertRaises(ValueError):
            retry_hub(operation,sleep=Mock())
        self.assertEqual(operation.call_count,1)

    def test_cache_fetches_fixed_files_once_without_tree_api_and_then_offline(self):
        errors=ModuleType("huggingface_hub.errors")
        errors.LocalEntryNotFoundError=type("LocalEntryNotFoundError",(Exception,),{})
        downloaded=set()
        calls=[]
        def download(**kw):
            calls.append(kw)
            f=kw["filename"]
            self.assertEqual(kw["repo_id"],QWEN_MODEL)
            self.assertEqual(kw["revision"],QWEN_REVISION)
            if kw["local_files_only"] and f not in downloaded:
                raise errors.LocalEntryNotFoundError()
            downloaded.add(f)
            return f"/cache/snapshots/{QWEN_REVISION}/{f}"
        verify=Mock(return_value="/pinned")
        with patch.dict(sys.modules,{"huggingface_hub.errors":errors}):
            self.assertEqual(provision_qwen(download=download,verify=verify,
                                             retry=lambda fn:fn()),"/pinned")
            self.assertEqual(len(calls),2*len(QWEN_FILES))
            self.assertEqual(downloaded,set(QWEN_FILES))
            calls.clear()
            self.assertEqual(provision_qwen(offline=True,download=download,verify=verify),"/pinned")
            self.assertEqual(len(calls),len(QWEN_FILES))
            self.assertTrue(all(c["local_files_only"] for c in calls))
            downloaded.remove(QWEN_FILES[-1])
            with self.assertRaisesRegex(RuntimeError,"cache is incomplete"):
                provision_qwen(offline=True,download=download,verify=verify)
            self.assertTrue(all(c["local_files_only"] for c in calls))

    def test_incomplete_metadata_only_restore_fetches_missing_shards_and_verifies_bytes(self):
        errors=ModuleType("huggingface_hub.errors")
        errors.LocalEntryNotFoundError=type("LocalEntryNotFoundError",(Exception,),{})
        with tempfile.TemporaryDirectory() as temp, patch.dict(sys.modules, {"huggingface_hub.errors":errors}):
            cache=Path(temp)
            root=cache/"snapshots"/QWEN_REVISION
            root.mkdir(parents=True)
            blobs=cache/"blobs"
            blobs.mkdir()
            payloads={filename: filename.encode() for filename in QWEN_FILES}
            payloads["model.safetensors.index.json"]=json.dumps({
                "weight_map":{str(i):f for i,f in enumerate(QWEN_SHARD_SHA256)}
            }).encode()
            hashes={f:hashlib.sha256(payloads[f]).hexdigest() for f in QWEN_SHARD_SHA256}
            # Reproduce real run 50741011418: tokenizer/config bytes and
            # snapshot entries exist but both weight targets are missing.
            for filename in QWEN_FILES:
                target=blobs/filename
                (root/filename).symlink_to(target)
                if filename not in hashes:
                    target.write_bytes(payloads[filename])
            calls=[]
            def download(**kw):
                name=kw["filename"]
                path=root/name
                calls.append((name,kw["local_files_only"]))
                if kw["local_files_only"] and not path.is_file():
                    raise errors.LocalEntryNotFoundError()
                if not kw["local_files_only"]:
                    (blobs/name).write_bytes(payloads[name])
                return str(path)
            verify=lambda directory: verify_qwen_snapshot(directory,shard_hashes=hashes)
            self.assertTrue((root/next(iter(hashes))).is_symlink())
            with self.assertRaisesRegex(RuntimeError,"cache is incomplete"):
                provision_qwen(offline=True,download=download,verify=verify)
            calls.clear()
            self.assertEqual(provision_qwen(offline=False,download=download,verify=verify,
                                             retry=lambda fn:fn()),str(root.resolve()))
            self.assertEqual({f for f,local in calls if not local},set(hashes))
            calls.clear()
            self.assertEqual(provision_qwen(offline=True,download=download,verify=verify),str(root.resolve()))
            self.assertTrue(all(local for _,local in calls))

    def test_pinned_snapshot_requires_every_asset_and_real_shard_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/QWEN_REVISION
            root.mkdir()
            for filename in QWEN_FILES:
                (root/filename).write_bytes(filename.encode())
            index={"weight_map":{str(i):f for i,f in enumerate(QWEN_SHARD_SHA256)}}
            (root/"model.safetensors.index.json").write_text(json.dumps(index))
            hashes={f:hashlib.sha256((root/f).read_bytes()).hexdigest() for f in QWEN_SHARD_SHA256}
            self.assertEqual(verify_qwen_snapshot(root,shard_hashes=hashes),str(root.resolve()))
            shard=next(iter(hashes))
            (root/shard).write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError,"fingerprint mismatch"):
                verify_qwen_snapshot(root,shard_hashes=hashes)
            (root/QWEN_FILES[0]).unlink()
            with self.assertRaisesRegex(ValueError,"missing"):
                verify_qwen_snapshot(root,shard_hashes=hashes)
