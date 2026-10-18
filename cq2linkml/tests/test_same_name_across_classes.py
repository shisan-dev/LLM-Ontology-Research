"""回归测试：验证跨类同名属性不被误判重复（20161016 fix）。

场景：之前 check_fragment_semantics 用裸属性名 seen_attrs
导致不同类的同名属性（如 Project.name + Organization.name）被误判为重复。

这个测试验证：
1. 跨类同名属性 → 不报错
2. 同一类内同名属性 → 仍报错
3. 重放真实失败的 TBox 响应 → 现在通过
"""
import json
from pathlib import Path


from cq2linkml.schema import (
    check_fragment_semantics, parse_fragment, TBoxFragment,
    ClassDef, AttributeDef, EvidenceItem
)


def test_same_attr_name_across_classes_is_ok():
    """不同类拥有同名属性（如 Project.name + Organization.name）不应报错。"""
    frag = TBoxFragment(
        competency_question="Test",
        evidence_id=["E1"],
        classes=[
            ClassDef(
                name="Project",
                description="A project.",
                attributes=[
                    AttributeDef(name="name", range="string", decision_type="explicit"),
                ],
            ),
            ClassDef(
                name="Organization",
                description="An organization.",
                attributes=[
                    AttributeDef(name="name", range="string", decision_type="explicit"),
                ],
            ),
        ],
    )
    errors = check_fragment_semantics(frag)
    assert not errors, f"跨类同名属性不应报错，但得到：{errors}"


def test_same_attr_name_within_same_class_is_error():
    """同一类内同名属性仍应被检测为重复。"""
    frag = TBoxFragment(
        competency_question="Test",
        evidence_id=["E1"],
        classes=[
            ClassDef(
                name="Project",
                description="A project.",
                attributes=[
                    AttributeDef(name="name", range="string", decision_type="explicit"),
                    AttributeDef(name="name", range="integer", decision_type="explicit"),
                ],
            ),
        ],
    )
    errors = check_fragment_semantics(frag)
    assert errors, "同一类内同名属性应报错"
    assert "Project.name" in errors[0], f"错误应提及限定名 Project.name，但得到：{errors[0]}"


def test_replay_failed_tbox_response_now_passes():
    """重放 20261015 失败运行的 cq_004 TBox 响应（含 Project.name + Organization.name）。"""
    response_text = r"""{
      "competency_question": "“神经符号知识库”项目的合作单位是哪个机构？",
      "evidence_id": ["S1"],
      "classes": [
        {
          "name": "Project",
          "description": "科研项目，代表一个有组织、有资助的研究活动",
          "attributes": [
            {
              "name": "name",
              "range": "string",
              "description": "项目名称",
              "multivalued": false,
              "evidence_quote": "神经符号知识库",
              "decision_type": "explicit"
            },
            {
              "name": "cooperatingInstitution",
              "range": "Organization",
              "description": "项目的合作单位",
              "multivalued": false,
              "evidence_quote": "合作单位是临江大学知识工程实验室",
              "decision_type": "explicit"
            }
          ],
          "inverse_relations": [],
          "constraints": [],
          "is_query_only": false
        },
        {
          "name": "Organization",
          "description": "机构，代表大学、实验室等组织实体",
          "attributes": [
            {
              "name": "name",
              "range": "string",
              "description": "机构名称",
              "multivalued": false,
              "evidence_quote": "临江大学知识工程实验室",
              "decision_type": "explicit"
            }
          ],
          "inverse_relations": [],
          "constraints": [],
          "is_query_only": false
        }
      ],
      "unresolved": []
    }"""
    frag, errs = parse_fragment(response_text)
    assert frag is not None, f"解析失败：{errs}"
    assert not errs, f"解析有错误：{errs}"
    sem_errs = check_fragment_semantics(frag)
    assert not sem_errs, (
        f"重放失败：跨类同名属性（Project.name + Organization.name）"
        f"被误判为重复。语义错误：{sem_errs}"
    )


def test_cq001_person_name_and_degree_name_is_ok():
    """cq_001 也有类似模式（Person.name + Degree.degreeName），确认全部通过。"""
    frag = TBoxFragment(
        competency_question="Test",
        evidence_id=["E1"],
        classes=[
            ClassDef(name="Person", description="A person",
                     attributes=[AttributeDef(name="name", range="string", decision_type="explicit")]),
            ClassDef(name="Degree", description="A degree",
                     attributes=[AttributeDef(name="degreeName", range="string", decision_type="explicit")]),
            ClassDef(name="University", description="A university",
                     attributes=[AttributeDef(name="universityName", range="string", decision_type="explicit")]),
            ClassDef(name="College", description="A college",
                     attributes=[AttributeDef(name="collegeName", range="string", decision_type="explicit")]),
        ],
    )
    errors = check_fragment_semantics(frag)
    assert not errors, f"多个不同类的不同属性名不应报错：{errors}"


def test_three_classes_same_name():
    """三个不同的类有同名属性 none 也不报错。"""
    frag = TBoxFragment(
        competency_question="Test",
        evidence_id=["E1"],
        classes=[
            ClassDef(name="Alpha", description="",
                     attributes=[AttributeDef(name="value", range="string", decision_type="explicit")]),
            ClassDef(name="Beta", description="",
                     attributes=[AttributeDef(name="value", range="integer", decision_type="explicit")]),
            ClassDef(name="Gamma", description="",
                     attributes=[AttributeDef(name="value", range="float", decision_type="explicit")]),
        ],
    )
    errors = check_fragment_semantics(frag)
    assert not errors, f"三个不同类的同名属性 'value' 不应报错：{errors}"
import pytest

from cq2linkml.schema import IntermediateModel, IClass, IDataProperty
from cq2linkml.validate import validate_consistency


@pytest.mark.parametrize('second_type', ['string', 'integer'])
def test_intermediate_cross_class_local_names_are_independent(second_type):
    im = IntermediateModel(classes=[IClass(id='Student'), IClass(id='Teacher')],
        data_properties=[IDataProperty(id='name', domain='Student'),
                         IDataProperty(id='name', domain='Teacher', datatype=second_type)])
    assert validate_consistency(im) == []


def test_intermediate_same_class_same_kind_duplicates_still_fail():
    im = IntermediateModel(classes=[IClass(id='Student')], data_properties=[
        IDataProperty(id='name', domain='Student'),
        IDataProperty(id='name', domain='Student', datatype='integer')])
    assert any('Student.name' in error for error in validate_consistency(im))

