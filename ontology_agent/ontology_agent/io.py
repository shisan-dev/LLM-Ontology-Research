"""Load / dump ``ontology.json`` (Foundry-style camelCase JSON)."""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from .schema import Ontology
from .validate import OntologyValidationError, ontology_errors


class DuplicateKeyError(ValueError):
    pass


def _no_duplicate_keys(pairs):
    seen = {}
    for k, v in pairs:
        if k in seen:
            raise DuplicateKeyError(f"JSON 对象中键 {k!r} 重复（不能静默覆盖）")
        seen[k] = v
    return seen


def parse_json_strict(text: str):
    return json.loads(text, object_pairs_hook=_no_duplicate_keys)


def pydantic_errors(e: ValidationError) -> list[str]:
    out = []
    for err in e.errors():
        loc = ".".join(str(x) for x in err["loc"])
        out.append(f"{loc}：{err['msg']}")
    return out


def ontology_from_data(data, *, check: bool = True) -> Ontology:
    try:
        ont = Ontology.model_validate(data)
    except ValidationError as e:
        raise OntologyValidationError(pydantic_errors(e)) from None
    if check:
        errors = ontology_errors(ont)
        if errors:
            raise OntologyValidationError(errors)
    return ont


def load_ontology(source: str | Path, *, check: bool = True) -> Ontology:
    """Load from a path or a JSON string; raise OntologyValidationError on problems."""
    if isinstance(source, Path) or (isinstance(source, str) and not source.lstrip().startswith("{")):
        text = Path(source).read_text(encoding="utf-8")
    else:
        text = source
    try:
        data = parse_json_strict(text)
    except (json.JSONDecodeError, DuplicateKeyError) as e:
        raise OntologyValidationError([f"JSON 解析失败：{e}"]) from None
    return ontology_from_data(data, check=check)


def ontology_to_data(ont: Ontology) -> dict:
    return ont.model_dump(mode="json", by_alias=True, exclude_none=True)


def dump_ontology(ont: Ontology) -> str:
    return json.dumps(ontology_to_data(ont), ensure_ascii=False, indent=2) + "\n"


def save_ontology(ont: Ontology, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_ontology(ont), encoding="utf-8")
