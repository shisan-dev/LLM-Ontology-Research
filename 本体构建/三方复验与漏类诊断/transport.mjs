// Credential remains a function argument in Node memory.
import fs from 'node:fs/promises';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {startStudy} from '../全局规划消融实验/transport.mjs';
export const root=fileURLToPath(new URL('.',import.meta.url)).replace(/\/$/,'');
export async function startReplication({key,project='/Users/a1/LLM-Ontology-Research'}) {
 const p=JSON.parse(await fs.readFile(root+'/protocol.json','utf8'));
 return startStudy({key,project,root,requestLimit:p.generation_dispatch_cap,tokenLimit:p.reported_token_dispatch_cap});
}
export async function embedReplication({key,state,project='/Users/a1/LLM-Ontology-Research'}) {
 const m=await import(pathToFileURL(project+'/本体构建/原版A复现实验/embed_cq4oe_a.mjs'));
 return m.embedMissing({key,baseUrl:'https://maas.qianwenaiapi.com/compatible-mode/v1',root:root+'/outputs',project,state});
}
