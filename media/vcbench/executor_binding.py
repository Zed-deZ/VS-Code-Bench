"""Original generation engine + explicit original editing contract deployment.

No author model invocation, scoring, historical solutions, or hidden materials.
"""
from pathlib import Path
from fractions import Fraction
import ast,copy,hashlib,importlib.util,json,os,shutil,sys,textwrap
ROOT=Path(os.environ['VCBENCH_CASE_RUNTIME']).resolve()
sys.path.insert(0,str(ROOT/'source'))
os.environ['VCB_FFMPEG']=str(ROOT/'bin/ffmpeg')
os.environ['VCB_FFPROBE']=str(ROOT/'bin/ffprobe')
os.environ['VCB_SKILLS_ROOT']=str(ROOT/'original-generation/generation/references/remotion-skills')
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
engine=load('original_executor',ROOT/'source/executor.py');engine.ROOT=ROOT;engine.OLD=ROOT/'resources';engine.MODEL=os.environ['VCBENCH_MODEL'];engine.MODEL_EFFORT=os.environ.get('VCBENCH_EFFORT','provider-default')
media=load('original_retrieval',ROOT/'source/retrieval.py')
from .media_validation import install_validation, bind_validation_source
install_validation(engine, ROOT/'source/executor.py')
from author import author_class
Generation=author_class(engine)
RUNTIME=json.loads((ROOT/'runtime.json').read_bytes())
META=json.loads((ROOT/'infrastructure/media-metadata.json').read_bytes()) if (ROOT/'infrastructure/media-metadata.json').exists() else {}
def filehash(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

# Editing has a different submission schema. Keep the original generation source
# immutable, and bind its common freeze/execute mechanics in this separate adapter.
src=(ROOT/'source/executor.py').read_text();tree=ast.parse(src)
cls=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=='Author')
node=next(x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name=='submit')
method=bind_validation_source(textwrap.dedent(ast.get_source_segment(src,node)))
old="""if (metadata['width'], metadata['height'], metadata['fps'], metadata['frames'], metadata['codec'], metadata['has_audio']) != (1280, 720, '24/1', self.frame_count, 'h264', False):
                raise ValueError('Encoded video does not match the frozen output specification')
            if metadata['pixel_format'] != 'yuv420p' or abs(metadata['duration'] - self.duration) > 1 / 24:
                raise ValueError('Encoded pixel format or duration differs from the frozen specification')"""
new="""record['editing_output_checks'] = self.check_editing_output(metadata)
            if not all(record['editing_output_checks'].values()):
                raise ValueError('Encoded video differs from the frozen public editing output specification')"""
assert method.count(old)==1
method=method.replace(old,new).replace("self.frame_count, timeout=execution_left)","metadata['frames'], fps=float(Fraction(metadata['fps'])), timeout=execution_left)")
ns={**vars(engine),'Fraction':Fraction};exec(compile(method,'<editing-contract-deployment>','exec'),ns)

class Editing(engine.Author):
    native_submit=ns['submit']
    def __init__(self,record,directory):
        self.public=record['task'];self.original_inputs=[]
        for x in self.public['inputs']:
            source=Path(x['path']);assert filehash(source)==x['sha256']
            meta=META[str(source.relative_to(ROOT/'public-inputs'))]
            self.original_inputs.append({'asset_id':x['asset_id'],'runtime_path':'/assets/'+source.name,'sha256':x['sha256'],'original_sha256':x['sha256'],'role':x['role'],'origin':'original selected package public input','provenance':{'archive_member':x['original_archive_path'],'archive_url':x.get('archive_url'),'original_member':x.get('archive_member')},'media':meta,'temporal_correspondence':'Original package bytes and timing retained; inspect actual pixels and masks before use.','original_bytes_retained':True})
        primary=next((x for x in self.original_inputs if x['role']=='source_video'),None)
        timing=primary or next(x for x in self.original_inputs if x['media']['kind']=='video')
        self.target=timing['media'];self.target_audio=bool(primary and primary['media'].get('has_audio'))
        task={'id':self.public['sample_id'],'prompt':self.public['instruction'],'expected_frame_count':self.target['frames']}
        super().__init__(task,RUNTIME,None,None,filehash(ROOT/'tasks.json'),directory=directory,experiment_config=engine.read(ROOT/'editing-deployment.json'),prompt_modules=ROOT/'editing-prompts')
        self.frame_count=self.target['frames'];self.duration=self.target['duration'];self.fps=float(Fraction(self.target['fps']))
        for x in self.public['inputs']:shutil.copyfile(x['path'],self.assets_dir/Path(x['path']).name)
        self.assets=copy.deepcopy(self.original_inputs);engine.save(self.root/'registered-assets.json',self.assets)
        self.tools.append(engine.tool('observe_input','Inspect actual original public input pixels, with fixed stills and chronological motion sequences for videos. Original frames/masks are not inferred from filenames.',{'asset_id':{'type':'string'}}))
        self.tools=[t for t in self.tools if t['name'] not in {'search_assets','download_asset'}]
        for t in self.tools:
            if t['name']=='read_documents':t['description']='Read registered environment and original framework contracts. No skills or hidden material.'
            if t['name']=='submit':t['description']='Submit the exact source object from original 07-execution-contract.md as submission_json. The bridge binds its implicit output path to task-data; no added action field is required. Complete source is frozen and rebuilt offline; actual feedback is returned.'
        self.update(route='original-editing-contract-codex-cli')
    def documentation_index(self):
        return {'runtime:environment.md':ROOT/'source/runtime-docs/environment.md','runtime:framework-contracts.md':ROOT/'source/runtime-docs/interfaces.md','runtime:interfaces.md':ROOT/'source/runtime-docs/interfaces.md'}
    def write_project(self,directory,files):
        # Original editing contract allows any number of complete text files.
        if not isinstance(files,dict) or not files:raise ValueError('Complete source files are required')
        directory.mkdir(parents=True);directory.chmod(0o777);hashes={}
        for name,content in files.items():
            rel=engine.safe_relative(name)
            if not isinstance(content,str):raise ValueError('Every file must be complete text')
            p=directory/rel;p.parent.mkdir(parents=True,exist_ok=True)
            for folder in [p.parent,*p.parent.parents]:
                if folder==directory.parent:break
                folder.chmod(0o777)
            p.write_text(content,encoding='utf-8');p.chmod(0o666);hashes[name]=engine.sha(content)
        self.dependency_links(directory);return hashes
    def packet(self):
        primary=next((x for x in self.original_inputs if x['role']=='source_video'),None)
        env=super().packet()['environment_manifest'];env['execution_host']='Configured Docker runtime; see the run runtime manifest'
        return {'public_task_id':self.public['sample_id'],'original_instruction':self.public['instruction'],'source_video_attachment':primary['runtime_path'] if primary else 'No complete RGB source supplied','input_video_path':primary['runtime_path'] if primary else None,'mask_video_path':next((x['runtime_path'] for x in self.original_inputs if 'mask' in x['role']),None),'public_input_manifest':copy.deepcopy(self.original_inputs),'input_observations':'Use observe_input for actual original pixels before relying on any input. Fixed timestamped observations are provided.','width':self.target['width'],'height':self.target['height'],'fps':self.target['fps'],'frame_count':self.target['frames'],'audio_rule':'Preserve original source audio; no audio when no source audio is supplied.','output_path':'/work/video.mp4','method_spec':None,'temporal_constraints':{'source_time_base':self.target.get('time_base'),'preserve_source_timing':True},'preserve_regions':'Preserve all content not requested to change in the original instruction.','public_asset_manifest':copy.deepcopy(self.original_inputs),'environment_manifest':json.dumps(env,ensure_ascii=False),'network_policy':'offline','auxiliary_model_policy':'disabled','iteration_policy':'none','editing_round':1,'predecessor_round':None,'output_spec':{'width':self.target['width'],'height':self.target['height'],'fps':self.target['fps'],'frame_count':self.target['frames'],'duration_seconds':self.duration,'codec':'h264','pixel_format':'yuv420p','audio':'preserve source' if self.target_audio else 'none'},'timebase_spec':'Retain the original source presentation timing and rational frame rate.','preparation_budget':json.dumps(self.profile['preparation_budget']),'preview_spec':json.dumps(self.profile['preview_spec']),'execution_budget':json.dumps(self.profile['formal_execution_budget']),'feedback_spec':json.dumps({**self.profile['formal_feedback_spec'],'still_indices':[round(i*(self.frame_count-1)/8) for i in range(9)],'clip_starts_seconds':[i*(self.duration-min(2,self.duration))/2 for i in range(3)]}),'stop_rule':'Finish the last formal attempt, including failure; retain all attempts. No resampling or old-result substitution.','public_history':'Fresh independent answer; no prior author solutions or scores.','active_input_version':engine.sha(json.dumps(self.original_inputs,sort_keys=True)),'attempt':1,'max_submissions':None,'freeze_group_id':'video_editing:'+self.public['sample_id']}
    def prompt(self):
        import jsonschema
        packet=self.packet();jsonschema.validate(packet,engine.read(ROOT/'editing-prompts/task-data.schema.json'))
        names=engine.read(ROOT/'editing-prompts/manifest.json')['default_prompt_files']
        text='\n\n'.join((ROOT/'editing-prompts'/x).read_text() for x in names)
        text+='\n\nPublic task-data.json:\n'+json.dumps(packet,ensure_ascii=False,indent=2)
        engine.save(self.root/'task-data.json',packet);engine.save(self.root/'tools.json',self.tools)
        (self.root/'author-prompt.txt').write_text(text,encoding='utf-8')
        self.update(author_prompt_sha256=engine.sha(text),task_packet_sha256=engine.sha(json.dumps(packet,sort_keys=True)))
        return text
    def check_editing_output(self,m):
        return {'h264':m['codec']=='h264','yuv420p':m['pixel_format']=='yuv420p','dimensions':(m['width'],m['height'])==(self.target['width'],self.target['height']),'frame_count':m['frames']==self.target['frames'],'fps':Fraction(m['fps'])==Fraction(self.target['fps']),'duration':abs(m['duration']-self.duration)<=1/self.fps,'audio_presence':m['has_audio']==self.target_audio}
    def submit(self,submission_json):
        # Original author JSON is saved byte-for-byte, with transparent envelope
        # binding separate from the native common executor input.
        n=len(self.state['formal_submissions']);p=self.root/'original-editing-submissions'/f'{n:04d}.json';p.parent.mkdir(exist_ok=True);p.write_text(submission_json,encoding='utf-8')
        try:
            data=engine.loads(submission_json);data.setdefault('action','submit');data.setdefault('output_path','/work/video.mp4')
            return self.native_submit(json.dumps(data,ensure_ascii=False))
        except (ValueError,TypeError):return self.native_submit(submission_json)
    def invoke(self,name,args):
        if name=='observe_input':
            a=next(x for x in self.assets if x['asset_id']==args['asset_id']);p=self.assets_dir/Path(a['runtime_path']).name
            if a['media']['kind']=='image':obs=list(self.image_observation(p,'Original public input '+a['runtime_path']+'; role='+a['role']))
            else:
                _,obs=self.video_observations(p,self.root/'input-observations'/f"{a['asset_id']}-{len(self.state['tool_calls'])}",a['media']['frames'],fps=float(Fraction(a['media']['fps'])))
            return {'asset_id':a['asset_id'],'sha256':a['sha256'],'role':a['role']},obs
        return super().invoke(name,args)
    def feedback_text(self,answer):
        vals={'attempt':len(self.state['formal_submissions']),'max_submissions':None,'public_task_id':self.public['sample_id'],'execution_status':answer.get('status'),'execution_error':answer.get('error') or answer.get('execution',{}).get('log_tail'),'output_video_attachment':answer.get('video'),'frame_attachments':'Actual encoded frames follow as images','motion_clip_attachment':'Actual consecutive timestamped frame sequences follow','previous_submission':answer.get('submission_id'),'previous_asset_manifest':self.assets,'attempt_history':[{k:s.get(k) for k in ['id','status','error']} for s in self.state['formal_submissions']],'freeze_manifest':answer.get('source_hashes'),'budget_status':self.state.get('consumption'),'active_input_version':self.packet()['active_input_version'],'observation_manifest':answer.get('observations'),'next_action':'revise'}
        text=(ROOT/'editing-prompts/05-feedback.md').read_text()
        for k,v in vals.items():text=text.replace('{'+k+'}',json.dumps(v,ensure_ascii=False))
        return text

def make_author(record,directory,resume=False):
    if record['kind']=='editing':
        assert not resume,'Editing continuation needs its own original state binding'
        from .editing_binding import make_author as make_editing
        return make_editing(record,directory)
    return Generation(record['task'],RUNTIME,None,media,filehash(ROOT/'tasks.json'),directory=directory,experiment_config=engine.read(ROOT/'generation-experiment.json'),prompt_modules=ROOT/'original-generation/prompt/modules',resume=resume)
