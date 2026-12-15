import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image, ImageDraw

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/seedream_wechat_pack.py"


class OfflineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "list.json"
        self.plan.write_text(json.dumps([{"title": "你好", "prompt": "点头"}]), encoding="utf-8")

    def cli(self, *args, fail=False):
        proc = subprocess.run([sys.executable, "-B", SCRIPT, "--prompt-file", self.plan,
                               "--project-dir", "project", *args],
                              cwd=self.root, text=True, capture_output=True)
        self.assertEqual(proc.returncode != 0, fail, proc.stderr)
        return proc.stdout

    def test_default_and_missing_files(self):
        report = json.loads(self.cli())
        self.assertEqual(report["missing"], ["01_你好.png"])
        self.assertTrue(report["dry_run"])
        self.assertFalse((self.root / "project").exists())
        self.cli("--skip-generate", fail=True)
        self.assertFalse(list(self.root.rglob("*.zip")))

    def test_invalid_or_duplicate_ids(self):
        for values in [["../1"], ["1", "01"]]:
            self.plan.write_text(json.dumps([{"id": value, "prompt": "hi"} for value in values]))
            self.cli("--dry-run", fail=True)

    def test_offline_zip_cannot_overwrite_or_pick_up_stale_files(self):
        source = self.root / "01_你好.png"
        pic = Image.new("RGBA", (150, 130))
        ImageDraw.Draw(pic).rectangle((20, 20, 105, 105), fill="orange")
        pic.save(source)
        pic.save(self.root / "old.png")
        args = ["--skip-generate", "--raw-dir", ".", "--transparent-mode", "remove"]
        self.cli(*args)
        archive = next(self.root.rglob("*.zip"))
        old = archive.read_bytes()
        with ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            self.assertFalse(any("old" in f for f in z.namelist()))
            self.assertTrue(any("配图待审" in f for f in z.namelist()))
        self.cli(*args, fail=True)
        self.assertEqual(old, archive.read_bytes())

    def test_supplied_art_is_checked(self):
        pic = Image.new("RGB", (240, 240), "#00ff00")
        ImageDraw.Draw(pic).ellipse((20, 20, 200, 200), fill="white")
        pic.save(self.root / "01_你好.png")
        sizes = [("banner_750x400", (750, 400)), ("reward_guide_750x560", (750, 560)),
                 ("reward_thanks_750x750", (750, 750)), ("cover_240", (240, 240)), ("icon_50", (50, 50))]
        for name, size in sizes:
            image = Image.new("RGBA", size, "blue" if size[0] == 750 else (0, 0, 0, 0))
            ImageDraw.Draw(image).ellipse((5, 5, 40, 40), fill="red")
            image.save(self.root / (name + ".png"))
        self.cli("--skip-generate", "--raw-dir", ".", "--art-dir", ".", "--transparent-mode", "remove")
        summary = json.loads(next(self.root.rglob("summary.json")).read_text(encoding="utf-8"))
        self.assertEqual(summary["listing"], "provided")
        self.assertEqual(len(summary["assets"]), 5)
        self.assertEqual(Path(summary["assets"]["icon"]).read_bytes(), (self.root / "icon_50.png").read_bytes())
