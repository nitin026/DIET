import httpx
import pytest

from backend.services.model_check import (
    ModelCheckError,
    check_models,
    fetch_groq_model_ids,
    load_groq_models,
)
from backend.settings import MODELS_CONFIG_PATH


def client_returning(status: int, body: object) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body)))


def test_repo_model_config_loads():
    assert load_groq_models(MODELS_CONFIG_PATH)


def test_missing_model_is_named_in_error():
    with pytest.raises(ModelCheckError, match="writer: gone-model"):
        check_models({"suggester": "a", "writer": "gone-model"}, {"a"})


def test_all_models_present_passes():
    check_models({"suggester": "a"}, {"a", "b"})


def test_fetch_parses_model_ids():
    client = client_returning(200, {"data": [{"id": "a"}, {"id": "b"}]})
    assert fetch_groq_model_ids("key", client) == {"a", "b"}


def test_http_error_does_not_leak_key():
    with pytest.raises(ModelCheckError, match="HTTP 401") as excinfo:
        fetch_groq_model_ids("secret-value", client_returning(401, {}))
    assert "secret-value" not in str(excinfo.value)


@pytest.mark.parametrize("content", ["", "groq: {}", "groq:\n  writer:\n"])
def test_bad_config_is_rejected(tmp_path, content):
    path = tmp_path / "models.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ModelCheckError):
        load_groq_models(path)
