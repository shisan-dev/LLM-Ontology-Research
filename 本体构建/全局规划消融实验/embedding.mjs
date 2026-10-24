import fs from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
export async function embedStudy({key,project,root,state}) {
 const vectors={};
 for(const file of [project+'/本体构建/原版A复现实验/cq4oe-a-baseline/evaluation/embedding-cache.json',root+'/evaluation/embedding-cache.json']){
  try{const data=JSON.parse(await fs.readFile(file,'utf8'));if(data.model!=='qwen3.7-text-embedding-flash')throw Error('Embedding model mismatch');Object.assign(vectors,data.vectors);}catch(e){if(e.code!=='ENOENT')throw e;}
 }
 await fs.mkdir(root+'/evaluation',{recursive:true});
 await fs.writeFile(root+'/evaluation/embedding-cache.json',JSON.stringify({model:'qwen3.7-text-embedding-flash',vectors}));
 const old=await import(pathToFileURL(project+'/本体构建/原版A复现实验/embed_cq4oe_a.mjs'));
 return old.embedMissing({key,baseUrl:'https://maas.qianwenaiapi.com/compatible-mode/v1',root,project,state});
}
