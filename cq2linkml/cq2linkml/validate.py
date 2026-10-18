"""分层验收：语法、结构、语义、CQ 覆盖、OntoGPT 抽取核对。

分层：
1. JSON/LinkML/RDF 语法与结构检查
2. 引用、属性端点、datatype、逆关系和合并一致性
3. 证据定位正确性和逐项语义支持核对
4. 本次 CQ 的结构来源关联（不等同于语义可回答性）
5. OntoGPT 实际抽取与固定问题答案的正确性
"""
from __future__ import annotations

import json
from pathlib import Path

from .schema import IntermediateModel, PRIMITIVES, CQItem
from .sources import SourceDocument
from .property_identity import model_identity_errors


def validate_syntax(im: IntermediateModel) -> list[str]:
    """语法与结构检查。"""
    errors: list[str] = model_identity_errors(im)
    if not im.classes:
        errors.append("中间模型没有类定义。")
    if not im.object_properties and not im.data_properties:
        errors.append("中间模型没有属性定义。")
    class_names = {c.id for c in im.classes}
    for prop in im.object_properties:
        if prop.domain and prop.domain not in class_names:
            errors.append(f"对象属性 {prop.id} 的 domain {prop.domain} 不存在。")
        if prop.range and prop.range not in class_names:
            errors.append(f"对象属性 {prop.id} 的 range {prop.range} 不存在。")
    for prop in im.data_properties:
        if prop.domain and prop.domain not in class_names:
            errors.append(f"数据属性 {prop.id} 的 domain {prop.domain} 不存在。")
        if prop.datatype not in PRIMITIVES:
            errors.append(f"数据属性 {prop.id} 的 datatype {prop.datatype} 不是标准类型。")
    return errors


def validate_consistency(im: IntermediateModel) -> list[str]:
    """引用、属性端点、datatype、逆关系一致性检查。"""
    errors: list[str] = []
    class_names = {c.id for c in im.classes}
    by_key = {}
    for prop in im.object_properties:
        key = (prop.domain, prop.id)
        if key in by_key:
            errors.append(f"对象属性身份重复：{prop.domain}.{prop.id}。")
        by_key.setdefault(key, []).append(prop)

    for prop in im.object_properties:
        if not prop.inverse_of:
            continue
        key = (prop.domain, prop.id)
        target = (prop.range, prop.inverse_of)
        candidates = by_key.get(target, [])
        if target == key:
            errors.append(f"对象属性 {prop.domain}.{prop.id} 缺少已验证的对称语义，不能自逆。")
        elif len(candidates) != 1:
            errors.append(f"对象属性 {prop.domain}.{prop.id} 的逆属性 {target} 不存在或不唯一。")
        else:
            inv = candidates[0]
            if inv.range != prop.domain:
                errors.append(f"逆属性端点不互换：{key} 与 {target}。")
            if inv.inverse_of != prop.id:
                errors.append(f"逆关系不配对：{key} 与 {target}。")

    # 检查 data property domain 一致性（同属性不同 domain）
    dp_domains: dict[str, set[str]] = {}
    for prop in im.data_properties:
        dp_domains.setdefault(prop.id, set()).add(prop.domain)
    for pid, domains in dp_domains.items():
        if len(domains) > 1:
            errors.append(f"数据属性 {pid} 出现在多个 domain 中：{domains}。")

    return errors


def validate_evidence(source_doc: SourceDocument, im: IntermediateModel) -> list[str]:
    """证据定位正确性检查。"""
    errors: list[str] = []
    for cls in im.classes:
        for eid in cls.evidence_ids:
            seg = source_doc.get_segment(eid)
            if not seg:
                errors.append(f"类 {cls.id} 引用了不存在的证据段落 {eid}。")
    return errors


CQ_COVERAGE_METHOD = "source_cq_traceability_v1"
CQ_COVERAGE_NOTE = ("按本次能力问题与结构元素的 source_cq_ids 核对来源关联；"
                    "关联存在不代表问题能被完整、正确回答，语义可回答性尚未自动验收。")


def check_cq_coverage(im: IntermediateModel, cqs: list[CQItem] | None = None) -> dict:
    """只评估调用方提供的当前 CQ；不推测语义，不引入任何领域的固定问题。"""
    class_ids = {c.id for c in im.classes}
    results = {}
    for cq in cqs or []:
        classes = [c.id for c in im.classes if cq.cq_id in c.source_cq_ids]
        object_properties, data_properties, invalid = [], [], []
        for prop in im.object_properties:
            if cq.cq_id in prop.source_cq_ids:
                target = object_properties if prop.domain in class_ids and prop.range in class_ids else invalid
                target.append(f"{prop.domain}.{prop.id}")
        for prop in im.data_properties:
            if cq.cq_id in prop.source_cq_ids:
                target = data_properties if prop.domain in class_ids and prop.datatype in PRIMITIVES else invalid
                target.append(f"{prop.domain}.{prop.id}")
        mapped = bool(classes or object_properties or data_properties)
        results[cq.cq_id] = {
            "question": cq.question,
            "answerability": cq.answerability,
            "method": CQ_COVERAGE_METHOD,
            "structure_mapped": mapped,
            "classes": sorted(set(classes)),
            "object_properties": sorted(set(object_properties)),
            "data_properties": sorted(set(data_properties)),
            "invalid_references": list(dict.fromkeys(invalid)),
            "evidence_ids": list(cq.evidence_ids),
            "semantic_support": "not_evaluated",
            "details": (f"关联 {len(set(classes))} 个类、{len(set(object_properties))} 个对象属性、"
                        f"{len(set(data_properties))} 个数据属性。" if mapped else "未找到有效的结构来源关联。")
                       + (f"另有 {len(set(invalid))} 个关联属性存在无效引用。" if invalid else ""),
        }
    return results


def format_cq_coverage(coverage: dict) -> str:
    lines = [CQ_COVERAGE_NOTE, ""]
    for cq_id, item in coverage.items():
        state = "有结构来源关联" if item["structure_mapped"] else "未找到结构来源关联"
        lines.append(f"- {cq_id}：{item['question']} — {state}。{item['details']}")
    if not coverage:
        lines.append("本次没有可供核对的能力问题，未执行来源关联检查。")
    return "\n".join(lines)


def check_library_fixture_coverage(im: IntermediateModel) -> dict:
    """仅供显式调用的图书馆基准测试；不得用作任意用户文本的默认验收。"""
    class_names = {c.id for c in im.classes}
    prop_ids = {p.id for p in im.object_properties} | {p.id for p in im.data_properties}
    class_props: dict[str, set[str]] = {}
    for p in im.object_properties:
        class_props.setdefault(p.domain, set()).add(p.id)
    for p in im.data_properties:
        class_props.setdefault(p.domain, set()).add(p.id)

    results = {}

    # FQ-01: 哪些读者借阅了哪些图书？需要 Reader, Book, BorrowingRecord 和关联
    has_reader = any("reader" in n.lower() for n in class_names)
    has_book = any("book" in n.lower() for n in class_names)
    has_borrowing = any("borrow" in n.lower() or "record" in n.lower() for n in class_names)
    results["FQ-01_读者借阅图书"] = {
        "supported": has_reader and has_book and has_borrowing,
        "details": f"Reader={'是' if has_reader else '否'}, Book={'是' if has_book else '否'}, BorrowingRecord={'是' if has_borrowing else '否'}"
    }

    # FQ-02: 每本图书的书名 -> Book.title
    has_book_title = has_book and any("title" in p.lower() for p in prop_ids)
    results["FQ-02_图书书名"] = {
        "supported": has_book_title,
        "details": f"Book类={'是' if has_book else '否'}, title属性={'是' if has_book_title else '否'}"
    }

    # FQ-03: 借阅记录属于哪个读者、涉及哪本图书 -> 对象属性
    has_reader_link = any("reader" in p.lower() or "borrower" in p.lower() for p in prop_ids)
    has_book_link = any("book" in p.lower() for p in prop_ids)
    results["FQ-03_借阅记录关联"] = {
        "supported": has_reader_link and has_book_link,
        "details": f"读者关联={'是' if has_reader_link else '否'}, 图书关联={'是' if has_book_link else '否'}"
    }

    # FQ-04: 借阅日期
    has_borrow_date = any("borrow" in p.lower() and "date" in p.lower() for p in prop_ids)
    results["FQ-04_借阅日期"] = {
        "supported": has_borrow_date,
        "details": f"borrowDate属性={'是' if has_borrow_date else '否'}"
    }

    # FQ-05: 归还日期（可为空）
    has_return_date = any("return" in p.lower() and "date" in p.lower() for p in prop_ids)
    results["FQ-05_归还日期"] = {
        "supported": has_return_date,
        "details": f"returnDate属性={'是' if has_return_date else '否'}"
    }

    # FQ-06: B003 的借阅记录 - 此问题无法从结构层面回答，需要具体事实
    results["FQ-06_B003借阅记录"] = {
        "supported": has_borrowing,
        "details": f"BorrowingRecord类={'是' if has_borrowing else '否'}",
        "note": "此问题需要具体实例数据，无法仅从本体结构回答；"
                "supported 仅表示结构载体存在，不代表答案已获得。"
    }

    return results


def validate_template(template_path: Path) -> list[str]:
    """LinkML SchemaView 终检。返回错误列表（空 = 通过）。

    检查 attributes（模板实际使用的内联属性定义）和 slots 的 range 引用。
    悬空引用须明确报告，不自动补类。
    """
    errors: list[str] = []
    try:
        from linkml_runtime import SchemaView
        sv = SchemaView(str(template_path))
        schema = sv.schema
        if not schema.name:
            errors.append("模板缺少 name。")
        classes = sv.all_classes()
        if "Document" not in classes:
            errors.append("缺少 Document (tree_root) 类。")

        known_ranges = set(classes.keys()) | {
            "string", "integer", "float", "double", "boolean",
            "date", "uriorcurie",
        }
        for cname, cdef in classes.items():
            # 检查 slots（间接引用方式）
            for slot_name in (cdef.slots or []):
                slot = sv.induced_slot(slot_name, cname)
                r = slot.range
                if r and r not in known_ranges:
                    errors.append(f"类 {cname} 槽位 {slot_name} 的 range '{r}' 未定义。")
            # 检查 attributes（内联属性定义方式）
            for attr_name, attr_def in (cdef.attributes or {}).items():
                r = attr_def.range
                if r and r not in known_ranges:
                    errors.append(f"类 {cname} 属性 {attr_name} 的 range '{r}' 未定义（悬空引用）。")
    except Exception as e:
        errors.append(f"SchemaView 解析失败：{type(e).__name__}: {e}")
    return errors


def write_report(out_dir: Path, sections: dict) -> Path:
    """人读报告 report.md + 机器读 report.json。"""
    lines = ["# cq2linkml 运行报告", ""]
    for title, body in sections.items():
        lines += [f"## {title}", "", str(body), ""]
    path = out_dir / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    (out_dir / "report.json").write_text(
        json.dumps({k: v for k, v in sections.items()}, ensure_ascii=False,
                   indent=2, default=str), encoding="utf-8")
    return path
