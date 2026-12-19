import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from vcbench.videos import answer_video, render_environment


class RenderEnvironmentTests(unittest.TestCase):
    def test_uses_registered_browser_and_does_not_invent_a_path(self):
        commands = {"remotion_cli": "/tools/remotion", "chrome": "/custom/chrome"}
        self.assertIn("--browser-executable=/custom/chrome", render_environment({"commands": commands}))
        del commands["chrome"]
        self.assertNotIn("--browser-executable", render_environment({"commands": commands}))

    def test_video_clients_receive_the_same_note_before_the_first_answer(self):
        note = render_environment({"commands": {"remotion_cli": "/remotion", "chrome": "/bin/chrome"}})
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "prompt").mkdir()
            (root / "prompt/07-execution-contract.md").write_text("Editing input contract")
            for module in ("video-generation", "video-editing"):
                for track, client in (("single-turn", "api"), ("tool-assisted", "api"), ("tool-assisted", "codex"), ("tool-assisted", "claude")):
                    with self.subTest(module=module, track=track, client=client):
                        session = Mock(prompt="Original native prompt", render_environment=note, single_turn_rules="Original submission rules")
                        session.author.packet.return_value = {"task": "test case"}
                        session.author.original_inputs = []
                        session.author.finished = False
                        api = Mock()
                        reply = '{"command":["remotion","render","src/index.ts"]}'
                        if track == "single-turn":
                            api.ask.return_value = {"content": reply}
                        else:
                            api.ask.side_effect = InterruptedError("captured first request")
                        cfg = {"packages": {"video-editing": str(root)}, "_base": root, client: {}}
                        with patch("vcbench.videos.Session", return_value=session), patch("vcbench.harness.execute") as cli:
                            if track == "tool-assisted" and client == "api":
                                with self.assertRaises(InterruptedError):
                                    answer_video(cfg, {"module": module}, {}, root, track, client, api)
                            else:
                                answer_video(cfg, {"module": module}, {}, root, track, client, api)
                        if client == "api":
                            api.ask.assert_called_once()
                            content = api.ask.call_args.args[0][0]["content"]
                        else:
                            cli.assert_called_once()
                            content = cli.call_args.args[3]
                        text = content if isinstance(content, str) else content[0]["text"]
                        self.assertEqual(text.count(note), 1)
                        self.assertIn("--browser-executable=/bin/chrome", text)
                        if track == "single-turn":
                            self.assertEqual(len(api.ask.call_args.args), 1)
                            session.invoke.assert_called_once_with("submit", {"submission_json": reply})
