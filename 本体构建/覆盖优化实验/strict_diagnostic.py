"""Supplemental author hard-match class scores; never replaces primary scoring."""
from __future__ import annotations
import contextlib
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs'
sys.path.insert(0, str(ROOT.parent/'全局规划消融实验'))
import study_core
study_core.legacy()
import semantic_scores


def main():
    cm, _ = semantic_scores.modules()
    rows = json.loads((OUT/'evaluation/scored.json').read_text())
    result = []
    for row in rows:
        score = {'precision':0,'recall':0,'f1':0}
        if row['state'] == 'success':
            filename = 'ontology.ttl' if row['representation']=='original' else 'ontology.canonical.ttl'
            with contextlib.redirect_stdout(io.StringIO()):
                prediction = cm.extract_classes(str(Path(row['output'])/filename))
                reference = cm.extract_classes(str(OUT/'evaluation/gold'/row['domain']/filename))
                table = cm.compute_full_score_table(prediction, reference, 'hard_match')
                matches = cm.build_best_class_map_top_n({'hard_match':table}, top_n=1, final_threshold=1)
            tp = len(matches)
            p = tp/len(prediction) if prediction else 0
            r = tp/len(reference) if reference else 0
            score = {'tp':tp,'predicted':len(prediction),'reference':len(reference),
                     'precision':p,'recall':r,'f1':2*p*r/(p+r) if p+r else 0}
        result.append({**{k:row[k] for k in ('cell_id','model','variant','domain','repeat','representation','state')},
                       'strict_class_score':score})
    data = {'policy':'Author normalization and hard_match only, top1 threshold1; no semantic embeddings, aliases or spelling-based merges. Supplemental term metric, not semantic correctness.',
            'rows':result}
    (OUT/'evaluation/strict_class_diagnostic.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'supplemental_rows':len(result)}))


if __name__ == '__main__':
    main()
