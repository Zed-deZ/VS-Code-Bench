from pathlib import Path
import json,hashlib,os,datetime,subprocess,re,uuid
ROOT=Path(os.environ["VCBENCH_REPAIR_INPUTS"]).resolve()
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def save(p,obj):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
 tmp=p.with_name(p.name+'.tmp-'+str(os.getpid())+'-'+uuid.uuid4().hex);tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n');os.replace(tmp,p)
def read(p):return json.loads(Path(p).read_text())
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for chunk in iter(lambda:f.read(4*1024*1024),b''):h.update(chunk)
 return h.hexdigest()
def digest_bytes(b):return hashlib.sha256(b).hexdigest()

def case_dir(uid):return ROOT/"prepared"/uid.replace(":","__")
def check(cmd,**kw):return subprocess.run(cmd,check=True,capture_output=True,text=True,**kw).stdout
CONFIG=read(Path(os.environ["VCBENCH_REPAIR_RUNTIME"]))
from .parser import parser as parse_answer
