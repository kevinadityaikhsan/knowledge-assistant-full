"""The model aliases LiteLLM serves, read once from its config with their model, time and price."""

from pathlib import Path
from typing import NamedTuple

import yaml

from knowledge_assistant.settings import settings


class Price(NamedTuple):
    """USD a token, as the config states it for LiteLLM's own spend."""

    input: float
    cached_input: float
    cache_write: float
    output: float


class Alias(NamedTuple):
    """One alias as LiteLLM serves it."""

    # The provider and model, as `openai/gpt-6-luna`, whose provider names the account billed.
    model: str
    flex: bool
    # The alias LiteLLM runs a refused call on, whose calls count under this alias.
    fallback: str | None
    # The longest a call may take: its own attempt, then its fallback's.
    seconds: float
    prices: dict[str, Price]

    @property
    def account(self) -> str:
        """The provider account the alias calls, whose limits every call to it shares."""
        return self.model.split("/", 1)[0]


def _price(info: dict, tier: str) -> Price:
    """An alias's prices on a tier, `flex` or the standard one."""
    suffix = "_flex" if tier == "flex" else ""
    names = (
        "input_cost_per_token",
        "cache_read_input_token_cost",
        "cache_creation_input_token_cost",
        "output_cost_per_token",
    )
    return Price(*(float(info[name + suffix]) for name in names))


def read(config: dict) -> dict[str, Alias]:
    """Each alias of the config, failing on one whose model, time or price it doesn't state."""
    entries = {entry["model_name"]: entry for entry in config["model_list"]}
    chosen = config["router_settings"]["fallbacks"]
    fallbacks = {alias: names[0] for item in chosen for alias, names in item.items()}
    default = float(config["litellm_settings"]["request_timeout"])

    def seconds(alias: str) -> float:
        return float(entries[alias]["litellm_params"].get("timeout", default))

    found = {}
    for alias, entry in entries.items():
        params, info = entry["litellm_params"], entry["model_info"]
        flex = params.get("service_tier") == "flex"
        tiers = ("default", "flex") if flex else ("default",)
        found[alias] = Alias(
            params["model"],
            flex,
            fallbacks.get(alias),
            seconds(alias) + (seconds(fallbacks[alias]) if alias in fallbacks else 0),
            {tier: _price(info, tier) for tier in tiers},
        )
    return found


ALIASES = read(yaml.safe_load(Path(settings.litellm_config).read_text(encoding="utf-8")))
# The aliases a caller names, as a fallback runs only in another's place.
CALLED = sorted(set(ALIASES) - {found.fallback for found in ALIASES.values()})
