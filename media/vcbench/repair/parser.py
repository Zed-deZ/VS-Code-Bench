import pathlib,re,json,subprocess,os

def parser(text):
 lines=text.splitlines(keepends=True); files={};run=None;i=0
 while i<len(lines):
  m=re.fullmatch(r'###[ \t]+(.+?)\s*\n?',lines[i])
  if not m:i+=1;continue
  label=m.group(1).strip().strip('`');i+=1
  while i<len(lines) and not lines[i].strip():i+=1
  if i==len(lines):raise ValueError('Heading without code block: '+label)
  fence=re.fullmatch(r'([`]{3,}|~{3,})([^\n]*)\n?',lines[i])
  if not fence:
   if label=='Run':raise ValueError('Run heading has no fenced command')
   continue
  marker=fence.group(1);i+=1;content=[]
  while i<len(lines) and not re.fullmatch(re.escape(marker[0])+'{'+str(len(marker))+',}[ \t]*\n?',lines[i]):content.append(lines[i]);i+=1
  if i==len(lines):raise ValueError('Unclosed code block: '+label)
  i+=1;body=''.join(content)
  if label=='Run':
   if run is not None and run!=body:raise ValueError('Conflicting Run blocks')
   run=body
  else:
   path=pathlib.PurePosixPath(label)
   if '..' in path.parts or '\\' in label:raise ValueError('Unsafe path: '+label)
   if path.is_absolute():
    try:path=path.relative_to('/workspace')
    except ValueError:raise ValueError('Path outside workspace: '+label)
   key=path.as_posix()
   if key=='.' or not label:raise ValueError('Empty path')
   if key in files and files[key]!=body:raise ValueError('Conflicting duplicate file: '+key)
   files[key]=body
 if run is None or not run.strip():raise ValueError('Missing Run command')
 return files,run

