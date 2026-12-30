"""Policy-driven model routing for TaskWorkflow through the OpenCode adapter.

The canonical policy lives in ``agents/roles.json`` (``model_policy``) and the
candidate classes in ``agents/model-registry.json``.  This module only selects
a concrete OpenCode model string from those generated artifacts and enforces it
on OpenCode argv; it never calls a provider directly and never upgrades a
candidate's ``TARGET_UNQUALIFIED`` status.  Legacy tasks without
``TaskSpec.model_policy`` are not routed by this module.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping

from . import telemetry
from .models import TaskSpec

SCHEMA = "agent-factory.model-routing/1"
LEVEL_ORDER = {"L1": 1, "L2": 2, "L3": 3}
ALLOWED_INPUT_FIELDS = {"profile", "level", "task_class", "escalation_reason", "policy_status"}
_PLACEHOLDER_MODELS = {"UNAVAILABLE", "QUALIFIED-FRONTIER"}


class RoutingError(ValueError):
    """Task model policy cannot be routed or violated policy enforcement."""


def _policy_root(spec: TaskSpec, plugin_root: str | os.PathLike[str] | None = None) -> Path:
    candidates: list[Path] = []
    if plugin_root is not None and str(plugin_root).strip():
        candidates.append(Path(plugin_root).expanduser())
    if getattr(spec, "plugin_root", None):
        candidates.append(Path(spec.plugin_root).expanduser())
    env_root = os.environ.get("FACTORY_PLUGIN_ROOT")
    if env_root:
        candidates.append(Path(env_root).expanduser())
    # Local source checkout / installed editable package: factory/src/agent_factory/model_routing.py
    candidates.append(Path(__file__).resolve().parents[3])
    candidates.append(Path.cwd())
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "agents" / "roles.json").is_file() and (
            resolved / "agents" / "model-registry.json"
        ).is_file():
            return resolved
    raise RoutingError(
        "MODEL_POLICY_MISSING: agents/roles.json and agents/model-registry.json "
        "are not available under plugin_root/FACTORY_PLUGIN_ROOT/repository root"
    )


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RoutingError(f"MODEL_POLICY_INVALID: cannot parse {path.name}: {exc}") from exc
    if not isinstance(document, dict):
        raise RoutingError(f"MODEL_POLICY_INVALID: {path.name} must contain a JSON object")
    return document, hashlib.sha256(raw).hexdigest()


def _normalize_input(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise RoutingError("MODEL_POLICY_INVALID: TaskSpec.model_policy must be an object")
    unknown = sorted(set(raw) - ALLOWED_INPUT_FIELDS)
    if unknown:
        raise RoutingError(f"MODEL_POLICY_INVALID: unknown model_policy field(s): {', '.join(unknown)}")
    task_class = raw.get("task_class")
    if not isinstance(task_class, str) or not task_class.strip():
        raise RoutingError("MODEL_POLICY_INVALID: model_policy.task_class is required")
    profile = raw.get("profile")
    if not isinstance(profile, str) or not profile.strip():
        raise RoutingError("MODEL_POLICY_INVALID: model_policy.profile is required")
    level = raw.get("level")
    if level is not None and (not isinstance(level, str) or level not in LEVEL_ORDER):
        raise RoutingError("MODEL_POLICY_INVALID: model_policy.level must be L1, L2 or L3")
    escalation_reason = raw.get("escalation_reason")
    if escalation_reason is not None and (
        not isinstance(escalation_reason, str) or not escalation_reason.strip()
    ):
        raise RoutingError(
            "ESCALATION_REASON_REQUIRED: model_policy.escalation_reason must be a non-empty string when supplied"
        )
    policy_status = raw.get("policy_status")
    if policy_status is not None and (
        not isinstance(policy_status, str) or not policy_status.strip()
    ):
        raise RoutingError("MODEL_POLICY_INVALID: model_policy.policy_status must be a non-empty string")
    return {
        "task_class": task_class.strip(),
        "profile": profile.strip(),
        "level": level,
        "escalation_reason": escalation_reason.strip() if isinstance(escalation_reason, str) else None,
        "policy_status": policy_status.strip() if isinstance(policy_status, str) else None,
    }


def _validate_policy_document(policy: Any) -> dict[str, Any]:
    if not isinstance(policy, Mapping):
        raise RoutingError("MODEL_POLICY_INVALID: roles.json has no model_policy object")
    if policy.get("schema") != "alphadev.model-policy/1":
        raise RoutingError("MODEL_POLICY_INVALID: unsupported model_policy schema")
    if policy.get("status") != "TARGET_POLICY_UNQUALIFIED":
        raise RoutingError("MODEL_POLICY_INVALID: model_policy status must be TARGET_POLICY_UNQUALIFIED")
    profiles = policy.get("profiles")
    routing = policy.get("task_routing")
    if not isinstance(profiles, Mapping) or not isinstance(routing, list):
        raise RoutingError("MODEL_POLICY_INVALID: model_policy profiles/task_routing are malformed")
    return dict(policy)


def _is_placeholder_candidate(candidate: Mapping[str, Any]) -> bool:
    provider = str(candidate.get("provider") or "").strip()
    model = str(candidate.get("model") or "").strip()
    return (
        not provider
        or not model
        or provider.lower().startswith("qualified-")
        or model.upper() in _PLACEHOLDER_MODELS
        or model.lower().startswith("qualified-")
    )


def _model_flag(argv: list[Any]) -> tuple[int | None, str | None]:
    for index, arg in enumerate(argv):
        if not isinstance(arg, str):
            continue
        if arg in ("-m", "--model") and index + 1 < len(argv):
            return index, str(argv[index + 1])
        if arg.startswith("--model="):
            return index, arg.split("=", 1)[1]
    return None, None


def validate_model_policy(
    spec: TaskSpec,
    *,
    plugin_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Validate and resolve one TaskSpec policy. Legacy None returns NOT_RUN."""
    if spec.model_policy is None:
        return {"schema": SCHEMA, "status": "NOT_RUN", "reason": "no model_policy supplied"}
    return resolve_model_routing(spec, plugin_root=plugin_root)


def resolve_model_routing(
    spec: TaskSpec,
    *,
    plugin_root: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Resolve policy to a concrete OpenCode model and enforce it on argv."""
    if spec.model_policy is None:
        raise RoutingError("MODEL_POLICY_INVALID: resolve_model_routing requires TaskSpec.model_policy")
    raw = _normalize_input(spec.model_policy)
    root = _policy_root(spec, plugin_root)
    roles_path = root / "agents" / "roles.json"
    registry_path = root / "agents" / "model-registry.json"
    roles, roles_sha = _load_json(roles_path)
    registry, registry_sha = _load_json(registry_path)
    policy = _validate_policy_document(roles.get("model_policy"))

    routes = {row.get("task_class"): row for row in policy.get("task_routing", []) if isinstance(row, Mapping)}
    route = routes.get(raw["task_class"])
    if not isinstance(route, Mapping):
        raise RoutingError(
            f"MODEL_POLICY_INVALID: task_class {raw['task_class']!r} is not in model_policy.task_routing"
        )
    base_level = str(route.get("level") or "")
    base_profile = str(route.get("profile") or "")
    effective_level = raw["level"] or base_level
    effective_profile = raw["profile"] or base_profile
    if effective_level not in LEVEL_ORDER:
        raise RoutingError(f"MODEL_POLICY_INVALID: task baseline level {base_level!r} is unsupported")
    if LEVEL_ORDER[effective_level] < LEVEL_ORDER[base_level]:
        raise RoutingError(
            f"MODEL_POLICY_INVALID: requested level {effective_level} is below task baseline {base_level}"
        )
    profiles = policy["profiles"]
    if effective_profile not in profiles:
        raise RoutingError(f"MODEL_POLICY_INVALID: unknown model profile {effective_profile!r}")
    profile_cfg = profiles[effective_profile]
    if not isinstance(profile_cfg, Mapping):
        raise RoutingError(f"MODEL_POLICY_INVALID: profile {effective_profile!r} is malformed")
    if effective_profile == "deterministic":
        if effective_level != base_level:
            raise RoutingError("MODEL_POLICY_INVALID: deterministic profile cannot be escalated")
    else:
        profile_level = profile_cfg.get("level")
        if profile_level != effective_level:
            raise RoutingError(
                f"MODEL_POLICY_INVALID: profile {effective_profile!r} requires level {profile_level!r}, got {effective_level}"
            )
    escalated = (
        LEVEL_ORDER[effective_level] > LEVEL_ORDER[base_level]
        or effective_profile != base_profile
    )
    escalation_reason = raw["escalation_reason"]
    if escalated and not escalation_reason:
        raise RoutingError(
            "ESCALATION_REASON_REQUIRED: escalation to "
            f"{effective_level}/{effective_profile} from {base_level}/{base_profile} requires escalation_reason"
        )
    if not escalated and escalation_reason:
        # A supplied reason is still recorded; it does not by itself grant an escalation.
        pass

    selected_model: str | None = None
    capability_profile: str | None = None
    qualification: str | None = None
    if effective_profile != "deterministic":
        capability_profile = str(profile_cfg.get("profile") or "")
        reg_profiles = registry.get("profiles")
        if not isinstance(reg_profiles, Mapping) or capability_profile not in reg_profiles:
            raise RoutingError(
                f"NO_ROUTABLE_MODEL: registry has no capability profile {capability_profile!r}"
            )
        reg_profile = reg_profiles.get(capability_profile)
        candidates = reg_profile.get("candidates") if isinstance(reg_profile, Mapping) else None
        if not isinstance(candidates, list):
            raise RoutingError(f"NO_ROUTABLE_MODEL: capability profile {capability_profile!r} has no candidates")
        valid: list[Mapping[str, Any]] = []
        for candidate in candidates:
            if not isinstance(candidate, Mapping) or _is_placeholder_candidate(candidate):
                continue
            valid.append(candidate)
        if not valid:
            raise RoutingError(
                f"NO_ROUTABLE_MODEL: capability profile {capability_profile!r} has no concrete OpenCode candidate"
            )
        chosen = valid[0]
        selected_model = f"{chosen['provider']}/{chosen['model']}"
        qualification = str(chosen.get("qualification") or "UNKNOWN")

    routed_steps: list[list[str]] = []
    injected = 0
    verified = 0
    opencode_steps = 0
    non_opencode_steps = 0
    for original in spec.agent_steps:
        argv = [str(item) for item in original]
        if not telemetry.is_opencode(argv):
            non_opencode_steps += 1
            routed_steps.append(argv)
            continue
        opencode_steps += 1
        if effective_profile == "deterministic":
            raise RoutingError(
                "DETERMINISTIC_POLICY_FORBIDS_MODEL: deterministic profile cannot run an OpenCode step"
            )
        index, explicit_model = _model_flag(argv)
        if explicit_model is not None:
            if explicit_model != selected_model:
                raise RoutingError(
                    f"MODEL_POLICY_MISMATCH: step selects {explicit_model!r}, policy selects {selected_model!r}"
                )
            verified += 1
            routed_steps.append(argv)
            continue
        if "run" not in argv:
            raise RoutingError("MODEL_POLICY_ENFORCEMENT_FAILED: OpenCode step has no 'run' subcommand")
        argv = [*argv[: argv.index("run") + 1], "-m", str(selected_model), *argv[argv.index("run") + 1 :]]
        injected += 1
        routed_steps.append(argv)

    review_model = spec.review_model
    if spec.reviewer == "opencode":
        if not isinstance(review_model, str) or "/" not in review_model:
            raise RoutingError(
                "MODEL_POLICY_ENFORCEMENT_FAILED: OpenCode reviewer requires a provider/model review_model"
            )
        review_model = review_model.strip()

    result: dict[str, Any] = {
        "schema": SCHEMA,
        "status": "ESCALATED" if escalated else "ROUTED",
        "task_class": raw["task_class"],
        "base_level": base_level,
        "base_profile": base_profile,
        "effective_level": effective_level,
        "effective_profile": effective_profile,
        "escalated": escalated,
        "escalation_reason": escalation_reason,
        "policy_status": raw["policy_status"],
        "capability_profile": capability_profile,
        "selected_model": selected_model,
        "candidate_qualification": qualification,
        "qualification_claimed": False,
        "policy_ref": {"path": "agents/roles.json", "sha256": roles_sha},
        "registry_ref": {"path": "agents/model-registry.json", "sha256": registry_sha},
        "enforcement": {
            "opencode_steps": opencode_steps,
            "non_opencode_steps": non_opencode_steps,
            "models_injected": injected,
            "models_verified": verified,
            "review_model": review_model,
        },
        "routed_agent_steps": routed_steps,
        "routed_review_model": review_model,
    }
    return result


def receipt_summary(result: Mapping[str, Any]) -> dict[str, Any]:
    """Return the receipt-safe subset (never includes prompt-bearing argv)."""
    return {key: value for key, value in result.items() if key not in {"routed_agent_steps", "routed_review_model"}}


__all__ = [
    "RoutingError",
    "SCHEMA",
    "resolve_model_routing",
    "validate_model_policy",
    "receipt_summary",
]
