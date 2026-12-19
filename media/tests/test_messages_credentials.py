import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from vcbench.core import DeliveryUnknown, Unavailable
from vcbench.leases import generation_lease, key_names, slot_for
from vcbench.messages_stream import decode


def sse(*rows):
    return b"".join(b"data: "+json.dumps(r).encode()+b"\n\n" for r in rows)


class MessagesAndLeaseTests(unittest.TestCase):
    def test_terminal_usage_not_start_zero(self):
        start={"type":"message_start","message":{"usage":{"input_tokens":18,"output_tokens":0},"content":[]}}
        end={"type":"message_stop"}
        stop={"type":"message_delta","delta":{"stop_reason":"end_turn"}}
        with self.assertRaises(DeliveryUnknown):
            decode(sse(start,stop,end))
        with self.assertRaises(DeliveryUnknown):
            decode(sse(start,dict(stop,usage={"output_tokens":6})))
        msg=decode(sse(start,dict(stop,usage={"output_tokens":6}),end))
        self.assertEqual(msg["usage"],{"input_tokens":18,"output_tokens":6})

    def test_four_slots_and_stable_uid(self):
        names=[f"TEST_SLOT_{n}" for n in range(4)]
        with patch.dict(os.environ,dict(zip(names,"abcd"))):
            self.assertEqual(key_names({"key_envs":names}),names)
        slots=[slot_for(Path("/runs/test/cases")/(f"{i:016x}"+"0"*48),4) for i in range(8)]
        self.assertEqual(slots,[0,1,2,3]*2)

    def test_hold_does_not_try_another_slot(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            opts={"key_envs":["a","b","c","d"],"lease_dir":str(root)}
            with self.assertRaises(DeliveryUnknown):
                with generation_lease(opts,0,root):
                    (root/"call-0001.request.json").write_text("{}")
                    raise DeliveryUnknown("fixture: incomplete delivery")
            with self.assertRaises(Unavailable):
                with generation_lease(opts,1,root):
                    self.fail("A key was tried while the pool was on hold")

    def test_local_failure_without_dispatch_does_not_hold_other_tasks(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            opts={"key_envs":["a","b","c","d"],"lease_dir":str(root)}
            with self.assertRaises(ValueError):
                with generation_lease(opts,0,root):
                    raise ValueError("local validation failure")
            self.assertFalse((root/"provider-hold.json").exists())

    def test_messages_system_text_blocks(self):
        from vcbench.clients import to_messages
        turns,system=to_messages([{"role":"system","content":[{"type":"text","text":"hello"}]}])
        self.assertEqual((turns,system),([],"hello"))

    def test_non_four_key_configuration(self):
        names=["VCBENCH_TEST_A","VCBENCH_TEST_B"]
        with patch.dict(os.environ,dict(zip(names,["one","two"]))):
            self.assertEqual(key_names({"key_envs":names}),names)
