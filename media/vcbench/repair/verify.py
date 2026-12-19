# Runs in a clean verification container, never imports model code.
import json,subprocess,hashlib,sys,os,math
from pathlib import Path
from fractions import Fraction
workspace=Path('/workspace');contract=json.loads(Path('/verification/contract.json').read_text())
errors=[];facts={};files=[]
def digest(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def safe(p):
 p=Path(p)
 if not str(p).startswith('/workspace/'):raise ValueError('Output outside workspace')
 if any(x.is_symlink() for x in [p,*p.parents]) or not p.is_file():raise ValueError('Output missing or symbolic link: '+str(p))
 return p
try:
 video=safe(contract['output'])
 p=subprocess.run(['ffprobe','-v','error','-count_frames','-show_streams','-show_format','-of','json',str(video)],capture_output=True,text=True,timeout=300)
 if p.returncode:raise ValueError('ffprobe failed: '+p.stderr[-1000:])
 metadata=json.loads(p.stdout);v=next((x for x in metadata.get('streams',[]) if x.get('codec_type')=='video'),None)
 if v is None:raise ValueError('Output file contains no video stream')
 facts={'width':v['width'],'height':v['height'],'fps':v.get('avg_frame_rate'),'frames':int(v.get('nb_read_frames',0)),'duration':float(v.get('duration',metadata['format']['duration'])),'codec':v['codec_name'],'pixel_format':v.get('pix_fmt'),'has_audio':any(x['codec_type']=='audio' for x in metadata['streams'])}
 for k in ['width','height','frames','codec','pixel_format']:
  if contract.get(k) is not None and facts[k]!=contract[k]:errors.append(k+' differs: '+str(facts[k])+' != '+str(contract[k]))
 if contract.get('fps') and Fraction(facts['fps'])!=Fraction(contract['fps']):errors.append('fps differs')
 if contract.get('duration') is not None and abs(facts['duration']-contract['duration'])>1/float(Fraction(contract['fps']))+0.00001:errors.append('duration differs')
 if contract['audio']=='present' and not facts['has_audio']:errors.append('source audio missing')
 if contract['audio']=='absent' and facts['has_audio']:errors.append('unexpected audio')
 p=subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','2','-i',str(video),'-map','0:v','-map','0:a?','-f','null','-'],capture_output=True,text=True,timeout=900)
 facts['full_decode_exit']=p.returncode;facts['decode_stderr']=p.stderr[-4000:]
 if p.returncode:errors.append('full video/audio decoding failed')
 files.append({'path':str(video),'bytes':video.stat().st_size,'sha256':digest(video)})
 for name in contract['attachments']:
  a=safe(name);value=json.loads(a.read_text())
  if contract.get('assembly') or contract.get('ordering'):
   if not isinstance(value,dict) or not isinstance(value.get('segments'),list) or not value['segments']:errors.append('Invalid segments manifest')
   else:
    previous=0.0;used=[]
    if len(value['segments'])!=contract['segment_count']:errors.append('Incorrect segment count')
    for seg in value['segments']:
     try:
      lo,hi=map(float,seg['output']);sl,sh=map(float,seg['source_range'])
      assert abs(lo-previous)<0.05 and hi>lo and sh>sl and abs((hi-lo)-(sh-sl))<0.1 and isinstance(seg['source'],str)
      sid=seg['source'];used.append(sid)
      assert sid in contract['source_durations'],'Unknown source clip'
      tolerance=1/float(Fraction(contract['source_fps'][sid]))+0.001
      assert all(math.isfinite(x) for x in [lo,hi,sl,sh])
      assert abs(sl)<tolerance and abs(sh-contract['source_durations'][sid])<tolerance,'Clip not used in full'
      previous=hi
     except Exception:errors.append('Invalid manifest segment');break
    if len(set(used))!=len(used):errors.append('Repeated source clip')
    if contract.get('ordering') and set(used)!=set(contract['source_durations']):errors.append('Not every clip used once')
    if abs(previous-facts['duration'])>0.15:errors.append('Manifest end differs from video duration')
  files.append({'path':str(a),'bytes':a.stat().st_size,'sha256':digest(a)})
except Exception as ex:errors.append(str(ex) or type(ex).__name__)
strict=list(errors);warnings=[]
policy=contract.get('verification_policy',{})
if 'fps differs' in errors and facts.get('full_decode_exit')==0:
 import re
 if not re.search(policy.get('strict_original_instruction_pattern',r'(?!)'),contract.get('original_instruction',''),re.I):
  try:
   expected=Fraction(contract['fps']);actual=Fraction(facts['fps']);count=int(facts['frames'])
   relative=abs(actual-expected)/expected;drift=count*abs(expected/actual-1)
   if relative<=Fraction(policy['relative_fps_error_max']) and drift<Fraction(policy['cumulative_drift_in_expected_frames_max_exclusive']):
    errors.remove('fps differs');warnings.append({'kind':'fps_minor_deviation','relative_error':str(relative),'drift_frames':str(drift)})
  except (KeyError,ValueError,ZeroDivisionError):pass
print(json.dumps({'status':'technical_pass' if not errors else 'technical_fail','errors':errors,'strict_status':'technical_pass' if not strict else 'technical_fail','strict_errors':strict,'warnings':warnings,'media':facts,'files':files},ensure_ascii=False,indent=2))
