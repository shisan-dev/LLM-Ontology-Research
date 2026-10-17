"""Profile preferences + macOS Keychain. No API key in JSON, argv or browser storage."""
import ctypes as C
import json
import os
from pathlib import Path
import sys

PREFS=Path.home()/'Library/Application Support/OntologyStudio/preferences.json'
SERVICE=b'local.ontology-studio.bit-maas'
ACCOUNT=b'default'
MODELS=['deepseek-v4-flash-0910','deepseek-v4-flash','DeepSeek-V3.2','glm-4.6','qwen3-32b']

PROVIDERS={'bit':{'base_url':'https://maas.bit.edu.cn/v1','models':MODELS},
           'deepseek':{'base_url':'https://api.deepseek.com','models':['deepseek-v4-flash','deepseek-v4-pro','deepseek-flash']}}

def provider_for(model):
    for name,config in PROVIDERS.items():
        if model in config['models']: return name
    raise ValueError('模型不属于支持的平台。')


def _api():
    if sys.platform!='darwin': raise ValueError('当前密钥保存功能需要 macOS 钥匙串。')
    s=C.CDLL('/System/Library/Frameworks/Security.framework/Security')
    cf=C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    s.SecKeychainFindGenericPassword.argtypes=[C.c_void_p,C.c_uint32,C.c_char_p,C.c_uint32,C.c_char_p,C.POINTER(C.c_uint32),C.POINTER(C.c_void_p),C.POINTER(C.c_void_p)]
    s.SecKeychainFindGenericPassword.restype=C.c_int32
    s.SecKeychainAddGenericPassword.argtypes=[C.c_void_p,C.c_uint32,C.c_char_p,C.c_uint32,C.c_char_p,C.c_uint32,C.c_void_p,C.POINTER(C.c_void_p)]
    s.SecKeychainAddGenericPassword.restype=C.c_int32
    s.SecKeychainItemModifyAttributesAndData.argtypes=[C.c_void_p,C.c_void_p,C.c_uint32,C.c_void_p]
    s.SecKeychainItemModifyAttributesAndData.restype=C.c_int32
    s.SecKeychainItemFreeContent.argtypes=[C.c_void_p,C.c_void_p]
    s.SecKeychainItemFreeContent.restype=C.c_int32
    s.SecKeychainItemDelete.argtypes=[C.c_void_p]
    s.SecKeychainItemDelete.restype=C.c_int32
    cf.CFRelease.argtypes=[C.c_void_p]; cf.CFRelease.restype=None
    return s,cf


def _check(status):
    if status: raise ValueError(f'钥匙串操作未完成（{status}）。如有系统提示，请允许本应用访问，或解锁登录钥匙串。')


def read_key():
    s,cf=_api(); length=C.c_uint32(); data=C.c_void_p()
    status=s.SecKeychainFindGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,C.byref(length),C.byref(data),None)
    if status==-25300: return ''
    _check(status)
    try: return C.string_at(data,length.value).decode('utf-8')
    finally: s.SecKeychainItemFreeContent(None,data)


def store_key(key):
    s,cf=_api(); item=C.c_void_p(); value=key.encode('utf-8')
    status=s.SecKeychainFindGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,None,None,C.byref(item))
    if status==-25300:
        _check(s.SecKeychainAddGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,len(value),value,None))
    else:
        _check(status)
        try: _check(s.SecKeychainItemModifyAttributesAndData(item,None,len(value),value))
        finally: cf.CFRelease(item)


def delete_key():
    s,cf=_api(); item=C.c_void_p()
    status=s.SecKeychainFindGenericPassword(None,len(SERVICE),SERVICE,len(ACCOUNT),ACCOUNT,None,None,C.byref(item))
    if status==-25300: return
    _check(status)
    try: _check(s.SecKeychainItemDelete(item))
    finally: cf.CFRelease(item)


def load():
    defaults={'name':'我的工作台','model':MODELS[0],'has_key':False,'provider':'bit'}
    if PREFS.exists():
        data=json.loads(PREFS.read_text())
        defaults.update({k:data[k] for k in defaults if k in data})
    return defaults


def _write(data):
    PREFS.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    temp=PREFS.with_suffix('.tmp')
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as f: json.dump(data,f,ensure_ascii=False,indent=2)
    os.chmod(temp,0o600); os.replace(temp,PREFS)


def save(data):
    current=load()
    name=data.get('name',current['name']); model=data.get('model',current['model']); key=data.get('key','')
    if not isinstance(name,str) or not 1<=len(name.strip())<=40: raise ValueError('名称请输入1至40个字符。')
    provider=data.get('provider',current['provider'])
    if provider not in PROVIDERS or model not in PROVIDERS[provider]['models']: raise ValueError('请选择与服务商匹配的模型。')
    if provider!=current['provider'] and not key: raise ValueError('切换平台需要重新填写该平台的密钥。')
    if not isinstance(key,str): raise ValueError('密钥格式不正确。')
    key=key.strip()
    if key and (len(key)>2048 or any(c.isspace() for c in key) or '\\' in key or key.endswith('.')):
        raise ValueError('请从平台复制完整密钥，不含空白、反斜杠或末尾句点。')
    if key: store_key(key)
    current.update(name=name.strip(),model=model,provider=provider,has_key=bool(key) or current['has_key'])
    _write(current)
    return current


def remove():
    delete_key(); current=load(); current['has_key']=False; _write(current); return current
