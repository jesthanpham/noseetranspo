"""Settings shared by the Lambdas and the daily batch."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Toronto")

# Azure API Management's default header. Confirm on OC Transpo's developer portal once the key exists.
API_KEY_HEADER = "Ocp-Apim-Subscription-Key"

API_KEY_PARAMETER = "/transit/octranspo_api_key"


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str


def load_feeds(env: Mapping[str, str]) -> list[FeedConfig]:
    """Read the FEEDS env var: a JSON object of feed name -> URL."""
    raw = env.get("FEEDS")
    if not raw:
        raise ValueError("FEEDS is not set")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"FEEDS is not valid JSON: {e}") from e
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("FEEDS must be a non-empty JSON object of name -> URL")
    return [FeedConfig(name, url) for name, url in parsed.items()]
