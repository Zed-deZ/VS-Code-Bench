import contextlib
import io
import unittest
from unittest.mock import patch
from vcbench.cli import main

class PublicModeTests(unittest.TestCase):
    def test_help_uses_current_names(self):
        stream=io.StringIO()
        with contextlib.redirect_stdout(stream),self.assertRaises(SystemExit) as err:
            main_args=["vcbench","run","--help"]
            with patch("sys.argv",main_args):main()
        self.assertEqual(err.exception.code,0)
        text=stream.getvalue()
        self.assertIn("--mode",text)
        self.assertIn("tool-assisted",text)
        self.assertNotIn("native",text)
        self.assertNotIn("--track",text)
    def test_new_cli_mode_and_legacy_input_map_to_same_current_mode(self):
        for args in [("--mode","tool-assisted"),("--track","native")]:
            observed={}
            def run(cfg,values):
                observed["mode"]=values.track
                return 0
            with patch("sys.argv",["vcbench","run","--suite","sample",*args,"--client","api","--run-id","fixture"]),patch("vcbench.cli.run",side_effect=run):
                self.assertEqual(main(),0)
            self.assertEqual(observed["mode"],"tool-assisted")
