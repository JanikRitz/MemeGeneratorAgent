import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

from compact_jobs import validate_job
from job_files import convert, find_job_files, load_job_file

ROOT = Path(__file__).resolve().parents[1]


class JobFileTests(unittest.TestCase):
    def test_every_example_survives_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            for source in (ROOT / "config/examples").glob("*.json"):
                with self.subTest(source=source.name):
                    copy = Path(directory) / source.name
                    copy.write_bytes(source.read_bytes())
                    original = load_job_file(copy)
                    target = convert(copy, replace=True)
                    self.assertFalse(copy.exists())
                    self.assertEqual(load_job_file(target), original)

    def test_multiline_text_is_readable_and_valid(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "job.json"
            job = {"format": "meme/v1", "input": "a.png", "output": "b.png", "steps": [
                {"op": "panel", "text": "First line 😂\nSecond line", "background": "#ff69b4"}]}
            source.write_text(json.dumps(job), encoding="utf-8")
            target = convert(source)
            self.assertIn("text: |-\n    First line 😂\n    Second line", target.read_text(encoding="utf-8"))
            validate_job(load_job_file(target))
            with self.assertRaises(FileExistsError):
                convert(source)
            self.assertEqual(find_job_files(Path(directory)), [source, target])

    def test_unquoted_yaml_color_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "job.yaml"
            path.write_text("steps:\n  - op: panel\n    background: #ff69b4\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"steps\[0\]\.background.*quotes"):
                load_job_file(path)


if __name__ == "__main__":
    unittest.main()
