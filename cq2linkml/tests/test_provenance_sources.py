"""Fragment position is not a CQ identity; CQ and fragment provenance stay separate."""
import json

from cq2linkml.export import save_schema_mapping
from cq2linkml.merge import fragments_to_intermediate
from cq2linkml.schema import CQItem, TBoxFragment
from cq2linkml.validate import check_cq_coverage


def _fragment(classes, subclasses=(), cq_id=""):
    fragment = TBoxFragment(
        competency_question="q",
        classes=[{"name": name, "description": ""} for name in classes],
        subclasses=[dict(edge) for edge in subclasses],
    )
    if cq_id:
        fragment.source_cq_id = cq_id
    return fragment


def test_global_draft_and_repair_fragment_do_not_invent_cq_ids():
    draft = _fragment(
        ["Animal", "Carnivore", "WineColor", "RedWine"],
        [{"child": "Carnivore", "parent": "Animal", "source_cq_ids": ["CQ14"]}],
    )
    repair = _fragment(
        ["RedWine"],
        [{"child": "RedWine", "parent": "WineColor", "source_cq_ids": ["CQ2"]}],
    )
    im, _, _ = fragments_to_intermediate([draft, repair])
    edges = {(edge.child, edge.parent): edge for edge in im.subclasses}

    assert edges[("Carnivore", "Animal")].source_cq_ids == ["CQ14"]
    assert edges[("Carnivore", "Animal")].source_fragment_indexes == [1]
    assert edges[("RedWine", "WineColor")].source_cq_ids == ["CQ2"]
    assert edges[("RedWine", "WineColor")].source_fragment_indexes == [2]
    assert all(not cq.startswith("CQ-") for edge in im.subclasses
               for cq in edge.source_cq_ids)
    assert all(not cq for cls in im.classes for cq in cls.source_cq_ids)
    assert {cls.id: cls.source_fragment_indexes for cls in im.classes}[
        "RedWine"] == [1, 2]


def test_explicit_per_cq_fragment_identity_is_preserved_not_positional():
    fragment = _fragment(["Animal", "Herbivore"], cq_id="CQ1")
    im, _, _ = fragments_to_intermediate([fragment])

    assert im.classes[0].source_cq_ids == ["CQ1"]
    assert im.classes[0].source_fragment_indexes == [1]
    assert "CQ-001" not in im.classes[0].source_cq_ids

    coverage = check_cq_coverage(im, [CQItem(cq_id="CQ1", question="q")])
    assert coverage["CQ1"]["classes"] == ["Animal", "Herbivore"]


def test_model_supplied_fragment_cq_id_is_discarded():
    fragment = TBoxFragment(
        competency_question="q", source_cq_id="CQ-untrusted",
        classes=[{"name": "Animal", "description": ""}],
    )
    assert fragment.source_cq_id == ""
    assert "source_cq_id" in fragment.model_dump()


def test_schema_mapping_keeps_cq_and_fragment_provenance_separate(tmp_path):
    fragment = _fragment(
        ["Animal", "Carnivore"],
        [{"child": "Carnivore", "parent": "Animal", "source_cq_ids": ["CQ14"]}],
        cq_id="CQ1",
    )
    im, _, _ = fragments_to_intermediate([fragment])
    save_schema_mapping(im, tmp_path)
    mapping = json.loads((tmp_path / "schema_mapping.json").read_text())

    assert mapping["classes"]["Carnivore"]["source_cqs"] == ["CQ1"]
    assert mapping["classes"]["Carnivore"]["source_fragments"] == [1]
    assert mapping["subclasses"][0]["source_cq_ids"] == ["CQ1", "CQ14"]
    assert mapping["subclasses"][0]["source_fragment_indexes"] == [1]