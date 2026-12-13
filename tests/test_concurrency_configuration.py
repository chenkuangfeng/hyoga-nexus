"""Deployment defaults for model and GraphRAG concurrency controls."""
from uuid import uuid4

import pytest

from nexus_platform.configuration import (
    DatabaseConfigurationError,
    knowledge_settings,
    model_concurrency_settings,
)
from nexus_platform.knowledge.graph import config as graph_config
from nexus_platform.knowledge.graph import microsoft


def test_model_concurrency_uses_deployment_default(deployment_config):
    deployment_config("[model]\nmax_concurrency = 4\n")
    assert model_concurrency_settings().max_concurrency == 4


@pytest.mark.parametrize("value", ["-1", "1025", "true", '"4"'])
def test_model_concurrency_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[model]\nmax_concurrency = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[model\]\.max_concurrency"):
        model_concurrency_settings()


def test_graphrag_concurrency_uses_deployment_default(deployment_config):
    deployment_config("[knowledge]\ngraph_concurrent_requests = 2\n")
    assert knowledge_settings().graph_concurrent_requests == 2


@pytest.mark.parametrize("value", ["0", "33", "true", '"2"'])
def test_graphrag_concurrency_rejects_invalid_defaults(deployment_config, value):
    deployment_config(f"[knowledge]\ngraph_concurrent_requests = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.graph_concurrent_requests"):
        knowledge_settings()


def test_graphrag_build_uses_kb_override_or_deployment_default(deployment_config):
    deployment_config("[knowledge]\ngraph_concurrent_requests = 2\n")
    settings = {"graph": {"mode": microsoft.MODE, "model_id": str(uuid4())}}

    assert graph_config.parse(settings, require_available=False).concurrent_requests == 2

    settings["graph"]["concurrent_requests"] = 4
    assert graph_config.parse(settings, require_available=False).concurrent_requests == 4

    settings["graph"]["concurrent_requests"] = 0
    assert graph_config.parse(settings, require_available=False).concurrent_requests == 2


@pytest.mark.parametrize("value", [-1, 33, True, "4"])
def test_graphrag_build_rejects_invalid_kb_override(deployment_config, value):
    deployment_config()
    settings = {"graph": {"mode": microsoft.MODE, "model_id": str(uuid4()), "concurrent_requests": value}}
    with pytest.raises(ValueError, match="concurrent_requests"):
        graph_config.parse(settings, require_available=False)
