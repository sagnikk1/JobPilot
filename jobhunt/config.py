"""Configuration validation for JobPilot (config.yaml and companies.yaml)."""
from __future__ import annotations

import re
from typing import Any

VALID_ATS = frozenset({"greenhouse", "lever", "ashby"})


class ConfigError(ValueError):
    """Raised when config.yaml or companies.yaml contains invalid settings."""


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate config.yaml structure and return a normalised copy."""
    if not isinstance(cfg, dict):
        raise ConfigError("config.yaml must be a YAML mapping")

    filters = cfg.get("filters")
    if filters is not None:
        if not isinstance(filters, dict):
            raise ConfigError("filters must be a mapping")
        for key in ("include_titles", "exclude_titles"):
            patterns = filters.get(key) or []
            if not isinstance(patterns, list):
                raise ConfigError(f"filters.{key} must be a list of regex strings")
            for p in patterns:
                try:
                    re.compile(str(p))
                except re.error as e:
                    raise ConfigError(f"invalid regex in filters.{key}: {p!r} ({e})") from e

        max_age = filters.get("max_age_days")
        if max_age is not None and (not isinstance(max_age, (int, float)) or max_age <= 0):
            raise ConfigError("filters.max_age_days must be a positive number or null")

    for int_key, min_val in (
        ("screen_batch_size", 1),
        ("screen_jd_chars", 100),
        ("draft_jd_chars", 200),
        ("max_per_digest", 1),
    ):
        if int_key in cfg and cfg[int_key] is not None:
            val = cfg[int_key]
            if not isinstance(val, int) or isinstance(val, bool) or val < min_val:
                raise ConfigError(f"{int_key} must be an integer >= {min_val}")

    if "score_threshold" in cfg and cfg["score_threshold"] is not None:
        thr = cfg["score_threshold"]
        if not isinstance(thr, (int, float)) or isinstance(thr, bool) or not (0 <= thr <= 10):
            raise ConfigError("score_threshold must be a number between 0 and 10")

    return cfg


def validate_companies(companies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate companies.yaml entries."""
    if not isinstance(companies, list):
        raise ConfigError("companies.yaml 'companies' must be a list")
    for idx, entry in enumerate(companies):
        if not isinstance(entry, dict):
            raise ConfigError(f"companies[{idx}] must be a mapping")
        ats = str(entry.get("ats") or "").strip().lower()
        slug = str(entry.get("slug") or "").strip()
        if ats not in VALID_ATS:
            raise ConfigError(
                f"companies[{idx}] has invalid ats {ats!r}; expected one of {sorted(VALID_ATS)}"
            )
        if not slug:
            raise ConfigError(f"companies[{idx}] is missing a non-empty 'slug'")
    return companies
