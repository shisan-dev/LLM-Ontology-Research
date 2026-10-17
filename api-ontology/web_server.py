"""Legacy research API helpers; the only UI is cq2linkml Studio on port 8766."""
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse
import socket
import hashlib
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import run
import profile_store
import second_stage

RESULTS = run.ROOT / 'api-results'
LOCK = threading.Lock()
MODELS = ['deepseek-v4-flash-0910', 'deepseek-v4-flash', 'DeepSeek-V3.2', 'glm-4.6', 'qwen3-32b']
FILES = {'ttl':'DeepSeek_API/Ontology/dlprov.ttl','raw':'raw-response.txt',
         'concepts':'concept_relation_data_inverse.txt','input':'input.txt','validation':'validation.json'}

def result_dir(name):
    if not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9]{6}',name):
        raise ValueError('无效的结果编号。')
    path=RESULTS/name
    if path.is_symlink(): raise ValueError('不支持链接目录。')
    return path


def read_result(name):
    p=result_dir(name)
    if not (p/FILES['ttl']).is_file(): raise ValueError('本体尚未生成。')
    text=(p/FILES['concepts']).read_text()
    sections={}
    sections_zh={}
    for line in run.normalize(text).splitlines():
        key,body=line.split(':',1)
        items=[x.strip() for x in body.split(',') if x.strip()]
        en_items=[]
        zh_map={}
        for item in items:
            if ':' in item:
                en,zh=item.split(':',1)
                en=en.strip()
                zh=zh.strip()
            else:
                en=item.strip()
                zh=en
            en_items.append(en)
            zh_map[en]=zh
        sections[key]=en_items
        sections_zh[key]=zh_map
    manifest=json.loads((p/'manifest.json').read_text())
    return {'id':name,'sections':sections,'sections_zh':sections_zh,'manifest':manifest,
            'input':(p/'input.txt').read_text() if (p/'input.txt').exists() else '',
            'raw':(p/FILES['raw']).read_text(), 'ttl':(p/FILES['ttl']).read_text(),
            'validation':json.loads((p/'validation.json').read_text()),
            'comparisons':comparison_history(p),
            'title':(p/'title.txt').read_text() if (p/'title.txt').exists() else ('文本提取 · '+name[9:11]+':'+name[11:13])}


def history():
    items=[]
    for p in sorted(RESULTS.glob('*'), reverse=True):
        if not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9]{6}',p.name): continue
        if not (p/FILES['ttl']).exists(): continue
        try:
            r=read_result(p.name)
            items.append({'id':p.name,'model':r['manifest'].get('model','未知'),
                          'title':r['title'],'classes':r['validation']['classes'],'mode':r['manifest'].get('input_mode','cqs')})
        except (OSError,ValueError,KeyError): continue
    return items[:100]


def validate(data):
    text=data.get('text',''); key=data.get('key',''); model=data.get('model',MODELS[0])
    if not isinstance(text,str) or not text.strip(): raise ValueError('请先粘贴一段文本或导入 TXT。')
    if len(text)>50000: raise ValueError('文本超过50000字符，请分段试跑。')
    if not isinstance(key,str) or not key.strip(): raise ValueError('请输入 API Key，密钥只用于本次请求。')
    if any(c.isspace() for c in key.strip()) or '\\' in key or key.endswith('.'):
        raise ValueError('密钥含空白、反斜杠或末尾句点，请从平台复制原始密钥。')
    if model not in [m for c in profile_store.PROVIDERS.values() for m in c['models']]: raise ValueError('不支持此模型名称。')
    return text,key.strip(),model


def call_model(prompt,key,model,provider=None):
    provider=provider or profile_store.provider_for(model)
    if provider not in profile_store.PROVIDERS or model not in profile_store.PROVIDERS[provider]["models"]: raise ValueError("模型与平台不匹配。")
    base_url=profile_store.PROVIDERS[provider]['base_url']
    payload={'model':model,'messages':[{'role':'user','content':prompt}], 'max_tokens':8192,'stream':False}
    if provider=='deepseek': payload['thinking']={'type':'disabled'}
    request=urllib.request.Request(base_url+'/chat/completions',
        data=json.dumps(payload).encode(),
        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},method='POST')
    try:
        with run.make_opener().open(request,timeout=300) as r: return json.load(r)
    except urllib.error.HTTPError as e:
        messages={401:'密钥认证失败，请检查是否复制了完整有效密钥。',403:'无访问权限，请检查密钥对所选模型的授权。',404:'接口或模型不存在，请核对模型名。',429:'请求受限或配额不足，请稍后再试。'}
        raise ValueError(messages.get(e.code,f'平台返回 HTTP {e.code}，请稍后检查。')) from None
    except (urllib.error.URLError,TimeoutError) as e:
        if isinstance(getattr(e,'reason',None),socket.gaierror):
            raise ValueError('无法解析平台域名：'+base_url+'。请检查网络/DNS；尚未连接到平台。') from None
        raise ValueError('连接失败或超时：'+base_url+'。未自动重试；超时请求可能已在平台执行。') from None


def generate(data):
    if not data.get('key'):
        profile=profile_store.load()
        if (data.get('model') or profile['model']) not in profile_store.PROVIDERS[profile['provider']]['models']: raise ValueError('模型与已保存密钥的平台不匹配，请在个人中心重新配置。')
        data={**data,'provider':profile['provider'],'key':profile_store.read_key() if profile['has_key'] else '', 'model':data.get('model') or profile['model']}
    text,key,model=validate(data)
    provider=data.get('provider') or profile_store.provider_for(model)
    p=RESULTS/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    p.mkdir(parents=True,exist_ok=False)
    (p/'input.txt').write_text(text,encoding='utf-8')
    (p/'title.txt').write_text(text.strip().splitlines()[0][:24])
    prompt,meta,_=run.prepare_input(p/'input.txt')
    (p/'prompt.txt').write_text(prompt)
    manifest={'mode':'api','interface':'web','model':model,**meta,'max_tokens':8192,
              'base_url':profile_store.PROVIDERS[provider]['base_url'],'thinking':'disabled' if provider=='deepseek' else 'provider-default',
              'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest()}
    (p/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    try:
        response=call_model(prompt,key,model,provider)
        (p/'response.json').write_text(json.dumps(response,ensure_ascii=False,indent=2))
        raw=run.answer(response)
        (p/'raw-response.txt').write_text(raw)
        normalized=run.normalize(raw)
        source=p/FILES['concepts']; source.write_text(normalized)
        run.build(source,p)
        return read_result(p.name)
    except (ValueError,KeyError,IndexError) as e:
        # Only our safe errors reach UI, never external exception dumps.
        message=str(e) if isinstance(e,ValueError) else '平台响应结构异常，未生成本体。'
        raise ValueError(message+' 本次已收到的资料/响应保留于 api-results/'+p.name) from None


COMPARISON_FILES={'ttl':'candidate.ttl','raw':'raw-response.txt','report':'report.json','prompt':'prompt.txt','manifest':'manifest.json'}

def comparison_history(base):
    reports=[]
    for f in sorted((base/'comparisons').glob('*/report.json'),reverse=True):
        if f.is_symlink() or f.parent.is_symlink(): continue
        try: reports.append(json.loads(f.read_text()))
        except (OSError,ValueError): continue
    return reports

def comparison_dir(base, name):
    if not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9]{6}',name): raise ValueError('无效的对比编号。')
    p=base/'comparisons'/name
    if (base/'comparisons').is_symlink() or p.is_symlink(): raise ValueError('不支持链接目录。')
    return p

def compare(data):
    base=result_dir(data.get('id',''))
    source=base/FILES['concepts']
    if not source.is_file() or not (base/FILES['ttl']).is_file(): raise ValueError('请先选择已完成的规则生成结果。')
    names=source.read_text()
    prompt,meta=second_stage.prepare_prompt(names)
    key=data.get('key','')
    if not key:
        profile=profile_store.load()
        if data.get('model',profile['model']) not in profile_store.PROVIDERS[profile['provider']]['models']: raise ValueError('模型与已保存密钥的平台不匹配，请重新配置。')
        key=profile_store.read_key() if profile['has_key'] else ''
        data={**data,'provider':profile['provider']}
    _,key,model=validate({'text':names,'key':key,'model':data.get('model',MODELS[0])})
    provider=data.get('provider') or profile_store.provider_for(model)
    name=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out=comparison_dir(base,name);out.mkdir(parents=True,exist_ok=False)
    (out/'prompt.txt').write_text(prompt)
    (out/'concept_relation_data_inverse.txt').write_text(names)
    baseline=second_stage.inspect_graph(second_stage.Graph().parse(base/FILES['ttl'],format='turtle'),names)
    manifest={'id':name,'parent_id':base.name,'model':model,'mode':'author-second-stage-api','base_url':profile_store.PROVIDERS[provider]['base_url'],'thinking':'disabled' if provider=='deepseek' else 'provider-default',**meta,
              'extraction_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
              'baseline_sha256':hashlib.sha256((base/FILES['ttl']).read_bytes()).hexdigest(),
              'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest()}
    second_stage.write_json(out/'manifest.json',manifest)
    report={'id':name,'parent_id':base.name,'model':model,'status':'running','baseline':baseline,'candidate':None,
            'note':'结构比较，不自动判断模型更好。原提示词限定深度学习领域，示例含 ##Model；原文依据及配对语义须人工核对。'}
    second_stage.write_json(out/'report.json',report)
    try:
        response=call_model(prompt,key,model,provider)
        second_stage.write_json(out/'response.json',response)
        content=response.get('choices',[{}])[0].get('message',{}).get('content')
        if isinstance(content,str):
            (out/'raw-response.txt').write_text(content)
            report['has_raw_response']=True
        raw=run.answer(response)
        graph,fmt=second_stage.parse_rdf(raw)
        candidate=second_stage.inspect_graph(graph,names)
        graph.serialize(destination=out/'candidate.ttl',format='turtle')
        report.update(status='parsed_pending_review',candidate=candidate,source_format=fmt)
    except Exception as e:
        # Network and parser errors are sanitized before display; never save credentials.
        message=str(e) if isinstance(e,ValueError) else '响应或本地处理异常；已保留收到的内容，未自动重试。'
        if key: message=message.replace(key,'[redacted]')
        report.update(status='failed',error=message)
    second_stage.write_json(out/'report.json',report)
    return report


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,status,body,kind='application/json; charset=utf-8',filename=None):
        if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if filename: self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers(); self.wfile.write(body)
    def allowed(self):
        port=self.server.server_port
        hosts=[f'127.0.0.1:{port}',f'localhost:{port}']
        return self.headers.get('Host') in hosts and self.headers.get('Origin') in [None,*['http://'+h for h in hosts]]
    def do_GET(self):
        if not self.allowed(): return self.send(403,{'error':'仅允许本机同源访问。'})
        path=urllib.parse.urlsplit(self.path)
        try:
            if path.path=='/':
                self.send_response(307)
                self.send_header('Location','http://127.0.0.1:8766/studio#new')
                self.send_header('Content-Length','0')
                self.end_headers()
                return
            if path.path=='/api/providers': return self.send(200,profile_store.PROVIDERS)
            if path.path=='/api/profile': return self.send(200,profile_store.load())
            if path.path=='/api/history': return self.send(200,history())
            if path.path=='/api/example': return self.send(200,{'text':(Path(__file__).parent/'示例文本.txt').read_text()})
            if path.path.startswith('/api/result/'):
                return self.send(200,read_result(path.path.rsplit('/',1)[1]))
            if path.path=='/api/comparison-download':
                q=urllib.parse.parse_qs(path.query); base=result_dir(q.get('id',[''])[0])
                folder=comparison_dir(base,q.get('comparison',[''])[0]); kind=q.get('kind',[''])[0]
                if kind not in COMPARISON_FILES: raise ValueError('不支持的文件类型。')
                file=folder/COMPARISON_FILES[kind]
                return self.send(200,file.read_bytes(),'application/octet-stream',file.name)
            if path.path=='/api/download':
                q=urllib.parse.parse_qs(path.query); p=result_dir(q.get('id',[''])[0]); kind=q.get('kind',[''])[0]
                if kind not in FILES: raise ValueError('不支持的文件类型。')
                file=p/FILES[kind]
                return self.send(200,file.read_bytes(),'application/octet-stream',file.name)
            return self.send(404,{'error':'页面不存在。'})
        except (ValueError,OSError): return self.send(404,{'error':'结果不存在或文件不可读取。'})
    def do_POST(self):
        if not self.allowed() or self.headers.get('Content-Type')!='application/json':
            return self.send(403,{'error':'请求来源或格式无效。'})
        if self.path not in ['/api/compare','/api/generate','/api/profile','/api/profile/remove-key','/api/rename']: return self.send(404,{'error':'接口不存在。'})
        if not LOCK.acquire(blocking=False): return self.send(409,{'error':'已有任务正在运行，请等待完成。'})
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=400000: raise ValueError('请求大小异常。')
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict): raise ValueError('请求格式异常。')
            if self.path=='/api/compare': return self.send(200,compare(data))
            if self.path=='/api/profile': return self.send(200,profile_store.save(data))
            if self.path=='/api/profile/remove-key': return self.send(200,profile_store.remove())
            if self.path=='/api/rename':
                path=result_dir(data.get('id','')); title=data.get('title','')
                if not (path/FILES['ttl']).is_file(): raise ValueError('结果不存在。')
                if not isinstance(title,str) or not 1<=len(title.strip())<=80: raise ValueError('名称请输入1至80个字符。')
                (path/'title.txt').write_text(title.strip())
                return self.send(200,read_result(path.name))
            self.send(200,generate(data))
        except ValueError as e: self.send(400,{'error':str(e)})
        except Exception: self.send(500,{'error':'本地处理失败，请检查磁盘空间和输入格式；未自动重试。'})
        finally: LOCK.release()


def main():
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8765); p.add_argument('--open',action='store_true'); a=p.parse_args()
    server=ThreadingHTTPServer(('127.0.0.1',a.port),Handler)
    print(f'旧研究 API：http://127.0.0.1:{a.port}；唯一工作台：http://127.0.0.1:8766/studio#new',flush=True)
    if a.open: webbrowser.open('http://127.0.0.1:8766/studio#new')
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__': main()
