"""Resolve the actual frozen adapter dependencies in an isolated interpreter."""

import contextlib
import io
from pathlib import Path
import sys
import harness as h

mode = sys.argv[1]
files = []
sys.path.insert(0, str(h.LEGACY / "本体构建/外部框架对照实验"))
with contextlib.redirect_stdout(io.StringIO()):
    import external as e

    files += e.prior.generation_dependencies()
    files += [e.ROOT / "external.py", e.ROOT / "protocol.json"]
    if mode == "evaluation":
        import semantic_scores as official
        import evaluate_study as evaluator

        official.modules()
        for domain in ("wine", "awo"):
            files.append(
                h.OLD
                / f"sources/cq4oe/CQ2Onto/00_gold_standard/{domain}/ontology/sub_{domain}.owl"
            )
    for mod in list(sys.modules.values()):
        name = getattr(mod, "__file__", None)
        if (
            name
            and str(name).endswith(".py")
            and (
                Path(name).is_relative_to(h.PROJECT)
                or Path(name).is_relative_to(h.LEGACY)
            )
        ):
            files.append(Path(name))
print(
    __import__("json").dumps(
        sorted(set(str(p.resolve()) for p in files if p.is_file()))
    )
)
