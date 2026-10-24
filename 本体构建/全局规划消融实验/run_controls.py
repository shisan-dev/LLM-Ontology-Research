"""Supplementary, stage-count matched control; frozen core arms stay intact."""
import json,hashlib,traceback
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import study_core as core
import run_study as study
VARIANT='all_reflection_control'


def run_control(cell,output=study.OUT,client_factory=None):
 directory=Path(output)/'controls'/cell['cell_id']/VARIANT;directory.mkdir(parents=True,exist_ok=True);path=directory/'run.json'
 if path.exists():return study.read(path)
 make=lambda role:client_factory(role) if client_factory else study.QueueClient(cell['model'],cell['cell_id']+'-reflection-'+role,output)
 notes_client=make('notes');draft_client=make('ontology');cqs=study.read(cell['cq_file'])
 result={**cell,'variant':VARIANT,'strategy':VARIANT,'output':str(directory),'state':'failed','request_ids':[], 'cohort':'live','supplementary_control':True,'cq_sha256':hashlib.sha256(Path(cell['cq_file']).read_bytes()).hexdigest()}
 try:
  prompt=('Review these ontology requirements at a general methodological level. Discuss ambiguity, evidence limits, modeling risks, and validation priorities. '
   'Do not produce an exhaustive inventory of domain classes or properties, do not write an ontology, and do not answer instance questions. '
   'The purpose is a general extra-deliberation control, not an explicit global concept/relation planning table. Keep the notes concise.\nCQs:\n'+json.dumps(cqs,ensure_ascii=False))
  (directory/'notes.prompt.txt').write_text(prompt);notes,meta=notes_client.complete(prompt,max_tokens=4096);(directory/'notes.raw.txt').write_text(notes)
  final=core.generation_prompt(cqs)+'\n\nGENERAL MODELING NOTES (fallible deliberation, not factual evidence or a concept inventory):\n'+notes+'\nReturn only the original JSON ontology schema.'
  fragment=study.generate(draft_client,final,directory/'generation')
  result.update(study.emit([fragment],directory));result['state']='success'
 except Exception as exc:result['error']=f'{type(exc).__name__}: {exc}';(directory/'error.txt').write_text(traceback.format_exc())
 result['request_ids']=notes_client.ids+draft_client.ids;study.save(path,result);return result


def collect():
 rows=[]
 for cell in core.make_cells():
  p=study.OUT/'controls'/cell['cell_id']/VARIANT/'run.json'
  if p.exists():rows.append(study.read(p))
 study.save(study.OUT/'analysis/control_runs.json',rows);return rows


if __name__=='__main__':
 with ThreadPoolExecutor(max_workers=6) as pool:
  for future in as_completed([pool.submit(run_control,c) for c in core.make_cells()]):
   row=future.result();print(row['cell_id'],row['state'],flush=True)
 print(json.dumps({'supplementary_states':len(collect())}))
