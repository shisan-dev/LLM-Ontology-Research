"""One state per interpreter. Never imports old and new generation together."""

from __future__ import annotations
import argparse
from pathlib import Path
import sys
import traceback
import harness as h
from client import QueueClient


def legacy(job, out, work, protocol):
    sys.path.insert(0, str(h.LEGACY / "本体构建/外部框架对照实验"))
    import external as e

    e.OUT = work
    # No global configuration writes; only this fresh child's storage/client factory.
    e.prior.previous.QueueClient = lambda model, prefix, output: QueueClient(
        model, job["job_id"], out
    )
    variant = "A_original" if job["variant"] == "A_original" else "requirements_generic"
    native = e.run_variant(job, variant)
    directory = Path(native["output"])
    if job["variant"] != "ordinary_review" or native["state"] != "success":
        return native, directory
    from rdflib.compare import isomorphic

    base_graph, _ = h.find_graph(directory)
    draft_graph, _ = h.find_graph(directory / "draft")
    if (
        base_graph is not None
        and draft_graph is not None
        and isomorphic(base_graph, draft_graph)
    ):
        native["stop_reason"] = "no_op"
        return native, directory
    cov = e.prior.coverage_module()
    cqs = h.read(job["cq_file"])
    requirements = h.read(directory / "requirements.json")
    fragments = [
        e.prior.TBoxFragment.model_validate(f)
        for f in h.read(directory / "fragments.json")
    ]
    # Replay client sequence starts after the frozen base chain (including format retries).
    client = QueueClient(job["model"], job["job_id"], out)
    client.counter = len(native["request_ids"])
    client.ids = list(native["request_ids"])
    stop = "round_limit"
    for index in range(1, protocol["ordinary_extra_review_passes"] + 1):
        target = directory / f"ordinary-round-{index}"
        before, _ = h.find_graph(directory)
        try:
            patch = e.prior.checked_json(
                client,
                cov.build_patch_prompt(cqs, requirements, fragments, policy="generic"),
                target,
                cov.parse_patch,
                "patch",
            )
            revised, audit = cov.apply_additions(fragments, patch, requirements)
            h.save(target / "patch-audit.json", audit)
            e.prior.previous.emit(revised, target)
            after, _ = h.find_graph(target)
            from rdflib.compare import isomorphic

            h.save(
                target / "snapshot.json",
                {"round": index, "graph_changed": not isomorphic(before, after)},
            )
            # Preserve every round; final native artifacts copied via shared graph contract later.
            fragments = revised
            if isomorphic(before, after):
                stop = "no_op"
                directory = target
                break
            directory = target
        except Exception as exc:
            native.update(
                state="failed",
                stop_reason="stage_failed",
                error=type(exc).__name__ + ": " + str(exc),
            )
            break
    else:
        stop = "round_limit"
    native["request_ids"] = client.ids
    native.setdefault("stop_reason", stop)
    return native, directory


def v2(job, out, work, protocol):
    sys.path.insert(0, str(h.CHECKOUT / "cq2linkml"))
    from cq2linkml.coverage_v2 import run_coverage_v2, CoverageV2Config
    from cq2linkml.merge import fragments_to_intermediate, build_linkml
    from cq2linkml.export import export_owl, export_owl_rdfxml, save_schema_mapping
    import cq2linkml.coverage_v2 as actual

    if not Path(actual.__file__).resolve().is_relative_to(h.CHECKOUT):
        raise RuntimeError("V2 imported outside current checkout")
    budget = protocol["arms"][job["variant"]]
    config = CoverageV2Config(
        max_attempts=budget["max_attempts"],
        total_token_budget=budget["total_token_budget"],
        repair_rounds=protocol["repair_rounds"],
        stage_retries=protocol["format_retries"],
    )
    cqs = h.read(job["cq_file"])
    client = QueueClient(job["model"], job["job_id"], out)
    result = run_coverage_v2(client, cqs, "", work / "stage_tbox", config)
    native = {
        "state": result.state,
        "stop_reason": result.stop_reason,
        "errors": result.errors,
        "request_ids": client.ids,
        "usage": result.usage,
        "import_path": actual.__file__,
    }
    if result.fragments:
        im, merge_log, unresolved = fragments_to_intermediate(result.fragments)
        h.save(work / "intermediate.json", im.model_dump(mode="json"))
        h.save(work / "merge-log.json", merge_log)
        export_owl(im, file_path=work / "ontology.ttl", language="en")
        export_owl_rdfxml(im, file_path=work / "ontology.owl", language="en")
        save_schema_mapping(im, work)
        try:
            (work / "template.yaml").write_text(build_linkml(im))
            native["linkml_status"] = "supported"
        except Exception as exc:
            native.update(
                linkml_status="unsupported",
                linkml_error=str(exc),
                linkml_report=getattr(exc, "report", None),
            )
        draft = h.read(work / "stage_tbox/draft.json")
        # Actual draft contract is a list of model fragments (or wrapped fragments).
        from cq2linkml.schema import TBoxFragment

        draft_values = draft.get("fragments", []) if isinstance(draft, dict) else draft
        dim, _, _ = fragments_to_intermediate(
            [TBoxFragment.model_validate(f) for f in draft_values]
        )
        (work / "draft").mkdir(exist_ok=True)
        export_owl(dim, file_path=work / "draft/ontology.ttl", language="en")
    return native, work


def execute(job, out):
    out = Path(out)
    h.check_freeze(out / "generation-inputs.json")
    protocol = h.read(out / "phase.json")["protocol"]
    destination = out / "cells" / job["job_id"]
    destination.mkdir(parents=True, exist_ok=True)
    if (destination / "run.json").exists():
        return h.read(destination / "run.json")
    work = destination / f'attempt-{len(list(destination.glob("attempt-*")))+1:02d}'
    work.mkdir()
    native = {"state": "failed"}
    source = work
    try:
        native, source = (v2 if job["variant"] == "coverage_v2_full" else legacy)(
            job, out, work, protocol
        )
    except Exception as exc:
        native.update(
            state="failed",
            stop_reason="stage_failed",
            error=type(exc).__name__ + ": " + str(exc),
        )
        (work / "error.txt").write_text(traceback.format_exc())
    graph, origin = h.find_graph(source)
    if graph is None:
        graph, origin = h.find_graph(work)
    row = {
        **job,
        "output": str(destination),
        "native_record": native,
        "controller_state": native.get("state"),
        "stop_reason": native.get("stop_reason", ""),
        "last_valid_source": str(origin) if origin else None,
    }
    exports = False
    if graph is not None:
        try:
            row.update(h.persist_graph(graph, destination))
            exports = True
        except Exception as exc:
            row["export_error"] = str(exc)
    row["state"] = h.execution_state(
        graph is not None, native.get("state"), native.get("stop_reason", ""), exports
    )
    row["format_status"] = {
        "turtle": "supported" if exports else "failed",
        "rdfxml": "supported" if exports else "failed",
        "linkml": native.get("linkml_status", "not_common_required"),
    }
    h.save(destination / "run.json", row)
    return row


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("job_id")
    args = p.parse_args()
    phase = h.read(Path(args.out) / "phase.json")
    job = next(x for x in phase["jobs"] if x["job_id"] == args.job_id)
    execute(job, args.out)
