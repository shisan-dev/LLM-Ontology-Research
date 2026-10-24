// The credential is a function argument in Node memory only, never an env/argv/file.
import fs from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
export async function startStudy({key,project,root,requestLimit=2200,tokenLimit=6000000}) {
 const old=await import(pathToFileURL(project+'/本体构建/原版A复现实验/transport-continuous.mjs'));
 const output=root+'/outputs/transport';
 const runtime=await old.createRunner({key,baseUrl:'https://maas.qianwenaiapi.com/compatible-mode/v1',output,concurrency:6});
 const execute=runtime.execute;
 runtime.execute=async job=>{
  if(runtime.state.inference_requests>=requestLimit||runtime.state.reported_tokens>=tokenLimit){
   const info={reason:'dispatch_budget_reached',state:runtime.state,request_sent:false,at:new Date().toISOString()};
   await fs.writeFile(root+'/outputs/budget-stop.json',JSON.stringify(info,null,2));
   await fs.mkdir(output+'/requests/'+job.job_id,{recursive:true});
   await fs.writeFile(output+'/requests/'+job.job_id+'/meta.json',JSON.stringify({...info,http_status:null,usage:null}));
   runtime.stop=true;return info;
  }
  const result=await execute(job);
  if([401,403].includes(result.http_status))await fs.writeFile(root+'/outputs/budget-stop.json',JSON.stringify({reason:'credential_rejected',request_sent:true,http_status:result.http_status}));
  await fs.writeFile(root+'/outputs/transport-progress.json',JSON.stringify({...runtime.state,in_flight:runtime.inFlight.size,at:new Date().toISOString()},null,2));
  return result;
 };
 await fs.mkdir(output+'/pending',{recursive:true});
 const queue=old.serveDirectory(runtime,output,6);
 return {runtime,queue};
}

