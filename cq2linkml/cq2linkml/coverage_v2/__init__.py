"""Opt-in coverage V2. See README.md for JSON contracts and fake-client examples."""
from .contracts import CoverageV2Config, CoverageV2Result, Requirement, RequirementPlan, AuditReport, ablation_configs
from .requirements import load_plan
from .audit import audit_requirements
from .candidates import adopt_candidates
from .patches import apply_patch
from .controller import run_coverage_v2

__all__ = ['CoverageV2Config', 'CoverageV2Result', 'Requirement', 'RequirementPlan', 'AuditReport',
           'ablation_configs', 'load_plan', 'audit_requirements', 'adopt_candidates', 'apply_patch', 'run_coverage_v2']
