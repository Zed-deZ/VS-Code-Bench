"""Official entry for the current fenced-file video repair protocol."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

PROTOCOL = 'uniform-video-technical-repair-v2'
LIMITS = {'sol': (4, 131072), 'astra': (4, 131072), 'glm': (4, 131072),
          'deepseek': (6, 131072), 'mimo': (6, 128000), 'minimax': (6, 128000)}

BYTE_LIMITS={'sol':268435456,'astra':268435456,'glm':52428800,'deepseek':None,'mimo':None,'minimax':None}


def read(p):
    return json.loads(Path(p).read_text())


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def validate(plan):
    concurrency, budget = LIMITS[plan['family']]
    profile=read(Path(__file__).with_name('profile.json'))
    if plan['environment_facts'] != profile['environment_facts']:
        raise ValueError('Environment facts must match the frozen experiment profile')
    if plan['answer_concurrency'] != concurrency or plan['max_output_tokens'] != budget:
        raise ValueError('Family concurrency/output budget differs from the unified protocol')
    if plan.get('max_technical_repair_rounds') != 3 or plan.get('reasoning') != 'high':
        raise ValueError('Require exactly three maximum repairs and high reasoning')
    if not plan.get('environment_facts') or not plan.get('cases'):
        raise ValueError('Explicit environment facts and selected baseline cases required')
    api = plan['api']
    api.setdefault('request_byte_limit',BYTE_LIMITS[plan['family']])
    if api['request_byte_limit'] != BYTE_LIMITS[plan['family']]:
        raise ValueError('Request byte limit differs from the experiment')
    if set(api) - {'wire', 'endpoint_env', 'key_env', 'auth', 'timeout_seconds', 'request_byte_limit'}:
        raise ValueError('API configuration accepts environment variable names, not secret values')
    if api['wire'] not in ('responses', 'chat', 'messages'):
        raise ValueError('Unknown wire protocol')
    seen = set()
    for row in plan['cases']:
        uid = row['uid']
        if uid in seen or '/' in uid or '\\' in uid or uid in ('.', '..'):
            raise ValueError('Unsafe or duplicate UID')
        seen.add(uid)
        case = Path(row['case']).resolve(strict=True)
        for file, field in [('answer/answer.txt', 'answer_sha256'), ('answer/request.json', 'request_sha256'),
                            ('execution-status.json', 'original_execution_status_sha256')]:
            if digest(case / file) != row[field]:
                raise ValueError('Baseline evidence changed: ' + uid)
        status = read(case / 'execution-status.json')
        if status.get('status') in ('user_stopped', 'not_checked_user_stopped'):
            raise ValueError('User-stopped baseline must be explicitly resumed before repair: ' + uid)
        if (case/'answer/answer-status.json').exists() and read(case/'answer/answer-status.json').get('status') != 'answer_complete':
            raise ValueError('Original answer is incomplete; resolve transport before technical repair: ' + uid)
        if status.get('technical_status') == 'technical_pass':
            raise ValueError('Already passed baseline cannot be repaired: ' + uid)
        body = read(case / 'answer/request.json')
        key = 'input' if 'input' in body else 'messages'
        if len(body[key]) != 1 or body[key][0]['role'] != 'user' or not isinstance(body[key][0]['content'], list):
            raise ValueError('Require the original single user request and original image blocks')
        if body.get('tools') or body.get('previous_response_id') or body.get('tool_choice', 'none') not in ('none', {'type': 'none'}):
            raise ValueError('No tools or previous conversation allowed')
        if (body.get('reasoning', {}).get('effort') or body.get('reasoning_effort')) != 'high':
            raise ValueError('Original reasoning must remain high')
        if (body.get('max_output_tokens') or body.get('max_tokens')) != budget:
            raise ValueError('Original output budget differs')
    if not Path(plan['slot_directory']).is_absolute():
        raise ValueError('Use one absolute shared slot directory across all runs')


def verify_bindings(plan):
    for path,expected in plan.get('frozen_bindings',{}).items():
        if digest(path)!=expected:raise ValueError('Frozen runtime/input metadata changed: '+str(path))


def validate_runtime(plan):
    verify_bindings(plan)
    profile=read(Path(__file__).with_name('profile.json'))
    runtime=read(plan['runtime_config'])
    if runtime['image_id'] != profile['execution_image'] or runtime['execution_timeout_seconds'] != 3600:
        raise ValueError('Execution image/time limit differs from the frozen experiment')
    if not Path(runtime['gpu_driver_library_directory']).is_dir() or not Path(runtime['nvoptix_path']).is_file():
        raise ValueError('Matching host NVIDIA libraries and nvoptix.bin are required')
    inputs=Path(plan['inputs_directory']).resolve(strict=True)
    if read(inputs/'config/verification-policy.json') != read(Path(__file__).with_name('verification-policy.json')):
        raise ValueError('Verification policy differs from the experiment')
    for row in plan['cases']:
        prepared=inputs/'prepared'/row['uid']/'prepared.json'
        meta=read(prepared)
        for asset in meta['assets']:
            source=(prepared.parent/asset['local']).resolve(strict=True)
            target=Path(asset['runtime'])
            if not source.is_relative_to(inputs) or not target.is_relative_to('/workspace') or '..' in target.parts:
                raise ValueError('Asset outside frozen inputs or workspace')
            if digest(source) != asset['sha256']:
                raise ValueError('Input asset changed')
    return runtime


def make_plan(args):
    family=args.family
    concurrency,budget=LIMITS[family]
    baseline=args.baseline_run.resolve(strict=True)
    cases=[]
    uids = read(args.uid_list) if args.uid_list else [
        p.parent.name for p in sorted((baseline/family).glob('*/execution-status.json'))
        if read(p).get('technical_status') != 'technical_pass'
        and read(p).get('status') not in ('user_stopped', 'not_checked_user_stopped')]
    for uid in uids:
        uid=uid.replace(':','__',1)
        case=baseline/family/uid
        cases.append({'uid':uid,'case':str(case),
            'answer_sha256':digest(case/'answer/answer.txt'),
            'request_sha256':digest(case/'answer/request.json'),
            'original_execution_status_sha256':digest(case/'execution-status.json')})
    plan={'protocol':PROTOCOL,'family':family,'reasoning':'high','max_output_tokens':budget,
        'answer_concurrency':concurrency,'max_technical_repair_rounds':3,'stop_after_technical_pass':True,
        'environment_facts':read(Path(__file__).with_name('profile.json'))['environment_facts'],
        'inputs_directory':str(args.inputs.resolve(strict=True)),
        'runtime_config':str(args.runtime.resolve(strict=True)),
        'slot_directory':str(args.slots.resolve()),'cases':cases,
        'api':{'wire':args.wire,'endpoint_env':args.endpoint_env,'key_env':args.key_env,'auth':args.auth,'request_byte_limit':BYTE_LIMITS[family]}}
    validate(plan)
    with args.output.open('x') as f:json.dump(plan,f,ensure_ascii=False,indent=2)


def launch(run, action):
    return subprocess.call([sys.executable, '-m', 'vcbench.repair.runner', str(run), action])


def worker(run, uid):
    plan = read(run.parent / 'plan.json')
    verify_bindings(plan)
    os.environ['VCBENCH_REPAIR_INPUTS'] = plan['inputs_directory']
    os.environ['VCBENCH_REPAIR_RUNTIME'] = plan['runtime_config']
    from .execution import execute
    from .slots import slot
    with slot(Path(plan['slot_directory']), 'execution', 12):
        execute(plan['family'], uid.replace('__', ':', 1), run, lambda: (run.parent / 'STOP').exists())


def execute_queue(roots, once=False):
    """Fair round-robin among explicit runs, with a shared twelve-worker ceiling."""
    active = {}
    cursor = 0
    while True:
        for case, process in list(active.items()):
            if process.poll() is not None:
                if process.returncode and not (case/'execution-status.json').exists():
                    from .transport import save
                    save(case/'execution-status.json',{'status':'environment_or_adapter_error','reason':'Execution worker exited without a terminal result; attribution requires review; repair may continue'})
                del active[case]
        dispatched = False
        for offset in range(len(roots)):
            root = roots[(cursor + offset) % len(roots)]
            if (root / 'STOP').exists():
                continue
            plan = read(root / 'plan.json')
            whitelist = {x['uid'] for x in plan['cases']}
            for n in range(1, 4):
                selected = root / f'round-{n}/selected.json'
                if not selected.exists():
                    continue
                for uid in read(selected):
                    if uid not in whitelist:
                        raise ValueError('Selection outside the frozen plan')
                    case = root / f'round-{n}' / plan['family'] / uid
                    answer = case / 'answer/answer-status.json'
                    if case in active or (case/'execution-status.json').exists():
                        continue
                    if (case/'execution-started.json').exists():
                        started=read(case/'execution-started.json')
                        alive=False
                        try:
                            fields=Path('/proc',str(started['pid']),'stat').read_text().rsplit(')',1)[1].split()
                            alive=fields[0]!='Z' and fields[19]==str(started['birth'])
                        except (OSError,KeyError):pass
                        if not alive:
                            from .transport import save
                            save(case/'execution-status.json',{'status':'environment_or_adapter_error',
                                'reason':'Executor disappeared; existing container/artifacts require review; no automatic replay'})
                        continue
                    if answer.exists() and read(answer).get('status') == 'answer_complete' and len(active) < 12:
                        active[case] = subprocess.Popen([sys.executable, '-m', 'vcbench.repair.cli', 'worker',
                                                       '--run', str(root / f'round-{n}'), '--uid', uid])
                        dispatched = True
                        break
                if dispatched:
                    break
            if dispatched:
                cursor = (cursor + offset + 1) % len(roots)
                break
        if once and not dispatched and not active:
            return
        if not dispatched:
            time.sleep(2)


def final_manifest(root):
    plan = read(root / 'plan.json')
    status = read(root / 'status.json')
    if status.get('state') != 'COMPLETED':
        raise ValueError('Repair run is not terminal; final export is unavailable')
    result = []
    for row in plan['cases']:
        selected = Path(row['case'])
        round_no = 0
        for n in range(1, 4):
            case = root / f'round-{n}' / plan['family'] / row['uid']
            a = case / 'answer/answer-status.json'
            if a.exists() and read(a).get('status') == 'answer_complete':
                selected, round_no = case, n
                s = case / 'execution-status.json'
                if s.exists() and read(s).get('technical_status') == 'technical_pass':
                    break
        s = selected / 'execution-status.json'
        result.append({'uid': row['uid'], 'family': plan['family'], 'repair_round': round_no,
                       'answer': str(selected / 'answer/answer.txt'), 'answer_sha256': digest(selected / 'answer/answer.txt'),
                       'execution_status': read(s) if s.exists() else {'status': 'unresolved'},
                       'blocked': row['uid'] in status.get('blocked_not_counted_as_code_failure', [])})
    return {'protocol': PROTOCOL, 'track': 'technical-repair', 'not_a_quality_score': True, 'cases': result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['init', 'preflight', 'run', 'execute', 'report', 'export', 'worker', 'make-plan'])
    parser.add_argument('--run', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--also-run', type=Path, action='append', default=[])
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--uid')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--family',choices=LIMITS)
    parser.add_argument('--baseline-run',type=Path)
    parser.add_argument('--inputs',type=Path)
    parser.add_argument('--runtime',type=Path)
    parser.add_argument('--slots',type=Path)
    parser.add_argument('--uid-list',type=Path)
    parser.add_argument('--wire',choices=['responses','chat','messages'])
    parser.add_argument('--endpoint-env',default='VCBENCH_REPAIR_ENDPOINT')
    parser.add_argument('--key-env',default='VCBENCH_REPAIR_KEY')
    parser.add_argument('--auth',choices=['bearer','x-api-key'],default='bearer')
    args = parser.parse_args(argv)
    if args.action=='make-plan':
        for name in ['family','baseline_run','inputs','runtime','slots','wire','output']:
            if getattr(args,name) is None:parser.error('--'+name.replace('_','-')+' is required')
        make_plan(args)
        return 0
    if args.run is None:parser.error('--run is required')
    root = args.run.resolve()
    if args.action == 'init':
        plan = read(args.plan)
        validate(plan)
        validate_runtime(plan)
        if root.exists():
            raise ValueError('Choose a new run directory; existing evidence is never reset')
        root.mkdir(parents=True)
        plan['protocol'] = PROTOCOL
        bindings=[Path(plan['runtime_config']),Path(plan['inputs_directory'])/'config/verification-policy.json']
        bindings += [Path(plan['inputs_directory'])/'prepared'/x['uid']/'prepared.json' for x in plan['cases']]
        plan['frozen_bindings']={str(p):digest(p) for p in bindings}
        (root / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2))
        (root / 'plan.sha256').write_text(digest(root / 'plan.json'))
    elif args.action == 'worker':
        worker(root, args.uid)
    elif args.action == 'execute':
        roots=[root]+[p.resolve() for p in args.also_run]
        for item in roots:
            validate(read(item/'plan.json'))
            validate_runtime(read(item/'plan.json'))
        execute_queue(roots,args.once)
    elif args.action in ('preflight', 'run'):
        if digest(root / 'plan.json') != (root / 'plan.sha256').read_text():
            raise ValueError('Frozen plan changed')
        validate(read(root / 'plan.json'))
        validate_runtime(read(root / 'plan.json'))
        return launch(root, args.action)
    elif args.action == 'report':
        print(json.dumps(read(root / 'status.json'), ensure_ascii=False, indent=2))
    elif args.action == 'export':
        result = final_manifest(root)
        if not args.output:
            parser.error('--output is required')
        with args.output.open('x') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
