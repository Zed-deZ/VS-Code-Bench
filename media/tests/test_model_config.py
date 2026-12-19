import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os

from vcbench.clients import setup
from vcbench.core import config, Unavailable
from vcbench.harness import cli_ready


class ModelConfigTests(unittest.TestCase):
    def test_local_file_selects_each_author(self):
        with tempfile.TemporaryDirectory() as raw:
            p=Path(raw)/"model.toml"
            p.write_text('[api]\nmodel="model-A"\nendpoint="https://example.org/messages"\nkey_env="VCB_TEST_KEY"\n[codex]\nmodel="model-B"\n[claude]\nmodel_env="VCB_THIRD_MODEL"\n')
            with patch.dict(os.environ,{"VCB_THIRD_MODEL":"model-C","VCB_TEST_KEY":"fixture"}):
                cfg=config(p)
                self.assertEqual([cfg[k]["model"] for k in ("api","codex","claude")],["model-A","model-B","model-C"])
                self.assertEqual(setup(cfg["api"])[0],"https://example.org/messages")

    def test_no_implicit_answering_model(self):
        with tempfile.TemporaryDirectory() as raw:
            opts=config(Path(raw)/"model.toml")
            with self.assertRaises(Unavailable):
                setup(opts.get("api",{}))
            with self.assertRaises(Unavailable):
                cli_ready(opts.get("codex",{}),"codex")
