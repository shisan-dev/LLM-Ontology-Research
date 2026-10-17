"""Repair saved reports from the former implicit library CQ validator.

Uses only each run's own saved CQs/model. No LLM calls or ontology regeneration.
Original derived reports are retained under the supplied backup directory.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from .schema import CQItem, IntermediateModel
from .validate import (CQ_COVERAGE_METHOD, CQ_COVERAGE_NOTE, check_cq_coverage,
                       format_cq_coverage)


def _json(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _atomic_text(path: Path, text: str):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.' + path.name + '-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def repair_legacy_cq_evaluation(run_dir: Path, backup_root: Path) -> dict:
    """Idempotent repair of known legacy outputs; unrelated facts/status stay intact."""
    run_dir, backup_root = Path(run_dir), Path(backup_root)
    result = {'directory': run_dir.name, 'changed': False}
    validation_path = run_dir / 'validation_report.json'
    if not validation_path.is_file():
        return {**result, 'reason': '没有验收报告'}
    validation = _json(validation_path)
    old_coverage = validation.get('layer_4_cq_coverage', {})
    if 'FQ-01_读者借阅图书' not in old_coverage:
        return {**result, 'reason': '没有需要修复的固定图书馆验收项'}
    cq_path, model_path = run_dir / 'stage_cq/cqs.json', run_dir / 'stage_merge/intermediate_model.json'
    if not cq_path.is_file() or not model_path.is_file():
        return {**result, 'reason': '缺少本次 CQ 或中间模型，未修改'}
    cqs = [CQItem.model_validate(item) for item in _json(cq_path)]
    if not cqs:
        return {**result, 'reason': '缺少本次 CQ，未修改'}
    im = IntermediateModel.model_validate(_json(model_path))
    coverage = check_cq_coverage(im, cqs)
    validation['layer_4_cq_coverage'] = coverage
    validation['cq_coverage_method'] = CQ_COVERAGE_METHOD
    updates = {'validation_report.json': _dump(validation)}
    evaluation_path = run_dir / 'cq_evaluation.json'
    if evaluation_path.is_file():
        evaluation = _json(evaluation_path)
        evaluation.update(generated_cqs=[cq.model_dump() for cq in cqs],
                          fixture=None, evaluation_scope='current_run',
                          method=CQ_COVERAGE_METHOD, structural_support=coverage,
                          answer_details=CQ_COVERAGE_NOTE)
        updates['cq_evaluation.json'] = _dump(evaluation)
    report_json, report_md = run_dir / 'report.json', run_dir / 'report.md'
    if report_json.is_file():
        sections = _json(report_json)
        sections = {('本次 CQ 结构来源关联' if key == '固定 CQ 结构覆盖' else key):
                    (format_cq_coverage(coverage) if key == '固定 CQ 结构覆盖' else value)
                    for key, value in sections.items()}
        if isinstance(sections.get('分层验收'), str):
            sections['分层验收'] = sections['分层验收'].replace(
                '4 固定 CQ 结构可表达性：见下节',
                '4 本次 CQ 结构来源关联：见下节（语义可回答性未自动验收）')
        updates['report.json'] = _dump(sections)
        if report_md.is_file():
            lines = ['# cq2linkml 运行报告', '']
            for title, body in sections.items():
                lines += [f'## {title}', '', str(body), '']
            updates['report.md'] = '\n'.join(lines)
    elif report_md.is_file():
        text = report_md.read_text(encoding='utf-8').replace(
            '# cq2linkml 运行报告（A+B 图书馆小样本）', '# cq2linkml 运行报告')
        text = re.sub(r'(?ms)^## 固定 CQ 结构覆盖\n.*?(?=^## |\Z)',
                      lambda _: '## 本次 CQ 结构来源关联\n\n' + format_cq_coverage(coverage) + '\n\n', text)
        updates['report.md'] = text
    backup = backup_root / run_dir.name
    backup.mkdir(parents=True, exist_ok=True)
    for name in updates:
        if not (backup / name).exists():
            shutil.copy2(run_dir / name, backup / name)
    stamp = run_dir.stat()
    try:
        for name, text in updates.items():
            _atomic_text(run_dir / name, text)
    finally:
        # History uses the run directory's activity time; report maintenance must
        # not move old tasks to the top or change their displayed creation time.
        os.utime(run_dir, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    return {**result, 'changed': True, 'cq_count': len(cqs),
            'files': list(updates), 'backup': str(backup)}
