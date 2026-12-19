from pathlib import Path
import json
def read(p,default=None):
    try:return json.loads(Path(p).read_text())
    except FileNotFoundError:return default

def tailhead(p):
    p=Path(p)
    if not p.exists():return ''
    with p.open('rb') as f:
        a=f.read(12000)
        if p.stat().st_size>30000:f.seek(-18000,2);return (a+b'\n[Middle of long log omitted]\n'+f.read()).decode(errors='replace')
        return (a+f.read()).decode(errors='replace')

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
