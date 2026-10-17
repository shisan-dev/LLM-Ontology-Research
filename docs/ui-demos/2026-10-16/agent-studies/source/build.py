from pathlib import Path
root=Path(__file__).resolve().parent.parent
css=(root/'source/common.css').read_text()
js=(root/'source/common.js').read_text()
for variant,name in [('task','任务与结果'),('canvas','研究画布'),('session','会话工作台')]:
    html=f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light"><title>{name} · 本体工作台</title><style>{css}</style></head>
<body class="{variant}-page" data-variant="{variant}"><div id="app"></div><dialog id="dialog"><header class="dialog-head"><h2 id="dialog-title"></h2><button class="ib" data-action="close" aria-label="关闭面板"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></header><div id="dialog-body"></div></dialog><div id="toast" role="status" hidden></div><input type="file" id="file-input" accept=".txt,text/plain" hidden><script>{js}</script></body></html>'''
    (root/(variant+'.html')).write_text(html)
    print(variant+'.html',len(html.encode()),'bytes; standalone')
