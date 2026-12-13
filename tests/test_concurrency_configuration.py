"""Deployment defaults for model and GraphRAG concurrency and timeout controls."""
import asyncio
from uuid import uuid4

import pytest

from nexus_platform.configuration import (
    DatabaseConfigurationError,
    knowledge_settings,
    model_concurrency_settings,
)
from nexus_platform.knowledge.graph import config as graph_config
from nexus_platform.knowledge.graph import build as graph_build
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


def test_graphrag_timeouts_use_deployment_defaults(deployment_config):
    deployment_config("[knowledge]\ngraph_build_timeout_seconds = 3600\ngraph_model_timeout_seconds = 120\n")
    settings = knowledge_settings()
    assert settings.graph_build_timeout_seconds == 3600
    assert settings.graph_model_timeout_seconds == 120


@pytest.mark.parametrize("value", ["-1", "86401", "true", '"1"'])
def test_graphrag_build_timeout_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\ngraph_build_timeout_seconds = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.graph_build_timeout_seconds"):
        knowledge_settings()


@pytest.mark.parametrize("value", ["0", "3601", "true", '"1"'])
def test_graphrag_model_timeout_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\ngraph_model_timeout_seconds = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.graph_model_timeout_seconds"):
        knowledge_settings()


def test_graph_build_timeout_reports_the_configured_limit():
    async def slow():
        await asyncio.sleep(1)

    with pytest.raises(graph_build.GraphBuildTimeout, match="graph_build_timeout_seconds"):
        asyncio.run(graph_build._run_with_build_timeout(0.01, slow()))


def test_graph_build_timeout_zero_leaves_the_build_unbounded():
    async def result():
        return "ready"

    assert asyncio.run(graph_build._run_with_build_timeout(0, result())) == "ready"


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
