"""Execution profiles: which providers a run may use, decided by cost and hardware.

Profiles (see the V3 mission, Phase 1):

* ``LOCAL_CPU``          local, CPU-only providers (no network cost).
* ``LOCAL_GPU``          local providers that need a GPU.
* ``FREE_CLOUD``         free or free-quota hosted providers.
* ``AUTHORIZED_PAID``    paid providers. Only ever used when the run names this profile explicitly.

Rules enforced here:

* The default is ``LOCAL_CPU``, so the default configuration needs no network cost.
* A paid provider is never chosen automatically. It is reachable only when
  ``AUTHORIZED_PAID`` appears in the requested profiles.
* Classification uses the declared ``cost_class`` and ``hardware`` of a provider spec. Free-text
  hardware requirements belong to no profile and are never selected.
* This module decides eligibility and order only. Availability, authorization and budgets are
  still enforced by ``core.provider_runtime``.
"""
from __future__ import annotations

import re
from typing import Iterable, Mapping, Sequence

from core import provider_runtime as pr

LOCAL_CPU = "LOCAL_CPU"
LOCAL_GPU = "LOCAL_GPU"
FREE_CLOUD = "FREE_CLOUD"
AUTHORIZED_PAID = "AUTHORIZED_PAID"
PROFILES: tuple[str, ...] = (LOCAL_CPU, LOCAL_GPU, FREE_CLOUD, AUTHORIZED_PAID)
DEFAULT_PROFILES: tuple[str, ...] = (LOCAL_CPU,)
ENV_VAR = "STUDIO_EXECUTION_PROFILES"

_LOCAL_COSTS = frozenset({"local", "free"})
_FREE_HOSTED_COSTS = frozenset({"free", "free_quota"})
_PROFILE_NAME = re.compile(r"^[A-Z_]+$")


def profile_of(spec: pr.ProviderSpec) -> str | None:
    """Return the single profile a spec belongs to, or ``None`` when it fits none."""
    if spec.cost_class in pr.PAID_COST_CLASSES:
        return AUTHORIZED_PAID
    if spec.cost_class in _LOCAL_COSTS and spec.hardware == "cpu":
        return LOCAL_CPU
    if spec.cost_class in _LOCAL_COSTS and spec.hardware == "gpu":
        return LOCAL_GPU
    if spec.cost_class in _FREE_HOSTED_COSTS and spec.hardware == "remote":
        return FREE_CLOUD
    return None


def parse_profiles(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """Parse a comma-separated profile list. Empty or missing means the safe default."""
    if value is None:
        return DEFAULT_PROFILES
    items = value.split(",") if isinstance(value, str) else list(value)
    names = [str(item).strip().upper() for item in items if str(item).strip()]
    if not names:
        return DEFAULT_PROFILES
    unknown = [name for name in names if name not in PROFILES]
    if unknown:
        raise ValueError(f"unknown execution profile(s): {', '.join(unknown)}; allowed: {', '.join(PROFILES)}")
    if len(set(names)) != len(names):
        raise ValueError("execution profiles must not repeat")
    return tuple(names)


def requested_profiles(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Profiles for this run, read from ``STUDIO_EXECUTION_PROFILES``. Unset means the default."""
    import os

    source = os.environ if env is None else env
    return parse_profiles(source.get(ENV_VAR))


def chain(kind: str, requested: Sequence[str], registry: pr.ProviderRegistry,
          *, language: str | None = None) -> list[pr.ProviderSpec]:
    """Providers of ``kind`` that the requested profiles permit, in profile order then priority.

    A provider in an unrequested profile is never returned. That includes every paid provider
    unless ``AUTHORIZED_PAID`` was requested explicitly.
    """
    allowed = parse_profiles(list(requested))
    ordered: list[pr.ProviderSpec] = []
    for profile in allowed:
        candidates = [spec for spec in registry.route(kind, language) if profile_of(spec) == profile]
        ordered.extend(sorted(candidates, key=lambda spec: (spec.priority, spec.provider_id)))
    seen: set[str] = set()
    unique = []
    for spec in ordered:
        if spec.provider_id not in seen:
            seen.add(spec.provider_id)
            unique.append(spec)
    return unique


def paid_providers_reachable(requested: Sequence[str]) -> bool:
    return AUTHORIZED_PAID in parse_profiles(list(requested))
