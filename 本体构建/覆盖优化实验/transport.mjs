// Call only after explicit readiness checks. A key is a memory argument, not a file/env/argv value.
import fs from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {startStudy} from '../全局规划消融实验/transport.mjs';
import {embedStudy} from '../全局规划消融实验/embedding.mjs';

const root = fileURLToPath(new URL('.', import.meta.url)).replace(/\/$/, '');

export async function startCoverage({key, project = '/Users/a1/LLM-Ontology-Research'}) {
  const protocol = JSON.parse(await fs.readFile(root + '/protocol.json', 'utf8'));
  return startStudy({key, project, root,
    requestLimit: protocol.generation_request_dispatch_cap,
    tokenLimit: protocol.reported_generation_token_dispatch_cap});
}

export async function embedCoverage({key, project = '/Users/a1/LLM-Ontology-Research', state}) {
  return embedStudy({key, project, root: root + '/outputs', state});
}
