import json
from pathlib import Path
import unittest
from vcbench.cli_bridge import translated, envelopes
from vcbench.coverage import metric_coverage
from vcbench.core import DeliveryUnknown, ProtocolError
from vcbench.responses import decode


class ProtocolTests(unittest.TestCase):
    def test_namespaced_mcp_and_no_builtin_forwarding(self):
        request={"input":"case","tools":[{"type":"function","name":"request_user_input"},
                {"type":"namespace","name":"mcp__vcbench","tools":[{"type":"function","name":"submit","parameters":{"type":"object"}}]}]}
        _,tools=translated(request,False)
        self.assertEqual([t["name"] for t in tools],["mcp__vcbench__submit"])

    def test_responses_stream_requires_terminal(self):
        with self.assertRaises(DeliveryUnknown):
            decode(b'data: {"type":"response.created"}\n\n',True)
        terminal={"type":"response.completed","response":{"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"submitted"}]}]}}
        answer,calls=decode(b"data: "+json.dumps(terminal).encode()+b"\n\n",True)
        self.assertEqual((answer,calls),("submitted",[]))

    def test_hosted_tools_rejected(self):
        with self.assertRaises(ProtocolError):
            decode(b'{"status":"completed","output":[{"type":"web_search_call"}]}',False)

    def test_cli_bridge_never_invents_usage(self):
        with self.assertRaises(ProtocolError):
            envelopes({"content":"ok"},"id","model",{},True)

    def test_undefined_denominator_stays_unknown(self):
        r={"source":"video-generation/x","uid":"a","status":"scored","metrics":{"score":0}}
        v=metric_coverage({},[r])[r["source"]]["score"]
        self.assertIsNone(v["expected"])
        self.assertEqual(v["observed_scored"],1)
