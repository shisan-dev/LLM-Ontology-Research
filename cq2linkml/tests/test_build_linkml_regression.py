#!/usr/bin/env python3
"""回归测试：验证 build_linkml 修复后 assemble() 可正常生成 LinkML YAML。

测试策略：
1. 构造最小 IntermediateModel（1 个类 + 1 个对象属性 + 1 个数据属性）
2. 调用 assemble() 中使用的 build_linkml 内部函数（直接调用）
3. 验证输出 YAML 可解析、包含预期类和属性

要求运行前保存失败记录。
"""
import sys
import json
import yaml
from pathlib import Path

# 把项目根加入 sys.path
PROJ_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJ_ROOT))

from cq2linkml.schema import (
    IntermediateModel, IClass, IObjectProperty, IDataProperty,
    IConstraint, IUnresolved, TBoxFragment, ClassDef, AttributeDef, InverseDef
)
from cq2linkml.merge import build_linkml, _pluralize, assemble


def test_build_linkml():
    """最小模型 -> build_linkml -> YAML 可解析 + 含预期类及属性。"""
    im = IntermediateModel(
        classes=[
            IClass(id="Reader", label="Reader",
                   definition="A library patron."),
            IClass(id="Book", label="Book",
                   definition="A library item."),
        ],
        object_properties=[
            IObjectProperty(id="borrowings", domain="Reader", range="Book",
                            inverse_of="", decision_type="explicit"),
        ],
        data_properties=[
            IDataProperty(id="readerId", domain="Reader", datatype="string",
                          decision_type="explicit"),
            IDataProperty(id="title", domain="Book", datatype="string",
                          decision_type="explicit"),
        ],
        constraints=[
            IConstraint(element="Reader.readerId", constraint="required",
                        support_status="explicit"),
        ],
        unresolved=[],
    )

    yaml_text = build_linkml(im, "test-template", "test_template")
    parsed = yaml.safe_load(yaml_text)

    # 1. YAML 包含必须有 schema 名称和版本
    assert parsed.get("name") == "test_template", f"Expected name, got {parsed.get('name')}"
    assert "version" in parsed, "Missing version"

    # 2. YAML 包含 Document 根类
    classes = parsed.get("classes", {})
    assert "Document" in classes, "Missing Document (tree_root) class"
    assert classes["Document"].get("tree_root") == True, "Document not tree_root"

    # 3. 文档类包含实体复数槽位
    doc_attrs = classes["Document"].get("attributes", {})
    assert "Readers" in doc_attrs, f"Missing Readers slot, got {list(doc_attrs.keys())}"
    assert "Books" in doc_attrs, f"Missing Books slot, got {list(doc_attrs.keys())}"

    # 4. 实体类定义存在
    assert "Reader" in classes, "Missing Reader class"
    assert "Book" in classes, "Missing Book class"

    # 5. 实体类包含对应属性
    reader_attrs = classes["Reader"].get("attributes", {})
    assert "readerId" in reader_attrs, f"Missing readerId in Reader, got {list(reader_attrs.keys())}"
    assert reader_attrs["readerId"]["range"] == "string"

    book_attrs = classes["Book"].get("attributes", {})
    assert "title" in book_attrs, f"Missing title in Book, got {list(book_attrs.keys())}"
    assert "borrowings" in reader_attrs, f"Missing borrowings in Reader, got {list(reader_attrs.keys())}"
    assert reader_attrs["borrowings"]["range"] == "Book"


def test_build_linkml_with_inverse():
    """中间模型中带有 inverse_of 的 object property 应映射到 LinkML inverse 字段。"""
    im = IntermediateModel(
        classes=[
            IClass(id="Reader", label="Reader"),
            IClass(id="BorrowingRecord", label="BorrowingRecord"),
        ],
        object_properties=[
            IObjectProperty(id="borrowings", domain="Reader", range="BorrowingRecord",
                            inverse_of="reader", decision_type="explicit"),
            IObjectProperty(id="reader", domain="BorrowingRecord", range="Reader",
                            inverse_of="borrowings", decision_type="explicit"),
        ],
        data_properties=[],
        constraints=[],
        unresolved=[],
    )

    yaml_text = build_linkml(im, "test-inv", "test_inv")
    parsed = yaml.safe_load(yaml_text)
    classes = parsed.get("classes", {})

    reader_attrs = classes["Reader"].get("attributes", {})
    borrowing_attrs = classes["BorrowingRecord"].get("attributes", {})

    assert "borrowings" in reader_attrs
    assert reader_attrs["borrowings"].get("inverse") == "reader", \
        f"Reader.borrowings 应含有 inverse='reader', 实际为 {reader_attrs['borrowings'].get('inverse')}"

    assert "reader" in borrowing_attrs
    assert borrowing_attrs["reader"].get("inverse") == "borrowings", \
        f"BorrowingRecord.reader 应含有 inverse='borrowings', 实际为 {borrowing_attrs['reader'].get('inverse')}"


def test_build_linkml_with_unresolved():
    """带 unresolved/负例的模型也应能正常生成模板。"""
    im = IntermediateModel(
        classes=[
            IClass(id="BorrowingRecord", label="BorrowingRecord",
                   definition="A borrowing event."),
            IClass(id="NonExistentStub", label="NonExistentStub",
                   definition="Stub for dangling range."),
        ],
        object_properties=[
            IObjectProperty(id="invalidRef", domain="BorrowingRecord",
                            range="NonExistentClass",
                            inverse_of="", decision_type="unconfirmed"),
        ],
        data_properties=[
            IDataProperty(id="borrowDate", domain="BorrowingRecord",
                          datatype="date", decision_type="explicit"),
        ],
        constraints=[],
        unresolved=[
            IUnresolved(
                element="BorrowingRecord.invalidRef",
                reason="range 'NonExistentClass' 引用了未定义的类 NonExistentClass",
                candidates=["NonExistentClass", "string", "请补充或修正"],
                conflict_type="dangling_range",
            ),
        ],
    )

    yaml_text = build_linkml(im, "test-neg", "test_neg")
    parsed = yaml.safe_load(yaml_text)

    classes = parsed.get("classes", {})
    assert "Document" in classes, "Missing Document class"
    assert "BorrowingRecord" in classes, "Missing BorrowingRecord class"

    # NonExistentClass 不应自动添加桩类，应保留为悬空引用
    assert "NonExistentClass" not in classes, (
        "NonExistentClass 不应自动添加桩类；缺失 range 应保留悬空引用。"
    )

    borrow_attrs = classes["BorrowingRecord"].get("attributes", {})
    assert "invalidRef" in borrow_attrs, "Missing invalidRef"
    assert borrow_attrs["invalidRef"]["range"] == "NonExistentClass", \
        f"Expected NonExistentClass, got {borrow_attrs['invalidRef']['range']}"



def test_pluralize():
    """_pluralize 辅助函数的基本行为。"""
    assert _pluralize("Reader") == "Readers"
    assert _pluralize("Book") == "Books"
    assert _pluralize("BorrowingRecord") == "BorrowingRecords"
    # Ends with 'y', not preceded by 'a','e','o','u' -> 'ies'
    assert _pluralize("Property") == "Properties"
    # Ends with 's' -> 'ses'
    # Ends with 's' -> 'ses'
    assert _pluralize("Class") == "Classes"


def test_assemble_entrypoint():
    """验证 assemble 入口：最小 TBoxFragment 和临时目录，检查中间模型和模板。"""
    import tempfile
    import shutil

    frag1 = TBoxFragment(
        competency_question="Who are the readers?",
        evidence_id=["E1"],
        classes=[ClassDef(
            name="Reader",
            description="A library patron.",
            attributes=[AttributeDef(name="readerId", range="string", decision_type="explicit"),
                         AttributeDef(name="borrowings", range="BorrowingRecord", decision_type="explicit")],
            inverse_relations=[InverseDef(property_name="borrowings", inverse_range="Reader")],
        )],
    )
    frag2 = TBoxFragment(
        competency_question="What is a borrowing record?",
        evidence_id=["E2"],
        classes=[ClassDef(
            name="BorrowingRecord",
            description="A borrowing event.",
            attributes=[
                AttributeDef(name="reader", range="Reader", decision_type="explicit"),
                AttributeDef(name="borrowDate", range="date", decision_type="explicit"),
            ],
            inverse_relations=[InverseDef(property_name="reader", inverse_range="BorrowingRecord")],
        )],
    )
    frag3 = TBoxFragment(
        competency_question="What is a book?",
        evidence_id=["E3"],
        classes=[ClassDef(
            name="Book",
            description="A library item.",
            attributes=[
                AttributeDef(name="title", range="string", decision_type="explicit"),
                AttributeDef(name="isbn", range="string", decision_type="explicit"),
            ],
        )],
    )
    frags = [frag1, frag2, frag3]

    out_dir = Path(tempfile.mkdtemp(prefix="cq2linkml_test_assemble_"))
    try:
        template_path, im = assemble(frags, out_dir, "test-lib", "TestLibrary")
        # 检查中间模型：三类 Reader, BorrowingRecord, Book
        class_names = {c.id for c in im.classes}
        assert "Reader" in class_names, f"Missing Reader, got {class_names}"
        assert "BorrowingRecord" in class_names
        assert "Book" in class_names

        # 检查 inverse_of 配对
        reader_prop = next((p for p in im.object_properties if p.id == "reader"), None)
        borrowings_prop = next((p for p in im.object_properties if p.id == "borrowings"), None)
        assert reader_prop is not None, "Missing reader object property"
        assert borrowings_prop is not None, "Missing borrowings object property"
        assert reader_prop.inverse_of == "borrowings", f"reader.inverse_of should be 'borrowings', got '{reader_prop.inverse_of}'"
        assert borrowings_prop.inverse_of == "reader", f"borrowings.inverse_of should be 'reader', got '{borrowings_prop.inverse_of}'"

        # 检查模板文件
        assert template_path.exists(), f"Template not found at {template_path}"
        yaml_text = template_path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(yaml_text)
        classes = parsed.get("classes", {})
        assert "Reader" in classes
        assert "BorrowingRecord" in classes
        assert "Book" in classes
        assert "Document" in classes

        # 检查模板中的 inverse 字段
        reader_attrs = classes["BorrowingRecord"].get("attributes", {})
        assert "reader" in reader_attrs
        assert reader_attrs["reader"].get("inverse") == "borrowings", \
            f"Template BorrowingRecord.reader.inverse should be 'borrowings', got {reader_attrs['reader'].get('inverse')}"

        borrowings_attrs = classes["Reader"].get("attributes", {})
        assert "borrowings" in borrowings_attrs
        assert borrowings_attrs["borrowings"].get("inverse") == "reader", \
            f"Template Reader.borrowings.inverse should be 'reader', got {borrowings_attrs['borrowings'].get('inverse')}"

        # 验证模板 SchemaView 可解析
        from cq2linkml.validate import validate_template
        template_errors = validate_template(template_path)
        assert template_errors == [], f"Template schema validation failed: {template_errors}"

    finally:
        shutil.rmtree(out_dir, ignore_errors=True)

