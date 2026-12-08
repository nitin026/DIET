"""Startup check that every configured Groq model ID is available."""

from pathlib import Path

import httpx
import yaml

GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"


class ModelCheckError(RuntimeError):
    """Raised when the configured models cannot be verified."""


def load_groq_models(path: Path) -> dict[str, str]:
    """Return the role -> model ID mapping from the `groq` section of the config."""
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ModelCheckError(f"Cannot read model config {path}: {exc}") from exc

    models = config.get("groq") if isinstance(config, dict) else None
    if not isinstance(models, dict) or not models:
        raise ModelCheckError(f"{path} needs a non-empty `groq` mapping of role to model ID.")
    for role, model_id in models.items():
        if not isinstance(model_id, str) or not model_id.strip():
            raise ModelCheckError(f"{path}: role `{role}` has no model ID.")
    return {str(role): str(model_id) for role, model_id in models.items()}


def fetch_groq_model_ids(api_key: str, client: httpx.Client | None = None) -> set[str]:
    """Return the model IDs Groq's list-models endpoint reports for this key."""
    if not api_key:
        raise ModelCheckError("GROQ_API_KEY is not set, so model IDs cannot be verified.")

    http = client or httpx.Client(timeout=10.0)
    try:
        response = http.get(GROQ_MODELS_URL, headers={"Authorization": f"Bearer {api_key}"})
        response.raise_for_status()
        return {str(item["id"]) for item in response.json()["data"]}
    except httpx.HTTPStatusError as exc:
        raise ModelCheckError(
            f"Groq list-models returned HTTP {exc.response.status_code}."
        ) from exc
    except httpx.HTTPError as exc:
        raise ModelCheckError(f"Cannot reach Groq list-models: {type(exc).__name__}.") from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelCheckError("Groq list-models returned an unexpected response.") from exc
    finally:
        if client is None:
            http.close()


def check_models(configured: dict[str, str], available: set[str]) -> None:
    """Raise if any configured model ID is not in the available set."""
    missing = [f"{role}: {mid}" for role, mid in configured.items() if mid not in available]
    if missing:
        raise ModelCheckError(
            "Model IDs in config/models.yaml are not available on Groq: "
            + ", ".join(missing)
            + ". Update config/models.yaml."
        )


def verify_models(api_key: str, config_path: Path) -> None:
    configured = load_groq_models(config_path)
    check_models(configured, fetch_groq_model_ids(api_key))
