import contextlib
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from vcbench.clients import Api
from vcbench.core import DeliveryUnknown, ProtocolError, read
from vcbench.cli_bridge import translated, transport, upstream_options
from vcbench.responses import request as responses_request
from vcbench.chat_stream import decode


IMAGE = {"type":"image_url", "image_url":{"url":"data:image/png;base64,YQ==", "detail":"high"}}
MESSAGES = [{"role":"user", "content":[{"type":"text","text":"fixture"}, IMAGE]}]
USAGE = {"prompt_tokens":17, "completion_tokens":5, "total_tokens":22,
         "prompt_tokens_details":{"cached_tokens":3}}


def sse(*events, done=True):
    result = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
    return result + (b"data: [DONE]\n\n" if done else b"")


def chunk(delta, finish=None):
    return {"id":"chat-fixture", "model":"fixture", "choices":[
        {"index":0, "delta":delta, "finish_reason":finish}]}


def complete_stream(usage=USAGE):
    return sse(chunk({"role":"assistant", "content":"hel"}),
               chunk({"content":"lo"}), chunk({}, "stop"),
               {"id":"chat-fixture","model":"fixture","choices":[],"usage":usage})


@contextlib.contextmanager
def endpoint(payload, stream=False):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.requests.append((body, json.loads(body)))
            raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def log_message(self, *args):
            pass
    with HTTPServer(("127.0.0.1",0),Handler) as server:
        server.requests=[]
        thread=threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, {"VCBENCH_TEST_PREFLIGHT_KEY":"fixture-only"}):
                yield {"model":"fixture","key_env":"VCBENCH_TEST_PREFLIGHT_KEY",
                       "endpoint":f"http://127.0.0.1:{server.server_port}/chat/completions",
                       "stream":stream}, server.requests
        finally:
            server.shutdown()
            thread.join()


class ClientPreflightTests(unittest.TestCase):
    def test_image_detail_roundtrip_responses_cli_and_tool_output(self):
        body=responses_request(MESSAGES,[],{"model":"fixture"})
        self.assertEqual(body["input"][0]["content"][1]["detail"],"high")
        messages,_=translated(body,False)
        self.assertEqual(messages,MESSAGES)
        tools=[{"role":"tool","tool_call_id":"c1","content":[IMAGE]}]
        body=responses_request(tools,[],{"model":"fixture"})
        self.assertEqual(body["input"][0]["output"][0]["detail"],"high")
        messages,_=translated(body,False)
        self.assertEqual(messages[0],{"role":"tool","tool_call_id":"c1","content":""})
        self.assertEqual(messages[1]["role"],"user")
        self.assertIn('call_id="c1"',messages[1]["content"][0]["text"])
        self.assertEqual(messages[1]["content"][1],IMAGE)

    def test_parallel_tool_images_follow_all_text_replies(self):
        image={"type":"input_image","image_url":IMAGE["image_url"]["url"],"detail":"high"}
        body={"input":[
            {"type":"function_call","call_id":"c1","name":"first","arguments":"{}"},
            {"type":"function_call","call_id":"c2","name":"second","arguments":"{}"},
            {"type":"function_call_output","call_id":"c1","output":[{"type":"input_text","text":"first text"},image]},
            {"type":"reasoning","summary":[]},
            {"type":"function_call_output","call_id":"c2","output":[{"type":"input_text","text":"second text"},image]},
            {"role":"user","content":"Continue"}]}
        messages,_=translated(body,False)
        self.assertEqual([m["role"] for m in messages],["assistant","tool","tool","user","user"])
        self.assertEqual([c["id"] for c in messages[0]["tool_calls"]],["c1","c2"])
        self.assertEqual([m["content"] for m in messages[1:3]],["first text","second text"])
        self.assertEqual([m["tool_call_id"] for m in messages[1:3]],["c1","c2"])
        observations=messages[3]["content"]
        self.assertIn('call_id="c1"',observations[0]["text"])
        self.assertEqual(observations[1],IMAGE)
        self.assertIn('call_id="c2"',observations[2]["text"])
        self.assertEqual(observations[3],IMAGE)
        self.assertEqual(messages[4]["content"],"Continue")
        response={"model":"fixture","choices":[{"finish_reason":"stop","message":{"content":"ok"}}],"usage":USAGE}
        with tempfile.TemporaryDirectory() as raw,endpoint(response) as (opts,requests):
            Api(opts,Path(raw)).ask(messages)
            sent=requests[0][1]["messages"]
            self.assertTrue(all(isinstance(m["content"],str) for m in sent if m["role"]=="tool"))
            self.assertEqual(sent,messages)

    def test_incomplete_tool_batch_does_not_receive_an_inserted_image_message(self):
        body={"input":[
            {"type":"function_call","call_id":"c1","name":"first","arguments":"{}"},
            {"type":"function_call","call_id":"c2","name":"second","arguments":"{}"},
            {"type":"function_call_output","call_id":"c1","output":[
                {"type":"input_image","image_url":IMAGE["image_url"]["url"],"detail":"high"}]}]}
        with self.assertRaisesRegex(ProtocolError,"before all tool results"):
            translated(body,False)

    def test_claude_images_keep_tool_call_association_after_all_results(self):
        image={"type":"image","source":{"type":"base64","media_type":"image/png","data":"YQ=="}}
        body={"messages":[{"role":"assistant","content":[
            {"type":"tool_use","id":"c1","name":"first","input":{}},
            {"type":"tool_use","id":"c2","name":"second","input":{}}]},
            {"role":"user","content":[
            {"type":"tool_result","tool_use_id":"c1","content":[{"type":"text","text":"first text"},image]},
            {"type":"tool_result","tool_use_id":"c2","content":[{"type":"text","text":"second text"},image]}]}]}
        messages,_=translated(body,True)
        self.assertEqual([m["role"] for m in messages],["assistant","tool","tool","user"])
        self.assertEqual([m["content"] for m in messages[1:3]],["first text","second text"])
        observations=messages[3]["content"]
        self.assertIn('call_id="c1"',observations[0]["text"])
        self.assertIn('call_id="c2"',observations[2]["text"])
        self.assertEqual(observations[1]["image_url"]["url"],IMAGE["image_url"]["url"])
        self.assertEqual(observations[3]["image_url"]["url"],IMAGE["image_url"]["url"])

    def test_text_only_tool_result_is_unchanged(self):
        body={"input":[{"type":"function_call_output","call_id":"c","output":"raw text\nline 2"}]}
        self.assertEqual(translated(body,False)[0],
                         [{"role":"tool","tool_call_id":"c","content":"raw text\nline 2"}])

    def test_chat_request_keeps_detail_and_records_exact_bytes(self):
        response={"model":"fixture","choices":[{"finish_reason":"stop","message":{"content":"ok"}}],"usage":USAGE}
        with tempfile.TemporaryDirectory() as raw,endpoint(response) as (opts,requests):
            directory=Path(raw)
            Api(opts,directory,strict=True).ask(MESSAGES)
            self.assertEqual(len(requests),1)
            self.assertEqual(requests[0][1]["messages"],MESSAGES)
            report=read(directory/"call-0001.preflight.json")
            self.assertEqual(report["request_bytes"],len(requests[0][0]))
            self.assertEqual(report["wire_images"],1)
            self.assertEqual(report["wire_image_detail_counts"],{"high":1})
            self.assertFalse(report["modified_public_inputs"])

    def test_messages_records_unexpressible_detail_without_unsupported_field(self):
        response={"id":"m","model":"fixture","stop_reason":"end_turn",
                  "content":[{"type":"text","text":"ok"}],
                  "usage":{"input_tokens":7,"output_tokens":2}}
        with tempfile.TemporaryDirectory() as raw,endpoint(response) as (opts,requests):
            directory=Path(raw)
            Api(dict(opts,wire="messages"),directory,strict=True).ask(MESSAGES)
            image=requests[0][1]["messages"][0]["content"][1]
            self.assertEqual(image["source"]["data"],"YQ==")
            self.assertNotIn("detail",image)
            report=read(directory/"call-0001.preflight.json")
            self.assertEqual(report["image_detail_transport"],"not_expressible_in_messages_protocol")
            self.assertEqual(report["image_detail_omitted_count"],1)

    def test_limits_reject_before_http_without_increment_or_request_receipt(self):
        for limit in ({"max_images":0},{"max_request_bytes":1}):
            with self.subTest(limit=limit),tempfile.TemporaryDirectory() as raw,endpoint({}) as (opts,requests):
                directory=Path(raw)
                api=Api(dict(opts,**limit),directory,strict=True)
                with self.assertRaisesRegex(ProtocolError,"before HTTP"):
                    api.ask(MESSAGES)
                self.assertEqual(requests,[])
                self.assertEqual(api.calls,0)
                self.assertEqual(read(directory/"call-0001.preflight.json")["status"],"rejected")
                self.assertFalse((directory/"call-0001.request.json").exists())

    def test_invalid_cap_is_not_a_silent_default(self):
        for cap in (0,-1,True,"131072"):
            with self.subTest(cap=cap),tempfile.TemporaryDirectory() as raw,endpoint({}) as (opts,requests):
                with self.assertRaises(ProtocolError):
                    Api(dict(opts,max_tokens=cap),Path(raw),strict=True)
                self.assertEqual(requests,[])

    def test_chat_stream_preserves_final_usage_and_only_one_request(self):
        raw_stream=complete_stream()
        with tempfile.TemporaryDirectory() as raw,endpoint(raw_stream,True) as (opts,requests):
            directory=Path(raw)
            api=Api(dict(opts,max_tokens=131072,effort="high"),directory,strict=True)
            answer=api.ask(MESSAGES)
            self.assertEqual(answer["content"],"hello")
            self.assertTrue(requests[0][1]["stream"])
            self.assertEqual(requests[0][1]["stream_options"],{"include_usage":True})
            self.assertEqual(requests[0][1]["max_completion_tokens"],131072)
            self.assertEqual(read(directory/"call-0001.receipt.json")["usage"],USAGE)
            self.assertEqual((directory/"call-0001.response.sse").read_bytes(),raw_stream)
            with self.assertRaises(ProtocolError):
                api.ask(MESSAGES)
            self.assertEqual(len(requests),1)

    def test_completed_stream_missing_usage_remains_explicitly_missing(self):
        with tempfile.TemporaryDirectory() as raw,endpoint(complete_stream(None),True) as (opts,requests):
            directory=Path(raw)
            self.assertEqual(Api(opts,directory,strict=True).ask(MESSAGES)["content"],"hello")
            receipt=read(directory/"call-0001.receipt.json")
            self.assertIsNone(receipt["usage"])
            self.assertEqual(receipt["usage_status"],"missing")
            self.assertTrue(read(directory/"call-0001.stream-status.json")["done"])

    def test_truncated_stream_never_succeeds_or_replays(self):
        for raw_stream in (sse(chunk({"content":"partial"}),done=False),
                           sse(chunk({"content":"full"}),chunk({},"stop"),done=False),
                           b'data: {"choices":'):
            with self.subTest(raw_stream=raw_stream),tempfile.TemporaryDirectory() as raw,endpoint(raw_stream,True) as (opts,requests):
                directory=Path(raw);api=Api(opts,directory,strict=True)
                with self.assertRaises(DeliveryUnknown):
                    api.ask(MESSAGES)
                with self.assertRaises(ProtocolError):
                    api.ask(MESSAGES)
                self.assertEqual(len(requests),1)
                self.assertFalse((directory/"call-0001.receipt.json").exists())
                self.assertEqual((directory/"call-0001.response.sse").read_bytes(),raw_stream)
                self.assertEqual(read(directory/"call-0001.stream-status.json")["status"],"incomplete_or_invalid")

    def test_terminal_length_refusal_is_not_completed(self):
        with self.assertRaises(ProtocolError):
            decode(sse(chunk({"content":"partial"}),chunk({},"length")))

    def test_failed_terminal_retains_observed_usage_without_certifying_success(self):
        raw_stream=sse(chunk({"content":"partial"}),chunk({},"length"),
                       {"choices":[],"usage":USAGE})
        with tempfile.TemporaryDirectory() as raw,endpoint(raw_stream,True) as (opts,requests):
            directory=Path(raw)
            with self.assertRaises(ProtocolError):
                Api(opts,directory,strict=True).ask(MESSAGES)
            status=read(directory/"call-0001.stream-status.json")
            self.assertEqual(status["usage"],USAGE)
            self.assertEqual(status["usage_status"],"observed_unverified")
            self.assertEqual(status["finish_reason"],"length")
            self.assertEqual(len(requests),1)
            self.assertFalse((directory/"call-0001.receipt.json").exists())

    def test_stream_tool_fragments_are_reassembled_without_execution(self):
        raw=sse(chunk({"tool_calls":[{"index":0,"id":"tool1","type":"function","function":{"name":"submit","arguments":"{"}}]}),
                chunk({"tool_calls":[{"index":0,"function":{"arguments":'"x":1}'}}]}),
                chunk({},"tool_calls"))
        message=decode(raw)["choices"][0]["message"]
        self.assertEqual(message["tool_calls"],[{"id":"tool1","type":"function","function":{"name":"submit","arguments":'{"x":1}'}}])

    def test_stream_rejects_identity_changes_and_data_after_done(self):
        first=chunk({"content":"x"});different=dict(chunk({},"stop"),model="other")
        with self.assertRaises(ProtocolError):
            decode(sse(first,different))
        with self.assertRaises(ProtocolError):
            decode(complete_stream()+b'data: {}\n\n')

    def test_cli_caps_forward_or_reject_conflict(self):
        options={"model":"fixture","max_tokens":131072,"max_images":600,
                 "chat_api":{"wire":"chat","endpoint":"https://example.invalid/chat/completions"}}
        resolved=upstream_options(options)
        self.assertEqual(resolved["max_tokens"],131072)
        self.assertEqual(resolved["max_images"],600)
        self.assertNotIn("max_tokens",options["chat_api"])
        with self.assertRaises(ProtocolError):
            upstream_options(dict(options,chat_api=dict(options["chat_api"],max_tokens=123)))

    def test_direct_cli_does_not_claim_to_enforce_api_caps(self):
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaisesRegex(ProtocolError,"Direct CLI cannot enforce"):
                with transport({"model":"fixture","max_tokens":131072},"codex",Path(raw)):
                    self.fail("Unsupported option accepted")

    def test_bridge_effective_policy_matches_actual_upstream(self):
        response={"model":"fixture","choices":[{"finish_reason":"stop","message":{"content":"ok"}}],"usage":USAGE}
        with tempfile.TemporaryDirectory() as raw,endpoint(response) as (opts,requests):
            root=Path(raw);options={"model":"fixture","max_tokens":131072,"chat_api":opts}
            with transport(options,"codex",root) as (effective,env):
                self.assertTrue(effective["base_url"].startswith("http://127.0.0.1:"))
                self.assertEqual(read(root/"upstream-policy.json")["max_tokens"],131072)
            self.assertEqual(requests,[])
