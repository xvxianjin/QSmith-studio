from unittest.mock import MagicMock, patch

import pytest
import requests

from qsmith.ai.ai_http import (
    AIProviderHTTPError,
    post_chat_completion,
    robust_request_get,
    robust_request_post,
)
from qsmith.ai.request_records import AIRequestLedger
from qsmith.ai.ai_providers import resolve_text_provider


def test_post_chat_completion_builds_common_request():
    provider = resolve_text_provider(
        "ZHONGZHAN_GPT/gpt-5.6-sol",
        {
            "ZHONGZHAN_GPT_API_KEY": "secret-key",
            "ZHONGZHAN_GPT_BASE_URL": "https://transit.example/v1/",
        },
    )
    response = MagicMock(status_code=200)

    with patch(
        "qsmith.ai.ai_http.robust_request_post", return_value=response
    ) as mock_post:
        result = post_chat_completion(
            provider,
            {"model": "gpt-5.6-sol", "messages": []},
            timeout=45,
        )

    assert result is response
    mock_post.assert_called_once_with(
        "https://transit.example/v1/chat/completions",
        headers={
            "Authorization": "Bearer secret-key",
            "Content-Type": "application/json",
        },
        json={"model": "gpt-5.6-sol", "messages": []},
        timeout=45,
    )


def test_post_chat_completion_records_safe_request_lifecycle():
    provider = resolve_text_provider(
        "ZHONGZHAN_GPT/gpt-5.6-sol",
        {"ZHONGZHAN_GPT_API_KEY": "secret-key"},
    )
    response = MagicMock(status_code=200)
    response.json.return_value = {
        "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5},
    }
    ledger = AIRequestLedger()
    with patch("qsmith.ai.ai_http.robust_request_post", return_value=response):
        post_chat_completion(
            provider,
            {"model": "gpt-5.6-sol", "messages": [{"content": "private"}]},
            timeout=45,
            request_ledger=ledger,
        )
    record = ledger.snapshot()[0]
    assert record["status"] == "completed"
    assert record["provider"] == provider.provider_label
    assert record["usage"]["total_tokens"] == 5
    assert "private" not in str(record)
    assert "secret-key" not in str(record)


def test_keyless_magpie_omits_authorization_header():
    provider = resolve_text_provider(
        "MAGPIE/auto/deepseek-v4-pro",
        {"MAGPIE_BASE_URL": "http://127.0.0.1:3425/v1"},
    )
    response = MagicMock(status_code=200)

    with patch(
        "qsmith.ai.ai_http.robust_request_post", return_value=response
    ) as mock_post:
        post_chat_completion(
            provider,
            {"model": "auto/deepseek-v4-pro", "messages": []},
            timeout=45,
        )

    assert provider.requires_api_key is False
    assert mock_post.call_args.kwargs["headers"] == {}


def test_post_chat_completion_raises_consistent_http_error():
    provider = resolve_text_provider(
        "DEEPSEEK/deepseek-chat",
        {"DEEPSEEK_API_KEY": "secret-key"},
    )
    response = MagicMock(
        status_code=429,
        text="sensitive prompt fragment",
        headers={"x-request-id": "req-safe-123"},
    )

    with patch("qsmith.ai.ai_http.robust_request_post", return_value=response):
        with pytest.raises(AIProviderHTTPError) as exc_info:
            post_chat_completion(
                provider,
                {"model": "deepseek-chat"},
                timeout=30,
                provider_name="DeepSeek (DEEPSEEK_API_KEY)",
            )

    assert str(exc_info.value) == (
        "DeepSeek (DEEPSEEK_API_KEY) 接口错误: "
        "HTTP 429 (request_id=req-safe-123)"
    )
    assert "sensitive prompt fragment" not in str(exc_info.value)


@pytest.mark.parametrize(
    ("request_helper", "request_target"),
    [
        (robust_request_post, "qsmith.ai.ai_http.requests.post"),
        (robust_request_get, "qsmith.ai.ai_http.requests.get"),
    ],
)
def test_domestic_provider_requests_bypass_proxies_immediately(
    request_helper, request_target
):
    response = MagicMock(status_code=200)

    with patch(request_target, return_value=response) as request_mock:
        result = request_helper("https://dashscope.aliyuncs.com/api", timeout=10)

    assert result is response
    request_mock.assert_called_once_with(
        "https://dashscope.aliyuncs.com/api",
        timeout=10,
        proxies={"http": None, "https": None},
    )


def test_external_request_retries_once_without_proxies_on_proxy_error():
    response = MagicMock(status_code=200)

    with patch(
        "qsmith.ai.ai_http.requests.post",
        side_effect=[requests.exceptions.ProxyError("proxy failed"), response],
    ) as request_mock:
        result = robust_request_post("https://transit.example/v1", timeout=10)

    assert result is response
    assert request_mock.call_count == 2
    retry_kwargs = request_mock.call_args_list[1].kwargs
    assert retry_kwargs["proxies"] == {"http": None, "https": None}


def test_post_read_timeout_is_not_retried_to_avoid_duplicate_billing():
    with patch(
        "qsmith.ai.ai_http.requests.post",
        side_effect=requests.exceptions.ReadTimeout("provider timed out"),
    ) as request_mock:
        with pytest.raises(requests.exceptions.ReadTimeout):
            robust_request_post("https://transit.example/v1", timeout=10)

    request_mock.assert_called_once()


@pytest.mark.parametrize("error", [requests.exceptions.ProxyError, requests.exceptions.ConnectTimeout])
def test_explicit_single_attempt_skips_even_connection_retry(error):
    provider = resolve_text_provider("ZHONGZHAN_GPT/gpt-5.6-sol", {
        "ZHONGZHAN_GPT_API_KEY": "unused-test-key",
        "ZHONGZHAN_GPT_BASE_URL": "https://transit.example/v1/",
    })
    with patch("qsmith.ai.ai_http.requests.post", side_effect=error("connect failure")) as post:
        with pytest.raises(error):
            post_chat_completion(provider, {"model": "test", "messages": []}, timeout=10,
                                 retry_connection=False)
    post.assert_called_once()
    assert "retry_connection" not in post.call_args.kwargs
