"""只使用合成的内存归档，验证回执互相引用和文件边界。"""
import gzip
import io
import json
import tarfile
import unittest
from unittest.mock import Mock, patch

import check_repair_backup as backup


def stream(raw):
    return Mock(open=Mock(side_effect=lambda mode: io.BytesIO(raw)))


def encode(value):
    return json.dumps(value).encode()


def bundle(files, *, extra=None):
    files = files.copy()
    files.setdefault("files.sha256", "".join(
        f"{backup.digest(data)}  {name}\n" for name, data in sorted(files.items())).encode())
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as archive:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size, item.mode = len(data), 0o600
            archive.addfile(item, io.BytesIO(data))
        if extra:
            archive.addfile(extra, io.BytesIO(b"x"))
    data = raw.getvalue()
    return stream(data), backup.digest(data)


class CheckBackup(unittest.TestCase):
    def setUp(self):
        self.old = dict(id=3, episode_id=88, provider="A", manifest="old", enabled=True, available=True)
        self.new = dict(self.old, id=9, provider="B", manifest="new")
        self.review = dict(subject=11, number=40, chapter=88, observed_chapter=86, position=44,
                           old_id=3, old_provider="A", old_hash=backup.digest(b"old"), old_card="d"*64,
                           provider="B", external="7", new_card="f"*64)
        self.evidence = dict(episode=40, duration=1440.004, height=720, time=65.024, frames=12)
        self.delta = dict(subject=11, baseline=backup.digest(b"{}"),
                          entries={"B-7": {"40": [44, 88, 1500, 1440000, "b"*64]}})

    def files(self, stage=61):
        before = encode(dict(review=self.review, episode_id=88, old=self.old, expected=backup.digest(b"new"),
                             evidence=self.evidence, replacement="B"))
        after = encode(dict(before=backup.digest(before), new=self.new))
        row = [40, 3, "A", 38, 9, "B", 44, 88, 1440, 720, 65, f"repair{stage}",
               backup.digest(after), f"batch{stage}"]
        return {"audit.tsv": ("\t".join(map(str, row))+"\r\n").encode(),
                "original.jsonl.gz": gzip.compress(encode(self.old) + b"\n"),
                "regular-after-48.json": encode(self.delta), "说明.txt": b"readme",
                f"batch{stage}/3.before.json": before, f"batch{stage}/3.after.json": after}

    def test_current_and_historical(self):
        with patch("tarfile.TarFile.extractall", side_effect=AssertionError):
            self.assertEqual(backup.verify(*bundle(self.files()), stream(b"{}")), (1, 1))
            self.delta["entries"] = {}
            self.assertEqual(backup.verify(*bundle(self.files("38pilot")), stream(b"{}")), (1, 1))

    def test_requires_original_and_both_digests(self):
        path, expected = bundle(self.files())
        with self.assertRaisesRegex(ValueError, "归档摘要"):
            backup.verify(path, "0"*64, stream(b"{}"))
        with self.assertRaisesRegex(ValueError, "基础版本"):
            backup.verify(path, expected, stream(b"[]"))
        for name, data in [("files.sha256", b"wrong"), ("batch61/3.after.json", b"{}"),
                           ("batch61/3.before.json", b"{}"),
                           ("original.jsonl.gz", gzip.compress(encode(dict(self.old, available=False))))]:
            files = self.files()
            files[name] = data
            with self.subTest(name=name), self.assertRaises(ValueError):
                backup.verify(*bundle(files), stream(b"{}"))

    def test_repacked_cross_episode_and_repeated_rows(self):
        files = self.files()
        files["audit.tsv"] *= 2
        with self.assertRaisesRegex(ValueError, "线路重复"):
            backup.verify(*bundle(files), stream(b"{}"))
        for value in [dict(episode_id=87), dict(manifest="wrong"), dict(available=False)]:
            with self.subTest(value=value), patch.dict(self.new, value), self.assertRaises(ValueError):
                backup.verify(*bundle(self.files()), stream(b"{}"))
        self.delta["entries"]["B-7"]["40"][1] = 77
        with self.assertRaisesRegex(ValueError, "版本增量"):
            backup.verify(*bundle(self.files()), stream(b"{}"))

    def test_playback_proof_cannot_be_swapped_or_incomplete(self):
        for value in [dict(episode=39), dict(frames=1), dict(duration=1439), dict(height=0), dict(time=55)]:
            with self.subTest(value=value), patch.dict(self.evidence, value), self.assertRaisesRegex(ValueError, "验播"):
                backup.verify(*bundle(self.files()), stream(b"{}"))

    def test_no_extra_files_links_or_duplicate_paths(self):
        for name, kind in [("../x", tarfile.REGTYPE), ("/x", tarfile.REGTYPE), ("audit.tsv", tarfile.REGTYPE),
                           ("batch99/4.before.json", tarfile.SYMTYPE), ("batch99/4.before.json", tarfile.LNKTYPE)]:
            member = tarfile.TarInfo(name)
            member.mode, member.size, member.type = 0o600, 1, kind
            with self.subTest(name=name, kind=kind), self.assertRaises(ValueError):
                backup.verify(*bundle(self.files(), extra=member), stream(b"{}"))
        files = self.files()
        files["batch99/4.before.json"] = b"{}"
        with self.assertRaisesRegex(ValueError, "多余回执"):
            backup.verify(*bundle(files), stream(b"{}"))
        with self.assertRaisesRegex(ValueError, "上限"):
            backup.inflate(gzip.compress(b"x"*4096), 4095)


if __name__ == "__main__":
    unittest.main()
