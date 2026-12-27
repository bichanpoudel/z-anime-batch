import os
import sys
import tempfile
import threading
import unittest

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]

import zanime_batch as core
from fake_comfyui import Server


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, text, encoding="utf-8"):
        path = os.path.join(self.dir, "p.txt")
        with open(path, "w", encoding=encoding) as f:
            f.write(text)
        return path

    def test_simple_file(self):
        items, mode, _ = core.parse_prompt_file(self.write("# note\na red kite\n\na blue boat\n", "utf-16"))
        self.assertEqual((mode, [i["prompt"] for i in items]), ("simple", ["a red kite", "a blue boat"]))

    def test_script_file(self):
        items, mode, empty = core.parse_prompt_file(self.write(
            "IMAGE 7 | 00:01 | kite\nSRT text: hi\nPrompt: a red kite\nin the wind\n\nIMAGE 8\nIMAGE 7\nPrompt: again\n"))
        self.assertEqual((mode, empty), ("script", [8]))
        self.assertEqual(items[0]["prompt"], "a red kite in the wind")
        self.assertEqual(core.make_names_unique(items), [7])
        self.assertEqual([i["label"] for i in items], ["7", "7b"])

    def test_sheet_words(self):
        sheet = {"entries": [{"trigger": "mira", "text": "a girl."}, {"trigger": "mira_baker", "text": "a baker"}]}
        self.assertEqual(core.apply_sheet("Mira_Baker meets mira, not miranda", sheet), "a baker meets a girl, not miranda")

    def test_pictures_stay_in_the_sheets_folder(self):
        self.assertTrue(core.ref_path("Story - pictures/a.png"))
        for bad in ("../x.png", "..\\..\\x.png", os.path.abspath(os.sep + "x.png"), ""):
            self.assertIsNone(core.ref_path(bad), bad)


class Batch(Files):
    def setUp(self):
        super().setUp()
        self.server = Server()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:{}".format(self.server.server_port)
        self.s = dict(core.default_settings(), servers=[self.url], retries=1, rest_every_min=0)

    def run_batch(self, *prompts, **kw):
        jobs = [{"label": str(i), "prompt": p} for i, p in enumerate(prompts, 1)]
        self.events = []
        return core.run_batch(self.url, jobs, self.s, self.dir, lambda *e: self.events.append(e), **kw)

    def test_makes_images_and_retries(self):
        self.server.fail_once.add("boat")
        self.assertEqual(self.run_batch("a red kite", "a blue boat"), (2, [], False))
        self.assertEqual(sorted(os.listdir(self.dir)), ["1.png", "2.png"])
        self.assertEqual(len(self.server.prompts), 3)
        self.assertIn("UNETLoader", [n["class_type"] for n in self.server.prompts[0].values()])

    def test_all_in_one_model_and_versions(self):
        self.s.update(model="z-anime-distill-8step-aio-fp8.safetensors", images_per_prompt=2, hires=False)
        self.assertEqual(self.run_batch("a red kite")[0], 1)
        self.assertEqual(sorted(os.listdir(self.dir)), ["1.png", "1_v2.png"])
        self.assertEqual(self.server.prompts[0]["1"]["class_type"], "CheckpointLoaderSimple")

    def test_missing_model(self):
        self.s["model"] = "nope.safetensors"
        self.assertEqual(self.run_batch("a red kite"), (0, ["1"], False))
        self.assertEqual(self.events[0][0], "fatal")

    def test_stop(self):
        self.assertEqual(self.run_batch("a", "b", should_stop=lambda: True), (0, ["1", "2"], True))


if __name__ == "__main__":
    unittest.main()
