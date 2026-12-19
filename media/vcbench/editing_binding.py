"""Task-specific path/timing binding of the unchanged seven editing prompt files.

Public input dimensions are not an output-duration cap for assembly/order tasks.
No task solution, chosen clip, golden order or evaluation is supplied here.
"""
from pathlib import Path
from fractions import Fraction
import ast,copy,json,re,shutil,textwrap
from .executor_binding import ROOT,engine,META,Editing as Draft,src,cls,old
from .editing_policy import output_policy
from .media_validation import bind_validation_source

node=next(x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name=='submit')
method=bind_validation_source(textwrap.dedent(ast.get_source_segment(src,node)))
new="""record['editing_output_checks'] = self.check_editing_output(metadata)
            if not all(record['editing_output_checks'].values()):
                raise ValueError('Encoded video differs from the frozen public editing output specification')"""
method=method.replace(old,new)
# The editing schema binds the action and output location outside the submitted JSON.
# Check explicitly supplied values; never add, remove or rewrite model-authored fields.
method=method.replace("if data.get('action') != 'submit':","if data.get('action', 'submit') != 'submit':")
method=method.replace("'preview_log', 'output_path', 'method_report']", "'preview_log', 'method_report']")
method=method.replace("if data['output_path'] != '/work/video.mp4':","if data.get('output_path', self.output_path) != self.output_path:")
method=method.replace("local_output(work, data['output_path'])","local_output(work, self.output_path)")
method=method.replace("'output_path must be /work/video.mp4'","'output_path must equal the frozen public task-data output_path'")
method=method.replace("self.frame_count, timeout=execution_left)","metadata['frames'], fps=float(Fraction(metadata['fps'])), timeout=execution_left)")
def editing_local_output(work,name):
    if name.startswith('/workspace/'):name='/work/'+name[len('/workspace/'):]
    return engine.local_output(work,name)
ns={**vars(engine),'Fraction':Fraction,'local_output':editing_local_output}
exec(compile(method,'<original-editing-common-submit-binding-v2>','exec'),ns)
execute_node=next(x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name=='execute')
exe=textwrap.dedent(ast.get_source_segment(src,execute_node))
exe=exe.replace("'WIDTH': '1280', 'HEIGHT': '720', 'FPS': '24'","'WIDTH': str(self.target['width']), 'HEIGHT': str(self.target['height']), 'FPS': self.target['fps']")
exe=exe.replace("'OUTPUT_PATH': '/work/video.mp4'","'OUTPUT_PATH': self.output_path")
exe=exe.replace("for key, value in environment.items():","if self.dynamic_output:\n            environment.pop('FRAMES', None); environment.pop('DURATION', None)\n        for key, value in environment.items():")
anchor="for item in self.runtime['mounts']:"
assert exe.count(anchor)==1
exe=exe.replace(anchor,"if self.workspace_aliases:\n            cmd += ['--mount', f'type=bind,src={directory},dst=/workspace', '--mount', f'type=bind,src={self.assets_dir},dst=/workspace/materials,readonly']\n        "+anchor)
exec(compile(exe,'<editing-runtime-public-path-binding-v2>','exec'),ns)

class Editing(Draft):
    native_submit=ns['submit']
    execute=ns['execute']
    def __init__(self,record,directory):
        instruction=record['task']['instruction']
        for key, value in output_policy(record['task']).items():
            setattr(self, key, value)
        super().__init__(record,directory)
        for a,x in zip(self.original_inputs,self.public['inputs']):
            a['provenance'].update({k:x[k] for k in ['url','media_transform_id','original_workspace_path','source_path'] if k in x})
            a['provenance']['historical_paths_are_provenance_only']='Use only this task registered runtime path; no additional filesystem access is granted.'
        if '/workspace/materials/' in instruction:
            for a,x in zip(self.original_inputs,self.public['inputs']):
                basename=re.sub(r'^\d+_','',Path(x['original_archive_path']).name)
                assert '/' not in basename and basename not in {'','.','..'}
                target=self.assets_dir/basename
                if not target.exists():shutil.copyfile(x['path'],target)
                assert engine.sha(target.read_bytes())==a['sha256']
                a['runtime_path']='/workspace/materials/'+basename
                a['package_input_filename']=Path(x['original_archive_path']).name
        self.assets=copy.deepcopy(self.original_inputs);engine.save(self.root/'registered-assets.json',self.assets)
        videos=[a['media'] for a in self.assets if a['media']['kind']=='video']
        if self.ordering:self.duration=sum(v['duration'] for v in videos)
        elif self.assembly:
            match=re.search(r'\*\*(\d+)-shot sequence\*\*',instruction)
            assert match,'The required slot count must be directly bound to original public text'
            self.slot_count=int(match.group(1));self.duration=sum(sorted(v['duration'] for v in videos)[:self.slot_count])
        if self.assembly or self.ordering:
            self.frame_count=round(self.duration*float(Fraction(self.target['fps'])))
        self.update(route='public-editing-contract-v1')
    def packet(self):
        p=super().packet()
        p['output_path']=self.output_path
        p['audio_rule']='Preserve original source audio unless the original instruction explicitly changes it; assembly/order audio follows the chosen full source clips.'
        p['timebase_spec']='Use original rational timing. Original task instructions determine clip concatenation or requested temporal edits; an input frame count is not an assembly-output length limit.'
        p['execution_budget']=json.dumps({**self.profile['formal_execution_budget'],'required_execution_host':self.runtime['image'],'binding_origin':'editing package requires a supplied common resource budget; original unlimited generation resource policy reused without adding an effort cap'})
        p['temporal_constraints']={'source_time_base':self.target.get('time_base'),'preserve_source_timing_unless_explicitly_changed_by_instruction':True}
        p['public_input_manifest']=copy.deepcopy(self.original_inputs);p['public_asset_manifest']=copy.deepcopy(self.original_inputs)
        p['output_spec']['output_path']=self.output_path
        if self.dynamic_output:
            p['output_spec'].update(frame_count=None,duration_seconds=None,output_timing_policy='Derived from the original task: use the selected clips in full for assembly, all clips exactly once for ordering, or the explicitly requested temporal effect. Retain declared manifest and actual encoded timing.')
            p['output_spec']['input_frame_count_is_not_an_output_cap']=True
        if self.assembly or self.ordering:
            p['output_spec']['required_additional_file']='/workspace/output/solution.json'
            p['output_spec']['audio']='Retain the selected clips audio where present'
        if self.dynamic_output:
            f=json.loads(p['feedback_spec']);f['still_indices']='round(i*(N-1)/8), i=0..8, from the actual encoded N';f['clip_starts_seconds']='i*(D-min(2,D))/2, i=0..2, from the actual encoded D';p['feedback_spec']=json.dumps(f)
        return p
    def submit(self,submission_json):
        n=len(self.state['formal_submissions']);p=self.root/'original-editing-submissions'/f'{n:04d}.json';p.parent.mkdir(exist_ok=True);p.write_text(submission_json,encoding='utf-8')
        return self.native_submit(submission_json)
    def check_editing_output(self,m):
        checks=super().check_editing_output(m)
        if self.dynamic_output:
            checks.pop('frame_count');checks.pop('duration')
            checks['positive_frame_count']=m['frames']>0
        if self.assembly or self.ordering:
            # Source choice/order is authored, not checked against any hidden answer.
            checks.pop('audio_presence')
        return checks
    def invoke(self,name,args):
        if name=='observe_input':
            a=next(x for x in self.assets if x['asset_id']==args['asset_id'])
            path=self.assets_dir/Path(a['runtime_path']).name
            if a['media']['kind']=='text':
                return {'asset_id':a['asset_id'],'sha256':a['sha256'],'role':a['role'],'encoding':'utf-8','original_public_text':path.read_text(encoding='utf-8')},[]
        return super().invoke(name,args)

def make_author(record,directory):return Editing(record,directory)
