import unittest
from src.code_video_remotion import composition_props

class RemotionTests(unittest.TestCase):
    def test_props(self):
        scene=dict(kind="text",title="विज्ञान",labels=["Physics"],values=[1],seconds=2)
        self.assertEqual(composition_props(scene, True), {"scene":scene,"vertical":True})
        for changes in ({"kind":"wave"},{"seconds":float("nan")},{"extra":"code"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                composition_props({**scene,**changes})
