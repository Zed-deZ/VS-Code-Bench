from .common import *
from .gpu import acquire,command
import time,fcntl,threading

def wait_process(process,timeout,stopping,on_stop):
 deadline=time.monotonic()+timeout;reason=None
 while process.poll() is None:
  if stopping():reason='user_stopped';break
  if time.monotonic()>=deadline:reason='execution_timeout';break
  time.sleep(0.25)
 if reason:
  on_stop()
  try:process.wait(timeout=15)
  except subprocess.TimeoutExpired:process.kill();process.wait(timeout=10)
 return process.returncode,reason

def execute(family,uid,run,stopping,timeout=None):
 case=run/family/uid.replace(':','__');answer=case/'answer';case.mkdir(parents=True,exist_ok=True)
 lock=open(case/'execution.lock','a+')
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:lock.close();return
 lease=None;name=None;verify_name=None
 try:
  if (case/'execution-started.json').exists() or (case/'execution-status.json').exists():return
  if not (answer/'answer-status.json').exists() or read(answer/'answer-status.json')['status']!='answer_complete':return
  status=read(answer/'answer-status.json');assert sha(answer/'answer.txt')==status['answer_sha256']
  meta=read(case_dir(uid)/'prepared.json')
  try:files,script=parse_answer((answer/'answer.txt').read_text())
  except Exception as ex:save(case/'execution-status.json',{'status':'answer_format_error','reason':str(ex),'utc':now()});return
  for a in meta['assets']:assert sha(case_dir(uid)/a['local'])==a['sha256'],'Original material changed'
  while not stopping():
   g,lease=acquire()
   if g:break
   time.sleep(2)
  if not lease or stopping():return
  ex=case/'executions/0001';workspace=ex/'workspace';workspace.mkdir(parents=True,exist_ok=False)
  material_paths=[workspace/Path(a['runtime']).relative_to('/workspace') for a in meta['assets']]
  for relative,content in files.items():
   target=workspace/relative
   if any(target==asset or target in asset.parents or asset in target.parents for asset in material_paths):raise ValueError('Code collides with read-only input path')
   target.parent.mkdir(parents=True,exist_ok=True);target.write_text(content)
  (workspace/'output').mkdir(exist_ok=True)
  start=ex/'start.sh';start.write_text(script)
  for asset in material_paths:asset.parent.mkdir(parents=True,exist_ok=True)
  name='vcb-final-'+digest_bytes((str(run)+family+uid).encode())[:20]
  cmd=command(name,workspace,g,assets=[(case_dir(uid)/a['local'],a['runtime']) for a in meta['assets']],extra_mounts=[(start,'/execution/start.sh')],image=CONFIG['image_id'])+['bash','/execution/start.sh']
  started={'pid':os.getpid(),'birth':Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()[19],'utc':now(),'container':name,'gpu':g,'execution_id':'0001','answer_sha256':sha(answer/'answer.txt'),'run_sha256':sha(start),'code_sha256':{p:digest_bytes(c.encode()) for p,c in files.items()}}
  with open(case/'execution-started.json','x') as f:json.dump(started,f,indent=2);f.flush();os.fsync(f.fileno())
  save(ex/'started.json',started);save(ex/'docker-command.json',cmd)
  began=time.monotonic()
  with open(ex/'stdout.log','wb') as out,open(ex/'stderr.log','wb') as err:
   p=subprocess.Popen(cmd,stdout=out,stderr=err)
   code,reason=wait_process(p,CONFIG['execution_timeout_seconds'] if timeout is None else timeout,stopping,lambda:subprocess.run(['docker','kill',name],capture_output=True,timeout=20))
  inspected=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=30)
  state={};ci={}
  # Release GPU as soon as the execution container is stopped; verification is CPU-only.
  if lease:lease.close();lease=None
  if inspected.returncode==0:
   ci=json.loads(inspected.stdout)[0];state=ci['State'];save(ex/'container-state.json',{'State':state,'Image':ci['Image'],'HostConfig':{k:ci['HostConfig'].get(k) for k in ['NanoCpus','Memory','MemorySwap','PidsLimit','Devices','NetworkMode']}})
  status=reason or ('execution_success' if code==0 else 'code_execution_failed')
  if inspected.returncode or state.get('Error'):status='environment_error'
  result={'status':status,'exit_code':code,'duration_seconds':time.monotonic()-began,'utc':now(),'execution_id':'0001','oom_killed':state.get('OOMKilled',False),'attribution':'undetermined' if status in ['code_execution_failed','environment_error'] else None}
  contract=dict(meta['contract']);contract.update(original_instruction=meta['original_instruction'],verification_policy=read(ROOT/'config/verification-policy.json'),execution_status=status);save(ex/'contract.json',contract)
  if reason=='user_stopped':verification={'status':'not_checked_user_stopped','errors':[]}
  elif (workspace/Path(contract['output']).relative_to('/workspace')).is_file():
   verifier=Path(__file__).with_name('verify.py')
   if not verifier.exists():verifier=Path(__file__).with_name('verify.py')
   verify_name=name+'-verify'
   vc=['docker','run','--name',name+'-verify','--network','none','--cpus','4','--memory','8g','--user',str(os.getuid())+':'+str(os.getgid()),'--mount','type=bind,src='+str(workspace)+',dst=/workspace,readonly','--mount','type=bind,src='+str(ex/'contract.json')+',dst=/verification/contract.json,readonly','--mount','type=bind,src='+str(verifier)+',dst=/verification/verify.py,readonly',CONFIG['image_id'],'python','-I','/verification/verify.py']
   with open(ex/'verify.stdout','wb') as out,open(ex/'verify.stderr','wb') as err:
    v=subprocess.Popen(vc,stdout=out,stderr=err);vcode,vstop=wait_process(v,1250,stopping,lambda:subprocess.run(['docker','kill',name+'-verify'],capture_output=True,timeout=20))
   try:verification=json.loads((ex/'verify.stdout').read_text()) if vcode==0 else {'status':'verification_environment_error','errors':[vstop or 'verifier process failed']}
   except Exception:verification={'status':'verification_environment_error','errors':['invalid verifier report']}
   cleanup_container(name+'-verify',ex)
  else:verification={'status':'technical_fail','errors':['Output video missing']}
  save(ex/'technical.json',verification);result.update(technical_status=verification['status'],technical_errors=verification.get('errors',[]),technical_warnings=verification.get('warnings',[]))
  save(ex/'status.json',result);save(case/'execution-status.json',result)
 except Exception as ex:
  save(case/'execution-status.json',{'status':'environment_or_adapter_error','error_type':type(ex).__name__,'reason':str(ex),'attribution':'undetermined','utc':now()})
 finally:
  try:
   for container in [verify_name,name]:
    if not container:continue
    try:
     p=subprocess.run(['docker','inspect',container,'--format','{{.State.Running}}'],capture_output=True,text=True,timeout=20)
     if p.returncode==0 and p.stdout.strip()=='true':subprocess.run(['docker','kill',container],capture_output=True,timeout=20)
     subprocess.run(['docker','rm',container],capture_output=True,timeout=20)
    except (OSError,subprocess.SubprocessError):pass
  finally:
   if lease:lease.close()
   lock.close()

def cleanup_container(name,ex):
 try:
  p=subprocess.run(['docker','rm',name],capture_output=True,text=True,timeout=30)
  if p.returncode:save(ex/'cleanup-warning.json',{'returncode':p.returncode,'stderr':p.stderr})
 except subprocess.TimeoutExpired:save(ex/'cleanup-warning.json',{'error':'Docker cleanup timeout; result preserved'})
