"""Send the saved wire request unchanged; credentials come only from the environment."""
import datetime
import hashlib
import json
import os
import re
from pathlib import Path
import urllib.error
import urllib.request

from .. import chat_stream, responses
from . import messages_stream
from ..core import DeliveryUnknown, ProtocolError


def save(path, value):
    path = Path(path)
    temp = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    temp.replace(path)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def decode(raw, wire, streaming, metadata=False):
    if wire == 'responses':
        response = responses.terminal(raw, streaming)
        text, tools = responses.decode(raw, streaming)
        usage = response.get('usage')
    elif wire == 'messages':
        response = messages_stream.decode(raw) if streaming else json.loads(raw)
        if response.get('stop_reason') != 'end_turn':
            raise ProtocolError('Messages finish: ' + str(response.get('stop_reason')))
        tools = [b for b in response['content'] if b['type'] not in ('text', 'thinking', 'redacted_thinking')]
        text = ''.join(b['text'] for b in response['content'] if b['type'] == 'text')
        usage = response.get('usage')
    else:
        response = chat_stream.decode(raw) if streaming else json.loads(raw)
        if len(response.get('choices', [])) != 1:
            raise DeliveryUnknown('Expected one complete choice')
        choice = response['choices'][0]
        if choice.get('finish_reason') != 'stop':
            raise ProtocolError('Chat finish: ' + str(choice.get('finish_reason')))
        message = choice['message']
        if message.get('refusal'):
            raise ProtocolError('Provider refusal')
        tools = message.get('tool_calls') or []
        text, usage = message.get('content'), response.get('usage')
    if tools:
        raise ProtocolError('Unexpected tools')
    if not isinstance(text,str) or not text.strip():
        raise DeliveryUnknown('Missing complete answer')
    return (text, usage, response) if metadata else (text, usage)


def model_matches(requested,returned,wire):
    if not isinstance(returned,str):return False
    if wire=='chat':return returned in {requested,requested.split(':',1)[-1]}
    return returned.lower()==requested.lower() or bool(re.fullmatch(re.escape(requested.lower())+r'-\d{4}-\d{2}-\d{2}',returned.lower()))


def usage_gap(usage,wire):
    keys=['prompt_tokens','completion_tokens'] if wire=='chat' else ['input_tokens','output_tokens']
    return not isinstance(usage,dict) or any(usage.get(k) is None for k in keys)


def permanent(raw):
    """Explicit provider rejection must not enter the temporary transport loop."""
    content = raw.decode(errors='replace').lower()
    return any(word in content for word in ('content_filter', 'content filter', 'context_length_exceeded',
               'max_output_tokens', 'max_tokens', '"length"', '"refusal"', 'input_too_long'))


def call_saved(out, config):
    out = Path(out)
    body = json.loads((out / 'repair-request.json').read_text())
    endpoint = os.environ[config['endpoint_env']]
    key = os.environ[config['key_env']]
    wire = config['wire']
    payload = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode()
    # Validate before the durable send claim; a missing credential cannot create a fake request.
    limit=config.get('request_byte_limit',268435456)
    if limit and len(payload)>limit:
        save(out / 'answer-status.json', {'status': 'input_limit', 'usage_gap': False})
        return
    headers = {'Content-Type': 'application/json'}
    if wire == 'messages' and config.get('auth', 'bearer') == 'x-api-key':
        headers.update({'x-api-key': key, 'anthropic-version': '2023-06-01'})
    else:
        headers['Authorization'] = 'Bearer ' + key
        if wire == 'messages':
            headers['anthropic-version'] = '2023-06-01'
    request = urllib.request.Request(endpoint, data=payload, headers=headers, method='POST')
    claim = {'pid': os.getpid(), 'birth': Path('/proc/self/stat').read_text().rsplit(')', 1)[1].split()[19],
             'utc': datetime.datetime.now(datetime.timezone.utc).isoformat()}
    with (out / 'claim.json').open('x') as f:
        json.dump(claim, f)
        f.flush()
        os.fsync(f.fileno())
    save(out / 'request.json', body)
    (out / 'wire-request.json').write_bytes(payload)
    save(out / 'send-started.json', claim)
    result = {'status': 'upstream_unknown', 'usage_gap': True}
    try:
        opener = urllib.request.build_opener(NoRedirect())
        try:
            response = opener.open(request, timeout=config.get('timeout_seconds', 3600))
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            status = response.code
            result.update(http_status=status, retry_after=response.headers.get('Retry-After'))
            strict_gateway=response.headers.get('X-VCBench-Single-Turn')
            result['strict_gateway']=strict_gateway
            save(out / 'http-status.json', {'http_status': status, 'retry_after': result['retry_after']})
            with (out / 'response.raw').open('wb') as stream:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    stream.write(chunk)
                    stream.flush()
            raw = (out / 'response.raw').read_bytes().replace(key.encode(),b'[REDACTED_SECRET]')
            (out / 'response.raw').write_bytes(raw)
        if status != 200:
            result['status'] = 'upstream_rejected'
        elif wire=='chat' and strict_gateway!='enforced-v1':
            result['status']='adapter_strict_gateway_unverified'
        else:
            try:
                text, usage, response = decode(raw, wire, bool(body.get('stream')),metadata=True)
                if not model_matches(body['model'],response.get('model'),wire):
                    result.update(status='adapter_model_unverified',returned_model=response.get('model'),model_verified=False)
                    return
                result.update(returned_model=response.get('model'),model_verified=True)
                (out / 'answer.txt').write_text(text)
                result.update(status='answer_complete', answer_sha256=hashlib.sha256((out / 'answer.txt').read_bytes()).hexdigest(),
                              usage=usage, usage_gap=usage_gap(usage,wire))
            except (ValueError, KeyError, TypeError, ProtocolError, DeliveryUnknown) as exc:
                result.update(status='protocol_rejected' if permanent(raw) or 'tool' in str(exc).lower() else 'answer_incomplete',
                              reason=type(exc).__name__)
    except (OSError, TimeoutError, urllib.error.URLError) as exc:
        result.update(status='upstream_unknown', reason=type(exc).__name__)
    finally:
        result['utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        save(out / 'answer-status.json', result)
