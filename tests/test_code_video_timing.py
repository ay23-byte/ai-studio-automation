import unittest
from src.code_video_timing import plan_cues

def scene():
    return dict(kind="text",title="Narration",labels=["Physics"],values=[1],seconds=2)

class CueTimingTests(unittest.TestCase):
    def test_absolute_quantization(self):
        scenes=[scene() for _ in range(3)]
        cues=[{"start":0,"end":1.43},{"start":1.43,"end":3.27},{"start":3.27,"end":5.1}]
        result=plan_cues(scenes,5.1,cues)
        self.assertEqual([round(s["seconds"]*24) for s in result],[34,44,44])
        self.assertEqual(sum(round(s["seconds"]*24) for s in result),round(5.1*24))
        self.assertEqual(scenes[0]["seconds"],2)
    def test_bad_cues(self):
        for cues in ([{"start":0,"end":2},{"start":2.1,"end":4}],
                     [{"start":0,"end":2},{"start":1.9,"end":4}],
                     [{"start":0,"end":.5},{"start":.5,"end":4}],
                     [{"start":0,"end":2},{"start":2,"end":3.9}],
                     [{"start":0,"end":float("nan")},{"start":2,"end":4}]):
            with self.subTest(cues=cues), self.assertRaises(ValueError):
                plan_cues([scene(),scene()],4,cues)
