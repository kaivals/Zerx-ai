"""
In-memory model registry. Seeded from registry_data.json, then corrected by
live provider discovery (availability, limits, capabilities, pricing).
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum
import json
import os
import logging

logger = logging.getLogger(__name__)

REGISTRY_PATH = os.path.join(os.path.dirname(__file__), "registry_data.json")


class FreeStatus(str, Enum):
    PERMANENT_FREE = "PERMANENT_FREE"
    RECURRING_FREE_TIER = "RECURRING_FREE_TIER"
    LIMITED_FREE_TIER = "LIMITED_FREE_TIER"
    FREE_TRIAL = "FREE_TRIAL"
    PAID_ONLY = "PAID_ONLY"
    DISABLED = "DISABLED"
    UNKNOWN = "UNKNOWN"


class ModelStatus(str, Enum):
    ACTIVE = "active"
    PENDING_VERIFICATION = "pending_verification"
    DISABLED = "disabled"
    DEPRECATED = "deprecated"


ROUTABLE_FREE_STATUSES = (
    FreeStatus.PERMANENT_FREE, FreeStatus.RECURRING_FREE_TIER, FreeStatus.LIMITED_FREE_TIER,
)

# Defaults for models found by discovery rather than curated in the seed file.
AUTO_ADD = {
    # provider: (free_status, routing_weight, priority)
    "openrouter": (FreeStatus.RECURRING_FREE_TIER, 0.5, 50),
    "ollama": (FreeStatus.PERMANENT_FREE, 0.6, 40),
}


@dataclass
class ModelEntry:
    id: str                        # e.g. "openrouter::z-ai/glm-5.3:free"
    provider: str                  # "openrouter" | "groq" | "gemini" | "cloudflare"
    model_id: str                  # provider-native model ID
    display_name: str
    status: ModelStatus
    free_status: FreeStatus
    capabilities: list[str]        # ["reasoning", "coding", "tool_calling", ...]
    context_window: Optional[int]
    max_output_tokens: Optional[int]
    modalities: list[str]          # ["text", "image", "video", "audio"]
    routing_weight: float          # 0.0–1.0, used when no benchmark data
    priority: int                  # lower = higher priority
    quota_requests_per_day: Optional[int] = None
    quota_note: Optional[str] = None
    benchmark_scores: dict = field(default_factory=dict)
    admin_notes: Optional[str] = None
    available: Optional[bool] = None   # None = not yet checked; False = provider no longer lists it
    discovered: bool = False           # added by discovery rather than the curated seed file

    @property
    def is_eligible_for_routing(self) -> bool:
        """Routable if active, genuinely free, weighted, and not known to be gone."""
        return (
            self.status == ModelStatus.ACTIVE
            and self.free_status in ROUTABLE_FREE_STATUSES
            and self.routing_weight > 0.0
            and self.available is not False
        )

    def supports_capability(self, cap: str) -> bool:
        return cap in self.capabilities

    def supports_all(self, caps: list[str]) -> bool:
        return all(self.supports_capability(c) for c in caps)

    def fits_context(self, needed_tokens: int) -> bool:
        if self.context_window is None:
            return True  # unknown — optimistically allow
        return self.context_window >= needed_tokens


# ─── Registry Singleton ──────────────────────────────────────────────────────

_registry: dict[str, ModelEntry] = {}


def seed_entries() -> list[ModelEntry]:
    """Curated models from registry_data.json. Only used to seed rows missing from the DB."""
    if not os.path.exists(REGISTRY_PATH):
        logger.warning("Registry seed file not found at %s", REGISTRY_PATH)
        return []
    with open(REGISTRY_PATH, "r") as f:
        data = json.load(f)
    return [
        ModelEntry(
            id=m["id"],
            provider=m["provider"],
            model_id=m["model_id"],
            display_name=m["display_name"],
            status=ModelStatus(m.get("status", "pending_verification")),
            free_status=FreeStatus(m.get("free_status", "UNKNOWN")),
            capabilities=m.get("capabilities", []),
            context_window=m.get("context_window"),
            max_output_tokens=m.get("max_output_tokens"),
            modalities=m.get("modalities", ["text"]),
            routing_weight=m.get("routing_weight", 0.0),
            priority=m.get("priority", 99),
            quota_requests_per_day=m.get("quota", {}).get("requests_per_day"),
            quota_note=m.get("quota", {}).get("note"),
            benchmark_scores=m.get("benchmark_scores", {}),
            admin_notes=m.get("admin_notes"),
        )
        for m in data.get("models", [])
    ]


def replace_all(entries: list[ModelEntry]) -> None:
    """Swap the in-memory view in one assignment (readers never see a half-built registry)."""
    global _registry
    _registry = {e.id: e for e in entries}


def load_registry() -> None:
    """Memory-only load from the seed file (used before the DB is reachable, and by tests)."""
    replace_all(seed_entries())
    active = sum(1 for m in _registry.values() if m.is_eligible_for_routing)
    logger.info("Registry loaded from seed: %d models, %d eligible", len(_registry), active)


def get_all_models() -> list[ModelEntry]:
    return list(_registry.values())


def get_eligible_models() -> list[ModelEntry]:
    return [m for m in _registry.values() if m.is_eligible_for_routing]


def get_model(model_id: str) -> Optional[ModelEntry]:
    return _registry.get(model_id)


def apply_discovery(provider: str, found: list, auto_add: bool = True) -> dict:
    """
    Reconcile the registry with a provider's live model list (list[DiscoveredModel]).
    Never relaxes an admin decision: disabled models stay disabled, and only live
    pricing can turn a pending model on or mark a model paid.
    """
    by_id = {d.model_id: d for d in found}
    stats = {"seen": len(found), "available": 0, "missing": 0, "activated": 0, "paid": 0, "added": 0}

    for entry in [m for m in _registry.values() if m.provider == provider]:
        d = by_id.pop(entry.model_id, None)
        if d is None:
            if entry.available is not False:
                logger.warning("Model %s no longer offered by %s", entry.id, provider)
            entry.available = False
            stats["missing"] += 1
            continue
        entry.available = True
        stats["available"] += 1
        entry.context_window = d.context_window or entry.context_window
        entry.max_output_tokens = d.max_output_tokens or entry.max_output_tokens
        entry.capabilities = sorted(set(entry.capabilities) | set(d.capabilities))
        if d.is_free is False and entry.free_status != FreeStatus.PAID_ONLY:
            logger.warning("Model %s is now PAID at %s — removed from routing", entry.id, provider)
            entry.free_status = FreeStatus.PAID_ONLY
            stats["paid"] += 1
        elif d.is_free and entry.status == ModelStatus.PENDING_VERIFICATION:
            entry.status = ModelStatus.ACTIVE
            if entry.free_status in (FreeStatus.UNKNOWN, FreeStatus.PAID_ONLY):
                entry.free_status = AUTO_ADD.get(provider, (FreeStatus.RECURRING_FREE_TIER,))[0]
            stats["activated"] += 1

    if auto_add and provider in AUTO_ADD:
        free_status, weight, priority = AUTO_ADD[provider]
        for d in by_id.values():
            # OpenRouter: only explicit ":free" variants whose live price is zero.
            if d.is_free is not True or (provider == "openrouter" and not d.model_id.endswith(":free")):
                continue
            caps = {"general", *d.capabilities}
            if any(k in d.model_id.lower() for k in ("coder", "code", "devstral")):
                caps.add("coding")  # ponytail: name heuristic; benchmark data should replace it
            entry = ModelEntry(
                id=f"{provider}::{d.model_id}", provider=provider, model_id=d.model_id,
                display_name=d.display_name, status=ModelStatus.ACTIVE, free_status=free_status,
                capabilities=sorted(caps), context_window=d.context_window,
                max_output_tokens=d.max_output_tokens,
                modalities=["text", "image"] if "vision" in caps else ["text"],
                routing_weight=weight, priority=priority, available=True, discovered=True,
            )
            _registry[entry.id] = entry
            stats["added"] += 1

    logger.info("Discovery %s: %s", provider, stats)
    return stats
