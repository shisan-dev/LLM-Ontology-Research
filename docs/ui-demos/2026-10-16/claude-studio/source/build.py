from pathlib import Path
root = Path(__file__).resolve().parent.parent
src = root / 'source'
html = (src / 'shell.html').read_text()
html = html.replace('/* STYLES */', (src / 'style.css').read_text())
html = html.replace('/* SCRIPTS */', (src / 'sample.js').read_text() + '\n' + (src / 'app.js').read_text())
(root / 'index.html').write_text(html)
print(f'Built standalone index.html ({len(html.encode()):,} bytes)')
