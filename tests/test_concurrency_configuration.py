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


def test_graphrag_language_uses_deployment_default(deployment_config):
    deployment_config()
    assert knowledge_settings().graph_language == "Chinese"

    deployment_config("[knowledge]\ngraph_language = 'English'\n")
    assert knowledge_settings().graph_language == "English"


@pytest.mark.parametrize("value", ["'Korean'", "'Chinese '", "''", "1", "true"])
def test_graphrag_language_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\ngraph_language = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.graph_language"):
        knowledge_settings()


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


def test_graphrag_extraction_controls_use_deployment_defaults(deployment_config):
    deployment_config("[knowledge]\ngraph_batch_size = 50\ngraph_max_tokens = 16384\n"
                      "graph_reasoning_effort = 'none'\n")
    settings = knowledge_settings()
    assert settings.graph_batch_size == 50
    assert settings.graph_max_tokens == 16384
    assert settings.graph_reasoning_effort == 'none'


@pytest.mark.parametrize("key,value", [
    ("graph_batch_size", "0"),
    ("graph_batch_size", "1001"),
    ("graph_max_tokens", "255"),
    ("graph_max_tokens", "65537"),
])
def test_graphrag_extraction_controls_reject_invalid_values(deployment_config, key, value):
    deployment_config(f"[knowledge]\n{key} = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=rf"\[knowledge\]\.{key}"):
        knowledge_settings()


@pytest.mark.parametrize("value", ["'default'", "'off '", "1", "true"])
def test_graphrag_reasoning_effort_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\ngraph_reasoning_effort = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.graph_reasoning_effort"):
        knowledge_settings()


def test_wiki_deployment_controls_use_defaults(deployment_config):
    deployment_config()
    settings = knowledge_settings()
    assert settings.wiki_max_tokens == 4000
    assert settings.wiki_reasoning_effort == 'auto'
    assert settings.wiki_retry_on_output_exhaustion is True
    assert settings.wiki_retry_reasoning_effort == 'minimal'


def test_wiki_deployment_controls_use_configured_values(deployment_config):
    deployment_config("[knowledge]\nwiki_max_tokens = 8192\nwiki_reasoning_effort = 'low'\n"
                      "wiki_retry_on_output_exhaustion = false\nwiki_retry_reasoning_effort = 'none'\n")
    settings = knowledge_settings()
    assert settings.wiki_max_tokens == 8192
    assert settings.wiki_reasoning_effort == 'low'
    assert settings.wiki_retry_on_output_exhaustion is False
    assert settings.wiki_retry_reasoning_effort == 'none'


@pytest.mark.parametrize("value", ["255", "65537", "true", "\"4000\""])
def test_wiki_max_tokens_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\nwiki_max_tokens = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.wiki_max_tokens"):
        knowledge_settings()


@pytest.mark.parametrize("value", ["'default'", "'off '", "1", "true"])
def test_wiki_reasoning_effort_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\nwiki_reasoning_effort = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.wiki_reasoning_effort"):
        knowledge_settings()


@pytest.mark.parametrize("value", ["1", "'false'", "'true'"])
def test_wiki_retry_switch_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\nwiki_retry_on_output_exhaustion = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.wiki_retry_on_output_exhaustion"):
        knowledge_settings()


@pytest.mark.parametrize("value", ["'off'", "'low'", "1", "true"])
def test_wiki_retry_reasoning_effort_rejects_invalid_values(deployment_config, value):
    deployment_config(f"[knowledge]\nwiki_retry_reasoning_effort = {value}\n")
    with pytest.raises(DatabaseConfigurationError, match=r"\[knowledge\]\.wiki_retry_reasoning_effort"):
        knowledge_settings()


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


def test_graphrag_build_uses_deployment_controls_and_ignores_legacy_kb_values(deployment_config):
    deployment_config("[knowledge]\ngraph_language = 'English'\ngraph_concurrent_requests = 2\ngraph_batch_size = 50\n"
                      "graph_max_tokens = 16384\ngraph_reasoning_effort = 'none'\n")
    settings = {"graph": {"mode": microsoft.MODE, "model_id": str(uuid4()), "language": "Chinese"}}

    parsed = graph_config.parse(settings, require_available=False)
    assert (parsed.language, parsed.concurrent_requests, parsed.batch_size, parsed.max_tokens,
            parsed.reasoning_effort) == ('English', 2, 50, 16384, 'none')

    settings["graph"].update(language="French", concurrent_requests=4, batch_size=10, max_tokens=4096,
                             reasoning_effort='high')
    parsed = graph_config.parse(settings, require_available=False)
    assert (parsed.language, parsed.concurrent_requests, parsed.batch_size, parsed.max_tokens,
            parsed.reasoning_effort) == ('English', 2, 50, 16384, 'none')


def test_graphrag_reasoning_effort_override_only_changes_graph_options():
    from nexus_worker.knowledge_index import _graph_model_options

    base = {'protocol': 'openai_chat_completions', 'reasoning_effort': 'high'}
    assert _graph_model_options(base, 'auto') == base
    assert _graph_model_options(base, 'off') == {'protocol': 'openai_chat_completions'}
    assert _graph_model_options(base, 'none') == {'protocol': 'openai_chat_completions', 'reasoning_effort': 'none'}


def test_graphrag_ignores_invalid_legacy_kb_override(deployment_config):
    deployment_config()
    settings = {"graph": {"mode": microsoft.MODE, "model_id": str(uuid4()), "language": 'French',
                          "concurrent_requests": -1,
                          "batch_size": 0, "max_tokens": 1, "reasoning_effort": 'unsupported'}}
    parsed = graph_config.parse(settings, require_available=False)
    assert (parsed.language, parsed.concurrent_requests) == ('Chinese', 1)
