# -*- coding: utf-8 -*-
"""Unit tests for stage-2 model import + runtime registry (M0)."""
import base64
import csv
import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from sash import ui_models as um

ROOT = Path(__file__).resolve().parents[2]
IMPORT_TOOL = ROOT / "tools" / "import_bettergi_models.py"
REAL_MODELS_DIR = ROOT / "server" / "sash" / "ui_assets" / "models" / "bettergi"


def _load_import_tool():
    spec = importlib.util.spec_from_file_location("import_bettergi_models_under_test", IMPORT_TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _b64(values) -> str:
    return base64.b64encode(np.asarray(values, dtype="<f4").tobytes()).decode("ascii")


def _make_release(root: Path, *, include_optional: bool = True) -> Path:
    """Create a synthetic BetterGI release tree (fake ONNX bytes, valid CSVs)."""
    model = root / "Assets" / "Model"
    item_dir = model / "ItemV2"
    item_dir.mkdir(parents=True)
    (item_dir / "item.onnx").write_bytes(b"not-a-real-onnx")
    with (item_dir / "item.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "variant_id", "item_class_id", "item_name", "quality_level", "page", "sort_order", "embedding",
        ])
        writer.writerow(["food:1:normal", "food:1:normal", "苹果", "0", "食物", "1", _b64([0.1, 0.2, 0.3, 0.4])])
        writer.writerow(["mat:2:normal", "mat:2:normal", "铁块", "0", "材料", "2", _b64([0.5, 0.6, 0.7, 0.8])])
    if include_optional:
        grid_dir = model / "Item"
        grid_dir.mkdir(parents=True)
        (grid_dir / "gridIcon.onnx").write_bytes(b"not-a-real-grid-onnx")
        with (grid_dir / "items.csv").open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["标注名称", "特征向量"])
            writer.writerow(["铁块", _b64([0.1, 0.2])])
            writer.writerow(["苹果", _b64([0.3, 0.4])])
        avatar_dir = model / "AvatarGridIcon"
        avatar_dir.mkdir(parents=True)
        (avatar_dir / "avatar.onnx").write_bytes(b"not-a-real-avatar-onnx")
        with (avatar_dir / "avatar.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["character_name", "element_type", "rarity", "embedding"])
            writer.writerow(["神里绫华", "冰", "5", _b64([0.2, 0.4, 0.6])])
    return root


class ModelRegistryTests(unittest.TestCase):
    def setUp(self):
        um.reset_cache()

    def tearDown(self):
        um.reset_cache()

    def test_summary_missing_models_dir_is_graceful(self):
        with tempfile.TemporaryDirectory() as td:
            summary = um.models_summary(td)
            self.assertFalse(summary["available"])
            self.assertFalse(summary["loaded"])
            self.assertEqual(summary["recognizers"], {})
            self.assertTrue(summary["errors"])
            self.assertIn("tools/import_bettergi_models.py", summary["errors"][0])

    def test_summary_respects_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {um.MODELS_DIR_ENV: td}):
                summary = um.models_summary()
            self.assertEqual(Path(summary["dir"]), Path(td))
            self.assertFalse(summary["available"])

    def test_select_provider_fallback(self):
        self.assertEqual(um.select_provider("bogus")[:2], ("bogus", "cpu"))
        self.assertIn("unknown", um.select_provider("bogus")[2])
        self.assertEqual(um.select_provider("cuda", available=["CPUExecutionProvider"])[:2], ("cuda", "cpu"))
        self.assertIn("unavailable", um.select_provider("cuda", available=["CPUExecutionProvider"])[2])
        self.assertEqual(um.select_provider("cuda", available=["CUDAExecutionProvider"]), ("cuda", "cuda", None))
        self.assertEqual(um.select_provider(" CPU ", available=[]), ("cpu", "cpu", None))

    def test_health_reports_models_section(self):
        from sash import ui_service
        payload = ui_service.health()
        self.assertIn("models", payload)
        for key in ("available", "loaded", "dir", "recognizers", "files", "errors"):
            self.assertIn(key, payload["models"])


class ModelImportToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = _load_import_tool()

    def setUp(self):
        um.reset_cache()

    def tearDown(self):
        um.reset_cache()

    def test_import_copies_files_writes_manifest_and_checksums(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = _make_release(root / "release")
            out = root / "out"
            result = self.tool.import_models(release, out, verify=False)
            self.assertTrue(result["ok"], result["problems"])
            self.assertEqual(result["copied"], 6)
            self.assertEqual(result["missing_required"], [])
            self.assertEqual(result["missing_optional"], [])
            self.assertFalse(result["manifest"]["verified"])

            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["source"], "bettergi-release")
            self.assertEqual(manifest["recognizer_default"], "item")
            self.assertEqual(manifest["thresholds"], {"item_cosine": 0.75, "grid_distance": 10.0})
            item_onnx = out / "item.onnx"
            self.assertEqual(manifest["files"]["item.onnx"]["md5"], hashlib.md5(item_onnx.read_bytes()).hexdigest())
            self.assertEqual(
                manifest["files"]["item.onnx"]["sha256"], hashlib.sha256(item_onnx.read_bytes()).hexdigest()
            )
            self.assertEqual(manifest["files"]["item.onnx"]["size"], item_onnx.stat().st_size)

            item_ds = manifest["datasets"]["item.csv"]
            self.assertEqual(item_ds["rows"], 2)
            self.assertEqual(item_ds["dim"], 4)
            self.assertEqual(item_ds["pages"], ["材料", "食物"])
            self.assertFalse(item_ds["has_aliases"])
            self.assertEqual(manifest["datasets"]["items.csv"]["rows"], 2)
            self.assertEqual(manifest["datasets"]["items.csv"]["dim"], 2)
            self.assertEqual(manifest["datasets"]["avatar.csv"]["rows"], 1)
            self.assertEqual(manifest["datasets"]["avatar.csv"]["dim"], 3)

            report, problems = self.tool.check_models(out, verify=False)
            self.assertEqual(problems, [])
            self.assertEqual(report["summary"]["item_prototypes"], 2)
            self.assertEqual(report["summary"]["item_dim"], 4)

    def test_import_accepts_model_dir_directly_and_skips_optional(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = _make_release(root / "release", include_optional=False)
            out = root / "out"
            result = self.tool.import_models(release / "Assets" / "Model", out, verify=False)
            self.assertTrue(result["ok"], result["problems"])
            self.assertEqual(result["copied"], 2)
            self.assertEqual(result["missing_required"], [])
            self.assertEqual(len(result["missing_optional"]), 4)
            self.assertNotIn("gridIcon.onnx", result["manifest"]["files"])

    def test_import_missing_required_reports_actionable_hint(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = root / "release"
            (release / "Assets" / "Model" / "ItemV2").mkdir(parents=True)
            out = root / "out"
            result = self.tool.import_models(release, out, verify=False)
            self.assertFalse(result["ok"])
            self.assertEqual(len(result["missing_required"]), 2)
            self.assertTrue(any("item.onnx" in entry for entry in result["missing_required"]))

    def test_import_rejects_non_release_directory(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(SystemExit) as ctx:
                self.tool.import_models(Path(td), Path(td) / "out", verify=False)
            self.assertIn("Assets/Model not found", str(ctx.exception))

    def test_bad_csv_column_fails_import(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = root / "release"
            item_dir = release / "Assets" / "Model" / "ItemV2"
            item_dir.mkdir(parents=True)
            (item_dir / "item.onnx").write_bytes(b"fake")
            with (item_dir / "item.csv").open("w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["item_name", "page"])
                writer.writerow(["苹果", "食物"])
            result = self.tool.import_models(release, root / "out", verify=False)
            self.assertFalse(result["ok"])
            self.assertTrue(any("missing column" in p and "embedding" in p for p in result["problems"]), result["problems"])

    def test_fake_onnx_degrades_in_registry_and_fails_verify(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = _make_release(root / "release")
            out = root / "out"
            self.tool.import_models(release, out, verify=False)

            summary = um.models_summary(out, force=True)
            self.assertTrue(summary["available"])
            self.assertFalse(summary["loaded"])
            self.assertTrue(any("load_failed: item.onnx" in err for err in summary["errors"]), summary["errors"])
            self.assertEqual(summary["recognizers"]["item"]["prototypes"], 2)
            self.assertEqual(summary["recognizers"]["item"]["dim"], 4)
            self.assertFalse(summary["recognizers"]["item"]["loaded"])
            self.assertTrue(summary["files"]["item.onnx"]["md5_ok"])

            _report, problems = self.tool.check_models(out, verify=True)
            self.assertTrue(any("item.onnx" in p and "failed to load onnx" in p for p in problems), problems)

    def test_checksum_mismatch_detected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            release = _make_release(root / "release")
            out = root / "out"
            self.tool.import_models(release, out, verify=False)
            (out / "item.csv").write_bytes(b"tampered")
            _report, problems = self.tool.check_models(out, verify=False)
            self.assertTrue(any("item.csv" in p and "mismatch" in p for p in problems), problems)
            summary = um.models_summary(out, force=True)
            self.assertTrue(any("md5_mismatch: item.csv" in err for err in summary["errors"]), summary["errors"])

    @unittest.skipUnless(
        (REAL_MODELS_DIR / "manifest.json").is_file(), "real BetterGI models not imported locally"
    )
    def test_real_models_if_imported(self):
        _report, problems = self.tool.check_models(REAL_MODELS_DIR, verify=True)
        self.assertEqual(problems, [])
        summary = um.models_summary(REAL_MODELS_DIR, force=True)
        self.assertTrue(summary["available"], summary["errors"])
        self.assertTrue(summary["loaded"], summary["errors"])
        self.assertEqual(summary["provider"], "cpu")
        self.assertEqual(summary["recognizer_default"], "item")
        self.assertGreater(summary["recognizers"]["item"]["prototypes"], 1000)
        self.assertEqual(summary["recognizers"]["item"]["dim"], 256)
        self.assertGreater(summary["recognizers"]["grid"]["prototypes"], 100)
        self.assertEqual(summary["recognizers"]["grid"]["dim"], 64)
        self.assertGreater(summary["recognizers"]["avatar"]["prototypes"], 10)
        self.assertEqual(summary["recognizers"]["avatar"]["dim"], 256)
        for name, entry in summary["files"].items():
            self.assertTrue(entry["exists"], name)
            self.assertTrue(entry["md5_ok"], name)


if __name__ == "__main__":
    unittest.main()
