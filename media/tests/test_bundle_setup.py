import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

spec=importlib.util.spec_from_file_location("bundle_setup",Path(__file__).parents[1]/"scripts/setup_bundle.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class ArchiveTests(unittest.TestCase):
    def test_reject_escape_and_outside_symlink(self):
        for name,link in [("../escape",None),("safe","../../escape")]:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as d:
                root=Path(d);p=root/"bad.tar"
                with tarfile.open(p,"w") as t:
                    info=tarfile.TarInfo(name)
                    if link:
                        info.type=tarfile.SYMTYPE;info.linkname=link
                    else:info.size=1
                    t.addfile(info,None if link else io.BytesIO(b"x"))
                with self.assertRaises(RuntimeError):m.unpack(p,root/"target")
                self.assertFalse((root/"escape").exists())
    def test_checksum_tamper_rejected_before_install(self):
        with tempfile.TemporaryDirectory(dir=m.ROOT) as d:
            p=Path(d)/"input";p.write_bytes(b"good")
            row={"file":str(p.relative_to(m.ROOT)),"bytes":4,"sha256":m.sha(p)}
            self.assertEqual(m.checked_file(row),p)
            p.write_bytes(b"evil")
            with self.assertRaises(RuntimeError):m.checked_file(row)
