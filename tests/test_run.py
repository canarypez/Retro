import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import retro
import retro_run as live


class Runtime(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.source = root/"payload.bin"
        self.source.write_bytes(bytes(range(256))*5000)
        self.left, self.right = root/"left", root/"right"
        self.checkpoint = root/"job.json"

    def execute(self, **options):
        return live.run(self.source,self.left,self.right,self.checkpoint,**options)

    def test_observation_and_resume(self):
        self.assertEqual(self.execute(steps=1)["state"], "left")
        first = self.left/self.source.name
        stamp = first.stat().st_mtime_ns
        self.assertEqual(self.execute(energy=1)["status"],"degraded")
        self.assertEqual(self.execute(energy=5)["status"],"complete")
        self.assertEqual(first.stat().st_mtime_ns,stamp)
        self.assertEqual((self.right/self.source.name).read_bytes(),self.source.read_bytes())
        self.assertEqual(self.execute()["tick"],2)
        self.assertGreater(json.loads(self.checkpoint.read_text())["events"][0]["balances"]["energy"],6)

    def test_interrupt_after_publish(self):
        original = live.publish
        def interrupt(*args):
            original(*args)
            raise KeyboardInterrupt
        with patch.object(live,"publish",interrupt), self.assertRaises(KeyboardInterrupt):
            self.execute()
        self.assertEqual(self.execute()["tick"],2)
        self.assertEqual(json.loads(self.checkpoint.read_text())["events"][0]["result"],"reused")

    def test_failure_and_retry(self):
        with patch.object(live,"publish",side_effect=OSError("offline")):
            self.assertEqual(self.execute(steps=1,energy=16)["state"],"empty")
        self.assertEqual(self.execute()["status"],"complete")

    def test_conflict_and_source_change(self):
        self.left.mkdir()
        target = self.left/self.source.name
        target.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError,"conflicts"):
            self.execute()
        self.assertEqual(target.read_bytes(),b"original")
        self.source.write_bytes(b"new")
        with self.assertRaisesRegex(ValueError,"snapshot"):
            self.execute()

    def test_absolute_window(self):
        model = retro.parse("start a\nhorizon 3 by\nwant b\nrule go a -> b weight 1\nwindow go 1 1")
        self.assertEqual(live.replan(model,"a",1,{})[0],"go")
        self.assertIsNone(live.replan(model,"a",2,{})[0])
