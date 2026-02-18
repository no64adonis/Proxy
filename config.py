"""Configuration module for the OpenAI proxy server."""

import json
import os
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Set


@dataclass(frozen=True)
class Config:
    """Server configuration from environment variables."""

    # Required
    upstream_base: str
    upstream_api_key: str
    proxy_api_key: str

    # Server settings
    host: str
    port: int

    # Model mapping for chat/completions (optional)
    model_map: Dict[str, str]
    default_model: Optional[str]

    # Models endpoint settings
    disable_models_endpoint: bool
    models_cache_seconds: int

    # Features
    drop_unsupported_params: bool

    # CORS
    cors_allow_origins: List[str]

    # Timeouts (in seconds)
    timeout_connect: float
    timeout_write: float
    timeout_read: Optional[float]

    # Logging
    log_level: str
    log_body: bool

    # Known unsupported parameters to drop
    unsupported_params: Set[str]


def load_config() -> Config:
    """Load and validate configuration from environment variables."""

    # Required variables
    upstream_base = _get_required("UPSTREAM_BASE")
    upstream_api_key = _get_required("UPSTREAM_API_KEY")
    proxy_api_key = _get_required("PROXY_API_KEY")

    # Ensure upstream_base doesn't end with /chat/completions
    upstream_base = upstream_base.rstrip("/")

    # Server settings
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "4000"))

    # Model mapping (JSON dict) - only for chat/completions, NOT for /v1/models
    model_map_str = os.getenv("MODEL_MAP", "{}")
    try:
        model_map = json.loads(model_map_str)
        if not isinstance(model_map, dict):
            raise ValueError("MODEL_MAP must be a JSON object")
    except json.JSONDecodeError as e:
        print(f"Error: MODEL_MAP is not valid JSON: {e}", file=sys.stderr)
        sys.exit(1)

    # Default model for chat/completions when model is missing
    default_model = os.getenv("DEFAULT_MODEL") or None

    # Models endpoint settings
    disable_models_endpoint = os.getenv("DISABLE_MODELS_ENDPOINT", "0").lower() in (
        "1",
        "true",
        "yes",
    )

    models_cache_seconds = int(os.getenv("MODELS_CACHE_SECONDS", "0"))

    # Features
    drop_unsupported_params = os.getenv("DROP_UNSUPPORTED_PARAMS", "1").lower() in (
        "1",
        "true",
        "yes",
    )

    # CORS
    cors_origins_str = os.getenv("CORS_ALLOW_ORIGINS", "*")
    cors_allow_origins = [o.strip() for o in cors_origins_str.split(",") if o.strip()]

    # Timeouts
    timeout_connect = float(os.getenv("REQUEST_TIMEOUT_CONNECT", "10"))
    timeout_write = float(os.getenv("REQUEST_TIMEOUT_WRITE", "30"))
    timeout_read_str = os.getenv("REQUEST_TIMEOUT_READ", "")
    timeout_read = float(timeout_read_str) if timeout_read_str else None

    # Logging
    log_level = os.getenv("LOG_LEVEL", "info").lower()
    log_body = os.getenv("LOG_BODY", "0").lower() in ("1", "true", "yes")

    # Known problematic parameters that some providers don't support
    unsupported_params_str = os.getenv(
        "UNSUPPORTED_PARAMS",
        "user,seed,response_format,service_tier,tool_choice",
    )
    unsupported_params = set(
        p.strip() for p in unsupported_params_str.split(",") if p.strip()
    )

    return Config(
        upstream_base=upstream_base,
        upstream_api_key=upstream_api_key,
        proxy_api_key=proxy_api_key,
        host=host,
        port=port,
        model_map=model_map,
        default_model=default_model,
        disable_models_endpoint=disable_models_endpoint,
        models_cache_seconds=models_cache_seconds,
        drop_unsupported_params=drop_unsupported_params,
        cors_allow_origins=cors_allow_origins,
        timeout_connect=timeout_connect,
        timeout_write=timeout_write,
        timeout_read=timeout_read,
        log_level=log_level,
        log_body=log_body,
        unsupported_params=unsupported_params,
    )


def _get_required(name: str) -> str:
    """Get a required environment variable or exit."""
    value = os.getenv(name)
    if not value:
        print(
            f"Error: Required environment variable {name} is not set", file=sys.stderr
        )
        sys.exit(1)
    return value
