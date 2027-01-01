import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import code_video_remotion
from src.code_video_sequence import _remotion_cache_identity, _scene_cache_key


class RemotionCacheTests(unittest.TestCase):
    def test_backend_and_template_identity(self):
        scene = dict(kind="text", title="Motion", labels=["Physics"], values=[1], seconds=2)
        def key(version):
            return _scene_cache_key(version, scene, vertical=False,
                                    scientific=False, svg=False, routed=True)
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            template = project / "index.jsx"
            template.write_text("template one", encoding="utf-8")
            (project / "package.json").write_text("{}", encoding="utf-8")
            with patch.object(code_video_remotion, "PROJECT", project):
                first = _remotion_cache_identity()
                self.assertNotEqual(key("base"), key("base" + first))
                self.assertEqual(first, _remotion_cache_identity())
                template.write_text("template two", encoding="utf-8")
                second = _remotion_cache_identity()
                self.assertNotEqual(first, second)
                (project / "package-lock.json").write_text("{}", encoding="utf-8")
                self.assertNotEqual(second, _remotion_cache_identity())
