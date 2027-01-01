"""发布检查只接触临时合成数据。"""
import json
import tempfile
import unittest
from pathlib import Path

from tools.verify_release import allowed, check_text, private_terms


class ReleaseCheck(unittest.TestCase):
    def test_source_file_boundary(self):
        for path in ["web/app.js","config.example.json","lib/a.py","tests/test_ok.py","README.md"]:
            self.assertTrue(allowed(path))
        for path in ["state/a.py","web/../log.js","lib/backups/a.py","inbox/secret.py","private.md",
                     "eval_golden.json","eval_challenge.json","web/data.sqlite","./app.py","X:/temp.py",
                     "web//data.js","lib\\file.py","run_dashboard.bat",".env"]:
            self.assertFalse(allowed(path))

    def test_scan_does_not_need_real_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"config.json").write_text(json.dumps(dict(memory_dir=str(root),client={"api_key":"x"*35})))
            (root/"eval_golden.json").write_text(json.dumps([dict(q="a synthetic local question")]))
            terms=private_terms(root)
            self.assertFalse(check_text("Example " + "x"*35,terms))
            self.assertFalse(check_text("a synthetic local question",terms))
            self.assertFalse(check_text("ghp_"+"a"*36,terms))
            self.assertFalse(check_text(str(root).replace("\\","/"),terms))
            self.assertTrue(check_text("def hello(): pass",terms))
