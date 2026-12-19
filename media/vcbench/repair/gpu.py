from .common import *
import fcntl,shutil,time

def inventory():
 rows=check(['nvidia-smi','--query-gpu=index,uuid,pci.bus_id,name','--format=csv,noheader']).splitlines()
 return [dict(zip(['index','uuid','pci','name'],[x.strip() for x in row.split(',')])) for row in rows]
def occupied():
 found=set()
 names=check(['docker','ps','-q']).split()
 if names:
  containers=json.loads(check(['docker','inspect',*names]))
  for c in containers:
   for d in c['HostConfig'].get('Devices') or []:
    m=re.fullmatch('/dev/nvidia(\d+)',d['PathOnHost'])
    if m:found.add(m.group(1))
   for d in c['HostConfig'].get('DeviceRequests') or []:
    if not d.get('DeviceIDs') and d.get('Count',0):found.update(g['index'] for g in inventory())
    for i in d.get('DeviceIDs') or []:found.add(i)
 apps=check(['nvidia-smi','--query-compute-apps=gpu_uuid','--format=csv,noheader']).splitlines()
 found.update(x.strip() for x in apps if x.strip())
 return found
def acquire():
 lockdir=Path(CONFIG['gpu_lock_directory']);lockdir.mkdir(exist_ok=True)
 used=occupied()
 for g in inventory():
  if 'A10' not in g['name'] or g['index'] in used or g['uuid'] in used:continue
  handle=open(lockdir/('gpu-'+g['index']+'.lock'),'a+')
  try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:handle.close();continue
  latest=occupied()
  if g['index'] in latest or g['uuid'] in latest:handle.close();continue
  return g,handle
 return None,None
def devices(g):
 result=['/dev/nvidia'+g['index'],'/dev/nvidiactl','/dev/nvidia-uvm','/dev/nvidia-modeset']
 if Path('/dev/nvidia-uvm-tools').exists():result.append('/dev/nvidia-uvm-tools')
 pci=g['pci'].lower()[-12:]
 for p in Path('/sys/class/drm').iterdir():
  if not re.fullmatch(r'(card\d+|renderD\d+)',p.name):continue
  target=(p/'device').resolve().name.lower()
  if target==pci and Path('/dev/dri',p.name).exists():result.append('/dev/dri/'+p.name)
 return result
def command(name,workspace,g,assets=(),image=None,network=False,extra_mounts=()):
 if network:raise ValueError('Offline v2 execution requires network isolation')
 if image is None:image=CONFIG['image_id']
 args=['docker','run','--name',name,'--cpus','16','--memory','64g','--memory-swap','64g','--pids-limit','2048','--shm-size','4g','--user',str(os.getuid())+':'+str(os.getgid()),'--workdir','/workspace','--mount','type=bind,src='+str(workspace)+',dst=/workspace','--mount','type=bind,src='+CONFIG['gpu_driver_library_directory']+',dst=/opt/nvidia,readonly']
 args+=['--network','none']
 extra_mounts=list(extra_mounts)+[(Path(CONFIG['nvoptix_path']),'/usr/share/nvidia/nvoptix.bin')]
 for dev in devices(g):args+=['--device',dev]
 for k,v in {'CUDA_VISIBLE_DEVICES':g['uuid'],'NVIDIA_VISIBLE_DEVICES':g['uuid'],'NVIDIA_DRIVER_CAPABILITIES':'all','PYTHONDONTWRITEBYTECODE':'1','OMP_NUM_THREADS':'16','OPENBLAS_NUM_THREADS':'16','HOME':'/home/runner','PUPPETEER_EXECUTABLE_PATH':'/usr/local/bin/chromium'}.items():args+=['-e',k+'='+v]
 for source,target in assets:args+=['--mount','type=bind,src='+str(source)+',dst='+target+',readonly']
 for source,target in extra_mounts:args+=['--mount','type=bind,src='+str(source)+',dst='+target+',readonly']
 platform=Path('/usr/share/egl/egl_external_platform.d')
 if platform.exists():args+=['--mount','type=bind,src='+str(platform)+',dst='+str(platform)+',readonly']
 return args+[image]
