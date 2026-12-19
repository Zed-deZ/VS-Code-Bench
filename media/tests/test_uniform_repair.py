import ast
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from vcbench.repair import cli, parser, transport

PACKAGE = Path(cli.__file__).parent


def save(p, x):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(x))


def module_from(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'repair'
        self.root.mkdir()
        self.case = self.base / 'baseline'
        self.body = {'model': 'fixture-model', 'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'original task'}, {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,fixture'}}]}],
            'max_tokens': 128000, 'reasoning_effort': 'high', 'tools': [], 'tool_choice': 'none', 'stream': False}
        save(self.case / 'answer/request.json', self.body)
        (self.case / 'answer/answer.txt').write_text('### main.py\n```python\nprint(1)\n```\n### Run\n```sh\npython main.py\n```\n')
        save(self.case / 'execution-status.json', {'status': 'code_execution_failed', 'technical_status': 'technical_fail'})
        save(self.case / 'executions/0001/contract.json', {'output': '/workspace/output/solution.mp4', 'fps': 30, 'secret_extra': 'not in feedback'})
        self.row = {'uid': 'video-generation__fixture', 'case': str(self.case),
                    'answer_sha256': cli.digest(self.case / 'answer/answer.txt'), 'request_sha256': cli.digest(self.case / 'answer/request.json'),
                    'original_execution_status_sha256': cli.digest(self.case / 'execution-status.json')}
        self.plan = {'family': 'mimo', 'max_output_tokens': 128000, 'answer_concurrency': 6, 'reasoning': 'high',
                     'max_technical_repair_rounds': 3, 'environment_facts': cli.read(PACKAGE / 'profile.json')['environment_facts'],
                     'cases': [self.row], 'slot_directory': str(self.base / 'slots'),
                     'api': {'wire': 'chat', 'key_env': 'FIXTURE_TOKEN', 'endpoint_env': 'FIXTURE_ENDPOINT'}}
        save(self.root / 'plan.json', self.plan)
        with patch.object(sys, 'argv', ['runner', str(self.root)]):
            self.runner = module_from(PACKAGE / 'runner.py', 'vcbench.repair.runner_test')

    def test_feedback_canonical_ast_and_bytes_with_long_log(self):
        canonical = module_from(Path(__file__).parent / 'fixtures/canonical_video_feedback.py', 'canonical_fixture')
        canonical.PLAN = self.plan
        (self.case / 'executions/0001/stderr.log').write_text('diagnostic ' * 6000)
        self.assertEqual(self.runner.feedback(self.case, 1), canonical.feedback(self.case, 1))
        parsed = ast.parse((PACKAGE / 'runner.py').read_text())
        node = next(n for n in parsed.body if isinstance(n, ast.FunctionDef) and n.name == 'feedback')
        self.assertEqual(hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest(),
                         cli.read(PACKAGE / 'protocol-parity.json')['feedback'])

    def test_request_preserves_entire_original_prefix(self):
        for wire in ['chat', 'responses', 'messages']:
            body = copy.deepcopy(self.body)
            if wire == 'responses':
                body['input'] = body.pop('messages')
                body['max_output_tokens'] = body.pop('max_tokens')
                body['reasoning'] = {'effort': body.pop('reasoning_effort')}
            save(self.case / 'answer/request.json', body)
            self.row['request_sha256'] = cli.digest(self.case / 'answer/request.json')
            self.runner.PLAN['cases'][0]['request_sha256'] = self.row['request_sha256']
            self.runner.prepare(self.row['uid'], 1, self.case)
            request = cli.read(self.root / 'round-1/mimo' / self.row['uid'] / 'answer/repair-request.json')
            key = 'input' if wire == 'responses' else 'messages'
            self.assertEqual(request[key][0]['content'][:-1], body[key][0]['content'])
            request[key][0]['content'].pop()
            self.assertEqual(request, body)

    def test_six_family_limits_and_original_parameters(self):
        for family,(concurrency,budget) in cli.LIMITS.items():
            plan=copy.deepcopy(self.plan)
            plan.update(family=family,answer_concurrency=concurrency,max_output_tokens=budget)
            body=copy.deepcopy(self.body)
            body['max_tokens']=budget
            save(self.case/'answer/request.json',body)
            plan['cases'][0]['request_sha256']=cli.digest(self.case/'answer/request.json')
            cli.validate(plan)
            self.assertEqual(plan['api']['request_byte_limit'],cli.BYTE_LIMITS[family])

    def test_runtime_metadata_change_is_rejected(self):
        path=self.base/'runtime.json'
        save(path,{'image':'frozen'})
        plan={'frozen_bindings':{str(path):cli.digest(path)}}
        cli.verify_bindings(plan)
        save(path,{'image':'changed'})
        with self.assertRaises(ValueError):cli.verify_bindings(plan)

    def test_changed_baseline_rejected(self):
        cli.validate(self.plan)
        (self.case / 'answer/answer.txt').write_text('changed')
        with self.assertRaises(ValueError):
            cli.validate(self.plan)

    def test_profile_and_no_tools_and_concurrency(self):
        for field, value in [('answer_concurrency', 7), ('max_technical_repair_rounds', 4), ('environment_facts', {'changed': True})]:
            plan = copy.deepcopy(self.plan)
            plan[field] = value
            with self.assertRaises(ValueError):
                cli.validate(plan)
        self.body['tools'] = [{'name': 'unsafe'}]
        save(self.case / 'answer/request.json', self.body)
        self.row['request_sha256'] = cli.digest(self.case / 'answer/request.json')
        with self.assertRaises(ValueError):
            cli.validate(self.plan)

    def test_parser_compatibility_and_conflicts(self):
        answer = '### /workspace/main.py\n```python\nx=1\n```\n### main.py\n```python\nx=1\n```\n### Run\n```sh\npython main.py\n```\n'
        self.assertEqual(parser.parser(answer)[0], {'main.py': 'x=1\n'})
        with self.assertRaises(ValueError):
            parser.parser(answer.replace('x=1', 'x=2', 1))
        with self.assertRaises(ValueError):
            parser.parser(answer.replace('/workspace/main.py', '/etc/passwd'))

    def test_returned_model_binding_and_usage_gaps(self):
        self.assertTrue(transport.model_matches('cn:mimo-v2.6-pro','mimo-v2.6-pro','chat'))
        self.assertFalse(transport.model_matches('cn:mimo-v2.6-pro','another-model','chat'))
        self.assertFalse(transport.model_matches('gpt-6-astra',None,'responses'))
        self.assertTrue(transport.model_matches('gpt-6-astra','gpt-6-astra-2026-11-01','responses'))
        self.assertTrue(transport.usage_gap({'input_tokens':2},'responses'))
        self.assertFalse(transport.usage_gap({'prompt_tokens':2,'completion_tokens':3},'chat'))

    def test_complete_response_required_and_zero_tools(self):
        full = {'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}], 'usage': {'total_tokens': 4}}
        self.assertEqual(transport.decode(json.dumps(full).encode(), 'chat', False)[0], 'ok')
        for finish in ('length', 'content_filter', None):
            full['choices'][0]['finish_reason'] = finish
            with self.assertRaises(Exception):
                transport.decode(json.dumps(full).encode(), 'chat', False)
        with self.assertRaises(Exception):
            transport.decode(b'data: {"choices":[]}\n\n', 'chat', True)
        response = {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'ok'}]}]}
        self.assertEqual(transport.decode(json.dumps(response).encode(), 'responses', False)[0], 'ok')
        response['output'].append({'type': 'web_search_call'})
        with self.assertRaises(Exception):
            transport.decode(json.dumps(response).encode(), 'responses', False)
        message = {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'ok'}], 'usage': {'output_tokens': 2}}
        self.assertEqual(transport.decode(json.dumps(message).encode(), 'messages', False)[0], 'ok')

    def test_http200_incomplete_and_503_retry_after_retained(self):
        import http.server
        import threading
        requests = []
        class Server(http.server.BaseHTTPRequestHandler):
            status=503
            strict=False
            payload=b'{"error":"fixture upstream unavailable"}'
            def do_POST(s):
                requests.append(json.loads(s.rfile.read(int(s.headers['Content-Length']))))
                s.send_response(Server.status)
                s.send_header('Retry-After', '900')
                if Server.strict:s.send_header('X-VCBench-Single-Turn','enforced-v1')
                s.end_headers()
                s.wfile.write(Server.payload)
            def log_message(s, *args):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Server)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.runner.prepare(self.row['uid'], 1, self.case)
        out = self.root / 'round-1/mimo' / self.row['uid'] / 'answer'
        with patch.dict(os.environ, {'FIXTURE_TOKEN': 'fixture-only', 'FIXTURE_ENDPOINT': 'http://127.0.0.1:' + str(server.server_port)}):
            transport.call_saved(out, self.plan['api'])
            with self.assertRaises(FileExistsError):
                transport.call_saved(out, self.plan['api'])
        status = cli.read(out / 'answer-status.json')
        self.assertEqual(status['http_status'], 503)
        self.assertEqual(status['retry_after'], '900')
        self.assertTrue(self.runner.retryable(status))
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0], cli.read(out / 'repair-request.json'))
        Server.status=200
        self.plan['api']['request_byte_limit']=None
        payload={'model':'fixture-model','choices':[{'message':{'content':'revised complete'},'finish_reason':'stop'}],
                 'usage':{'prompt_tokens':2,'completion_tokens':3}}
        for i,(strict,model,expected) in enumerate([(False,'fixture-model','adapter_strict_gateway_unverified'),
                (True,'wrong-model','adapter_model_unverified'),(True,'fixture-model','answer_complete')]):
            Server.strict=strict;payload['model']=model;Server.payload=json.dumps(payload).encode()
            target=self.base/('http-'+str(i));target.mkdir()
            save(target/'repair-request.json',self.body)
            with patch.dict(os.environ,{'FIXTURE_TOKEN':'fixture-only','FIXTURE_ENDPOINT':'http://127.0.0.1:'+str(server.server_port)}):
                transport.call_saved(target,self.plan['api'])
            self.assertEqual(cli.read(target/'answer-status.json')['status'],expected)

    def simulate(self, pass_round=None, unresolved=False, execution_status=None):
        runner = self.runner
        calls = []
        class Process:
            pid = 999999
            def __init__(s, argv, **kwargs):
                uid, n = argv[-3], int(argv[-2])
                calls.append(n)
                case = self.root / f'round-{n}/mimo' / uid
                answer = case / 'answer'
                (answer / 'answer.txt').write_text('fixture revised ' + str(n))
                save(answer / 'answer-status.json', {'status': 'answer_complete', 'answer_sha256': cli.digest(answer / 'answer.txt')})
                save(case / 'executions/0001/stderr.log.json', {'round': n})
                (case / 'executions/0001/stderr.log').write_text('actual execution diagnostic round ' + str(n))
                save(case / 'execution-status.json', dict(execution_status or {'status': 'execution_timeout' if unresolved else 'code_execution_failed'},
                     technical_status='technical_pass' if pass_round == n else (execution_status or {}).get('technical_status', 'technical_fail')))
            def poll(s):
                return 0
        with patch.object(runner.subprocess, 'Popen', Process), patch.object(runner.time, 'sleep', lambda t: None):
            runner.manager()
        return calls, cli.read(self.root / 'status.json')

    def test_stops_after_pass_and_export_only_final(self):
        calls, status = self.simulate(pass_round=2)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(status['cumulative_recovered'], 1)
        self.assertEqual(cli.final_manifest(self.root)['cases'][0]['repair_round'], 2)
        self.assertTrue(status['baseline_answer_and_request_hashes_unchanged'])

    def test_three_effective_round_limit(self):
        calls, status = self.simulate()
        self.assertEqual(calls, [1, 2, 3])
        self.assertEqual(len(status['remaining_code_failures']), 1)
        self.assertEqual(cli.final_manifest(self.root)['cases'][0]['repair_round'], 3)

    def test_resource_failure_uses_three_rounds_without_code_misattribution(self):
        calls, status = self.simulate(unresolved=True)
        self.assertEqual(calls, [1, 2, 3])
        self.assertEqual(status['remaining_failures'], [self.row['uid']])
        self.assertEqual(status['remaining_code_failures'], [])
        self.assertEqual(status['execution_attribution_requires_review'], [self.row['uid']])
        self.assertEqual(status['blocked_not_counted_as_code_failure'], [])
        exported = cli.final_manifest(self.root)['cases'][0]
        self.assertEqual(exported['repair_round'], 3)
        self.assertEqual(exported['execution_status']['status'], 'execution_timeout')

    def test_environment_and_oom_failures_continue_to_limit(self):
        for failure in [
                {'status': 'environment_error'},
                {'status': 'environment_or_adapter_error'},
                {'status': 'code_execution_failed', 'oom_killed': True},
                {'status': 'execution_success', 'technical_status': 'verification_environment_error'}]:
            with self.subTest(failure=failure):
                self.setUp()
                calls, status = self.simulate(execution_status=failure)
                self.assertEqual(calls, [1, 2, 3])
                self.assertEqual(status['remaining_code_failures'], [])
                self.assertEqual(status['execution_attribution_requires_review'], [self.row['uid']])
                self.assertTrue(status['baseline_answer_and_request_hashes_unchanged'])

    def test_resource_failure_stops_after_later_pass(self):
        calls, status = self.simulate(pass_round=2, unresolved=True)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(status['cumulative_recovered'], 1)
        self.assertEqual(status['remaining_failures'], [])
        self.assertFalse((self.root / 'round-3').exists())

    def test_each_round_uses_previous_answer_and_actual_logs(self):
        self.simulate(unresolved=True)
        for n in [2, 3]:
            out = self.root / f'round-{n}/mimo' / self.row['uid'] / 'answer'
            body = cli.read(out / 'repair-request.json')
            self.assertEqual(body['messages'][0]['content'][:-1], self.body['messages'][0]['content'])
            note = body['messages'][0]['content'][-1]['text']
            self.assertIn('fixture revised ' + str(n - 1), note)
            self.assertIn('actual execution diagnostic round ' + str(n - 1), note)
            self.assertIn('execution_timeout', note)

    def test_resume_exhausted_run_never_sends_fourth_repair(self):
        self.simulate(unresolved=True)
        calls, status = self.simulate(unresolved=True)
        self.assertEqual(calls, [])
        self.assertEqual(len(status['rounds']), 3)
        self.assertFalse((self.root / 'round-4').exists())

    def test_user_stop_still_blocks_new_repair(self):
        calls, status = self.simulate(execution_status={'status': 'user_stopped'})
        self.assertEqual(calls, [1])
        self.assertEqual(status['blocked_not_counted_as_code_failure'], [self.row['uid']])

    def test_stop_before_first_request_is_paused(self):
        (self.root / 'STOP').touch()
        with patch.object(self.runner.subprocess, 'Popen', side_effect=AssertionError('must not send')):
            self.runner.manager()
        self.assertEqual(cli.read(self.root / 'status.json')['state'], 'PAUSED')

    def test_make_plan_defaults_to_all_failed_baselines(self):
        import shutil
        from types import SimpleNamespace
        baseline = self.base / 'all-baselines'
        for uid, status in [('failed', 'execution_timeout'), ('passed', 'execution_success'), ('stopped', 'user_stopped')]:
            case = baseline / 'mimo' / uid
            shutil.copytree(self.case, case)
            save(case / 'execution-status.json', {'status': status,
                'technical_status': 'technical_pass' if uid == 'passed' else 'technical_fail'})
        inputs = self.base / 'inputs'; inputs.mkdir()
        runtime = self.base / 'runtime.json'; save(runtime, {})
        args = SimpleNamespace(family='mimo', baseline_run=baseline, uid_list=None, inputs=inputs,
            runtime=runtime, slots=self.base/'slots', wire='chat', endpoint_env='ENDPOINT',
            key_env='KEY', auth='bearer', output=self.base/'generated-plan.json')
        cli.make_plan(args)
        generated = cli.read(args.output)
        self.assertEqual([x['uid'] for x in generated['cases']], ['failed'])

    def test_incomplete_original_is_not_a_technical_repair(self):
        save(self.case / 'answer/answer-status.json', {'status': 'upstream_unknown'})
        with self.assertRaisesRegex(ValueError, 'Original answer is incomplete'):
            cli.validate(self.plan)


    def test_orphan_claim_enters_cooldown_without_resend(self):
        out = self.root / 'round-1/mimo' / self.row['uid'] / 'answer'
        save(out / 'claim.json', {'pid': 999999999, 'birth': '1'})
        ticks = []
        def sleep(_):
            ticks.append(1)
            if len(ticks) == 2:
                (self.root / 'STOP').touch()
        with patch.object(self.runner.subprocess, 'Popen', side_effect=AssertionError('must not send')), patch.object(self.runner.time, 'sleep', sleep), patch.object(self.runner.time,'time',return_value=1000):
            self.runner.manager()
        control = cli.read(self.root / 'transport-control.json')
        self.assertEqual(control['not_before'],1600)
        self.assertEqual(cli.read(out / 'answer-status.json')['status'], 'upstream_unknown')
        self.assertFalse((out.parent / 'transport-attempts').exists())

    def test_transient_history_archived_does_not_advance_round(self):
        out = self.root / 'round-1/mimo' / self.row['uid'] / 'answer'
        save(out / 'answer-status.json', {'status': 'upstream_rejected', 'http_status': 503, 'retry_after': '900', 'utc': 'fixture'})
        # An already-observed failure with elapsed cooldown, as on a later resume.
        save(self.root / 'transport-control.json', {'not_before': 0, 'probe_only': True,
             'seen_failures': [str(out) + ':fixture']})
        calls, status = self.simulate(pass_round=1)
        self.assertEqual(calls, [1])
        archived = out.parent / 'transport-attempts/001'
        self.assertEqual(cli.read(archived / 'answer-status.json')['http_status'], 503)
        for file, digest in cli.read(archived / 'archive-hashes.json').items():
            self.assertEqual(cli.digest(archived / file), digest)


if __name__ == '__main__':
    unittest.main()
