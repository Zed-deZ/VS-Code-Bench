"""Separate technical-repair experiment; never writes baseline run results."""
from pathlib import Path
import os,sys,json,hashlib,subprocess,time,datetime,fcntl,copy,email.utils
O=Path(sys.argv[1]).resolve()
def read(p,default=None):
    try:return json.loads(Path(p).read_text())
    except FileNotFoundError:return default
def save(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);t=p.with_name(p.name+'.tmp-'+str(os.getpid()));t.write_text(json.dumps(x,ensure_ascii=False,indent=2));t.replace(p)
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def tailhead(p):
    p=Path(p)
    if not p.exists():return ''
    with p.open('rb') as f:
        a=f.read(12000)
        if p.stat().st_size>30000:f.seek(-18000,2);return (a+b'\n[Middle of long log omitted]\n'+f.read()).decode(errors='replace')
        return (a+f.read()).decode(errors='replace')
PLAN=read(O/'plan.json')
FAMILY=PLAN['family']
CONCURRENCY=PLAN['answer_concurrency']
BUDGET=PLAN['max_output_tokens']
TOTAL=len(PLAN['cases'])
def retryable(a):
    return a.get('status') in ['upstream_unknown','upstream_failure','answer_incomplete'] or (a.get('status')=='upstream_rejected' and a.get('http_status') in [408,429,500,502,503,504])
def feedback(previous,round_no):
    previous=Path(previous);s=read(previous/'execution-status.json',{});ex=previous/'executions'/s.get('execution_id','0001');t=read(ex/'technical.json',{});answer=(previous/'answer/answer.txt').read_text()
    diagnostics={'execution_status':s.get('status'),'exit_code':s.get('exit_code'),'duration_seconds':s.get('duration_seconds'),'oom_killed':s.get('oom_killed'),'format_error':s.get('reason'),'validation_errors':s.get('technical_errors',[]),'actual_media':t.get('media',{}),'expected_output':{k:v for k,v in read(ex/'contract.json',{}).items() if k in ['output','width','height','fps','frames','duration','codec','pixel_format','audio','attachments']},'stderr':tailhead(ex/'stderr.log'),'stdout':tailhead(ex/'stdout.log')}
    text='''This is a technical repair attempt for the original task above. The previous solution failed execution or technical validation.
Fix the technical problems using the original task, environment, previous solution, and diagnostic evidence below.
Preserve the intended solution and all task requirements. Do not bypass validation or replace the requested result with a placeholder.
Use only the available software and local assets. Internet access is unavailable.
Return the complete revised solution, including every required file, using the original file-heading and fenced-code-block format. End with the complete command under ### Run.
No tools are available during this conversation. Your response will be executed after you finish responding.
No visual quality feedback is provided. Only technical execution and output validity are evaluated here.
'''
    text+='\n## Previous solution\n'+answer+'\n\n## Execution diagnostics\n'+json.dumps(diagnostics,ensure_ascii=False,indent=2)
    text+='\n\n## Relevant environment facts\n'+json.dumps(PLAN['environment_facts'],ensure_ascii=False,indent=2)
    return text,diagnostics
def prepare(uid,round_no,previous):
    from .cli import verify_bindings
    verify_bindings(PLAN)
    c=O/f'round-{round_no}'/FAMILY/uid;out=c/'answer';out.mkdir(parents=True,exist_ok=True)
    if (out/'claim.json').exists() or (out/'answer-status.json').exists():return
    baseline=next(x for x in PLAN['cases'] if x['uid']==uid);assert sha(Path(baseline['case'])/'answer/answer.txt')==baseline['answer_sha256']
    original=read(Path(baseline['case'])/'answer/request.json');body=copy.deepcopy(original);note,diag=feedback(previous,round_no)
    key='input' if 'input' in body else 'messages'
    assert len(body[key])==1 and body[key][0]['role']=='user'
    assert isinstance(body[key][0]['content'],list)
    body[key][0]['content'].append({'type':'input_text' if key=='input' else 'text','text':note})
    assert body['model']==original['model']
    assert (body.get('reasoning',{}).get('effort') or body.get('reasoning_effort'))=='high'
    assert (body.get('max_output_tokens') or body.get('max_tokens'))==BUDGET
    assert not body.get('tools') and not body.get('previous_response_id')
    assert sha(Path(baseline['case'])/'answer/request.json')==baseline['request_sha256']
    save(out/'repair-request.json',body);save(out/'repair-diagnostics.json',diag)
    save(c/'repair-lineage.json',{'round':round_no,'baseline_case':baseline['case'],'previous_case':str(previous),'previous_answer_sha256':sha(Path(previous)/'answer/answer.txt'),'baseline_request_sha256':baseline['request_sha256'],'original_input_preserved':body[key][0]['content'][:-1]==original[key][0]['content'],'tools':0,'utc':now()})

def call(uid,round_no,slot):
    from .transport import call_saved
    from .slots import slot as family_slot
    out=O/f'round-{round_no}'/FAMILY/uid/'answer'
    with family_slot(Path(PLAN['slot_directory']),FAMILY,CONCURRENCY):
        call_saved(out,PLAN['api'])
def unresolved(c,s):
    import re
    if s.get('status') in ['environment_error','environment_or_adapter_error','execution_timeout','user_stopped','not_checked_user_stopped'] or s.get('oom_killed') or s.get('technical_status')=='verification_environment_error':return True
    ex=c/'executions'/s.get('execution_id','0001')
    logs=tailhead(ex/'stderr.log')+tailhead(ex/'stdout.log')
    return bool(re.search(r'CUDA out of memory|OutOfMemoryError|CUDA_ERROR_OUT_OF_MEMORY|std::bad_alloc|Cannot allocate memory|MemoryError|Resource temporarily unavailable|Failed to create OptiX denoiser|No space left on device',logs,re.I))
def summarize(candidates,round_no,active):
    counts={};newpasses=[];nextids=[];codeids=[];review=[];blocked=[];pending=[]
    for uid in candidates:
        c=O/f'round-{round_no}'/FAMILY/uid;a=read(c/'answer/answer-status.json',{});s=read(c/'execution-status.json',{})
        if not a:state='requesting' if (c/'answer/claim.json').exists() else 'not_sent';pending.append(uid)
        elif retryable(a):state='waiting_upstream_retry';pending.append(uid)
        elif a.get('status')!='answer_complete':state='upstream_or_incomplete';blocked.append(uid)
        elif not s:state='executing' if (c/'execution-started.json').exists() else 'waiting_execution';pending.append(uid)
        elif s.get('technical_status')=='technical_pass':state='technical_pass';newpasses.append(uid)
        elif s.get('status') in ['user_stopped','not_checked_user_stopped']:state='user_stopped';blocked.append(uid)
        elif unresolved(c,s):state='execution_failure_requires_review';review.append(uid);nextids.append(uid)
        else:state='technical_failure';codeids.append(uid);nextids.append(uid)
        counts[state]=counts.get(state,0)+1
    return {'round':round_no,'utc':now(),'selected':len(candidates),'counts':counts,'newly_recovered':newpasses,'remaining_failures':nextids,'remaining_code_failures':codeids,'execution_attribution_requires_review':review,'blocked_not_counted_as_code_failure':blocked,'pending':pending,'active_answer_pids':[p.pid for p,fh in active.values()]}

class AdoptedChild:
    def __init__(self,claim):self.pid=claim['pid'];self.birth=str(claim['birth'])
    def poll(self):
        try:
            fields=(Path('/proc')/str(self.pid)/'stat').read_text().rsplit(')',1)[1].split()
            return None if fields[0]!='Z' and fields[19]==self.birth else 0
        except OSError:return 0
def adopt_children(candidates,n):
    result={}
    for uid in candidates:
        out=O/f'round-{n}'/FAMILY/uid/'answer'
        if (out/'claim.json').exists() and not (out/'answer-status.json').exists():
            child=AdoptedChild(read(out/'claim.json'))
            if child.poll() is None:result[uid]=(child,(out/'adapter.log').open('ab'))
    return result

def manager():
    with (O/'manager.lock').open('a') as manager_lock:
        fcntl.flock(manager_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return manager_locked()

def manager_locked():
    save(O/'identity.json',{'pid':os.getpid(),'birth':Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()[19],'script':str(Path(__file__).resolve()),'cwd':str(Path.cwd()),'utc':now()})
    recovered=set();blocked_all=set();candidates=[x['uid'] for x in PLAN['cases']];previous={x['uid']:Path(x['case']) for x in PLAN['cases']};rounds=[]
    for n in range(1,4):
        if not candidates:break
        save(O/f'round-{n}'/'selected.json',candidates);active=adopt_children(candidates,n);status=summarize(candidates,n,active)
        while not (O/'STOP').exists():
            for uid,(p,fh) in list(active.items()):
                if p.poll() is not None:
                    fh.close();del active[uid]
                    out=O/f'round-{n}'/FAMILY/uid/'answer'
                    if not (out/'answer-status.json').exists():save(out/'answer-status.json',{'status':'upstream_unknown' if (out/'claim.json').exists() else 'adapter_error','usage_gap':True,'reason':'child exited without terminal status','utc':now()})
            control=read(O/'transport-control.json',{'not_before':0,'seen_failures':[],'probe_only':True});seen=set(control['seen_failures'])
            for uid in candidates:
                out=O/f'round-{n}'/FAMILY/uid/'answer';a=read(out/'answer-status.json',{})
                fingerprint=str(out)+':'+str(a.get('utc'))
                if retryable(a) and fingerprint not in seen:
                    seen.add(fingerprint);delay=600
                    try:delay=max(delay,float(a.get('retry_after') or 0))
                    except ValueError:
                        try:delay=max(delay,email.utils.parsedate_to_datetime(a['retry_after']).timestamp()-time.time())
                        except Exception:pass
                    control.update(not_before=max(control['not_before'],time.time()+delay),probe_only=True,probe_case=None,last_failure={'uid':uid,'status':a.get('status'),'http_status':a.get('http_status'),'utc':a.get('utc')})
            control['seen_failures']=sorted(seen)
            if control.get('probe_case'):
                pa=read(Path(control['probe_case'])/'answer-status.json',{})
                if pa.get('status')=='answer_complete' and time.time()>=control['not_before']:control.update(probe_only=False,not_before=0,probe_case=None)
            save(O/'transport-control.json',control)
            for uid in candidates:
                if len(active)>=(1 if control['probe_only'] else CONCURRENCY) or time.time()<control['not_before']:break
                out=O/f'round-{n}'/FAMILY/uid/'answer'
                if uid not in active and (out/'claim.json').exists() and not (out/'answer-status.json').exists():
                    cl=read(out/'claim.json');proc=Path('/proc')/str(cl.get('pid',0))
                    alive=False
                    try:alive=proc.joinpath('stat').read_text().rsplit(')',1)[1].split()[19]==str(cl.get('birth'))
                    except OSError:pass
                    if not alive:
                        save(out/'answer-status.json',{'status':'upstream_unknown','usage_gap':True,'reason':'orphaned durable claim; no resend','utc':now()})
                        continue
                if uid in active:continue
                a=read(out/'answer-status.json',{})
                if retryable(a):
                    history=out.parent/'transport-attempts';history.mkdir(exist_ok=True);archive=history/f'{len(list(history.iterdir()))+1:03d}'
                    hashes={str(f.relative_to(out)):sha(f) for f in out.rglob('*') if f.is_file()};out.rename(archive);assert all(sha(archive/k)==v for k,v in hashes.items());save(archive/'archive-hashes.json',hashes);out.mkdir();save(out.parent/'transport-retry-lineage.json',{'previous_attempt':str(archive),'not_a_new_technical_repair_round':True,'hash_readback_verified':True,'utc':now()})
                elif (out/'answer-status.json').exists() or (out/'claim.json').exists():continue
                prepare(uid,n,previous[uid]);fh=(out/'adapter.log').open('ab');p=subprocess.Popen([sys.executable,'-uB','-m','vcbench.repair.runner',str(O),'call',uid,str(n),str(len(active))],stdout=fh,stderr=fh,cwd=O);active[uid]=(p,fh)
                if control['probe_only']:control['probe_case']=str(out);save(O/'transport-control.json',control)
            status=summarize(candidates,n,active);status.update(recovered_before_round=len(recovered),cumulative_recovered=len(recovered|set(status['newly_recovered'])),max_repair_rounds=3,max_answer_concurrency=CONCURRENCY,baseline_total=TOTAL)
            save(O/f'round-{n}'/'summary.json',status);save(O/'status.json',dict(status,state='WAITING_UPSTREAM_COOLDOWN' if time.time()<control['not_before'] else 'RUNNING',transport_not_before=control['not_before'],completed_rounds=rounds))
            if not status['pending'] and not active:break
            time.sleep(5)
        if (O/'STOP').exists():save(O/'status.json',dict(status,state='PAUSED'));return
        rounds.append(status);recovered.update(status['newly_recovered']);blocked_all.update(status['blocked_not_counted_as_code_failure']);candidates=status['remaining_failures'];previous={uid:O/f'round-{n}'/FAMILY/uid for uid in candidates}
    baseline_unchanged=all(sha(Path(x['case'])/'answer/answer.txt')==x['answer_sha256'] and sha(Path(x['case'])/'answer/request.json')==x['request_sha256'] for x in PLAN['cases'])
    save(O/'status.json',{'state':'COMPLETED','utc':now(),'rounds':rounds,'baseline_total':TOTAL,'recovered_uids':sorted(recovered),'cumulative_recovered':len(recovered),'remaining_failures':candidates,'remaining_code_failures':rounds[-1]['remaining_code_failures'] if rounds else [],'execution_attribution_requires_review':rounds[-1]['execution_attribution_requires_review'] if rounds else [],'blocked_not_counted_as_code_failure':sorted(blocked_all),'baseline_answer_and_request_hashes_unchanged':baseline_unchanged,'max_repair_rounds':3})
if __name__=='__main__':
    if len(sys.argv)>2 and sys.argv[2]=='call':call(sys.argv[3],int(sys.argv[4]),int(sys.argv[5]))
    elif len(sys.argv)>2 and sys.argv[2]=='preflight':
        for x in PLAN['cases']:prepare(x['uid'],1,x['case'])
        assert all(sha(Path(x['case'])/'answer/answer.txt')==x['answer_sha256'] and sha(Path(x['case'])/'answer/request.json')==x['request_sha256'] for x in PLAN['cases'])
        save(O/'offline-tests.json',{'selected':TOTAL,'request_previews':TOTAL,'max_possible_model_calls':TOTAL*3,'no_live_requests_during_test':True,'original_requests_and_answers_hashed':True,'execution_results_separate_from_baseline':True,'utc':now()})
        print('Request previews verified, no API calls:',FAMILY,TOTAL)

    else:
        try:manager()
        except Exception as e:save(O/'error.json',{'utc':now(),'error':repr(e)});raise
