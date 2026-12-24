import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
import re

import mirror_spendly as mirror


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.apk = self.root / "incoming.apk"
        with zipfile.ZipFile(self.apk, "w") as z:
            z.writestr("AndroidManifest.xml", b"test manifest")
            z.writestr("classes.dex", b"test dex")
        self.meta = {"version": "5.1.2", "revision": 560, "tag": "V560",
                     "filename": "Spendly-5.1.2-V560.apk", "size": self.apk.stat().st_size,
                     "sha256": hashlib.sha256(self.apk.read_bytes()).hexdigest(),
                     "github_url": "https://github.com/Rienux1/rienux1.github.io/releases/download/V560/Spendly-5.1.2-V560.apk"}
        self.original = re.sub(r"(let release=\{version:'[^']+',rev:')[0-9]+",
                               r"\g<1>560", Path(__file__).parents[2].joinpath("index.html").read_text())
        (self.root / "index.html").write_text(self.original)

    def test_bad_digest_preserves_current_links_and_manifest(self):
        before = self.original
        self.meta["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            mirror.publish(self.root, self.apk, self.meta)
        self.assertEqual((self.root / "index.html").read_text(), before)
        self.assertFalse((self.root / "downloads/latest.json").exists())

    def test_partial_download_never_becomes_public(self):
        self.meta["size"] += 1
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            mirror.publish(self.root, self.apk, self.meta)
        self.assertFalse((self.root / "downloads").exists())

    def test_verified_download_publishes_two_different_routes(self):
        mirror.publish(self.root, self.apk, self.meta)
        html = (self.root / "index.html").read_text()
        self.assertIn('href="https://rienux1.github.io/downloads/Spendly-5.1.2-V560.apk"', html)
        self.assertIn('href="' + self.meta["github_url"] + '"', html)
        self.assertEqual(json.loads((self.root / "downloads/latest.json").read_text()), self.meta)
        self.assertEqual((self.root / "downloads" / self.meta["filename"]).read_bytes(), self.apk.read_bytes())

    def test_old_release_cannot_downgrade_current_download(self):
        self.meta["revision"] = 559
        with self.assertRaisesRegex(ValueError, "older release"):
            mirror.publish(self.root, self.apk, self.meta)
        self.assertEqual((self.root / "index.html").read_text(), self.original)

    def test_changed_markup_aborts_before_publishing(self):
        (self.root / "index.html").write_text(self.original.replace('data-download=""', 'data-obsolete=""'))
        with self.assertRaisesRegex(ValueError, "markup changed"):
            mirror.publish(self.root, self.apk, self.meta)
        self.assertFalse((self.root / "downloads/latest.json").exists())

    def test_wrong_origin_and_tag_are_rejected(self):
        asset = {"name": self.meta["filename"], "state": "uploaded", "size": 95_979_914,
                 "digest": "sha256:" + self.meta["sha256"], "browser_download_url": "https://example.com/app.apk"}
        release = {"tag_name": "V560", "assets": [asset]}
        with self.assertRaisesRegex(ValueError, "origin"):
            mirror.select_asset(release)
        asset["browser_download_url"] = self.meta["github_url"]
        release["tag_name"] = "V561"
        with self.assertRaisesRegex(ValueError, "disagree"):
            mirror.select_asset(release)


if __name__ == "__main__":
    unittest.main()
