"""Tests for the OasisIntWrite image-edit tool."""

from __future__ import annotations

import base64
import importlib
import io
import socket
import time
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from tools import oasisintwrite_edit_image as editor


ENV_KEYS = (
    "OASISINTWRITE_IMAGE_EDITOR_CONNECT_TIMEOUT_SECONDS",
    "OASISINTWRITE_IMAGE_EDITOR_READ_TIMEOUT_SECONDS",
    "OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_BYTES",
    "OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_PIXELS",
    "OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_REFERENCE_URL",
    "OASISINTWRITE_IMAGE_EDITOR_ALLOW_HTTP_DIFY_FILE_REFERENCE_URL",
    "OASISINTWRITE_IMAGE_EDITOR_DIFY_INTERNAL_FILES_URL",
    "OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_OUTPUT_URL",
    "OASISINTWRITE_IMAGE_EDITOR_PAYLOAD_STYLE",
    "OASISINTWRITE_IMAGE_EDITOR_QUALITY_STYLE_MODEL_ID",
    "OASISINTWRITE_IMAGE_EDITOR_MAX_DOWNLOAD_WALL_SECONDS",
)


def reload_editor_with_env(monkeypatch, **values):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return importlib.reload(editor)


def restore_editor_default_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    return importlib.reload(editor)


def png_bytes(color: tuple[int, int, int] = (255, 0, 0), size: tuple[int, int] = (2, 2)) -> bytes:
    image = Image.new("RGB", size, color=color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def data_url(image_bytes: bytes, mime_type: str = "image/png") -> str:
    return f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"


def b64_json(image_bytes: bytes) -> str:
    return base64.b64encode(image_bytes).decode("ascii")


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise editor.httpx.HTTPStatusError(
                "HTTP error",
                request=editor.httpx.Request("POST", editor.CHAT_COMPLETIONS_URL),
                response=self,
            )


class FakeStreamResponse:
    def __init__(
        self,
        status_code: int = 200,
        chunks: list[bytes] | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.status_code = status_code
        self._chunks = chunks if chunks is not None else []
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise editor.httpx.HTTPStatusError(
                "HTTP error",
                request=editor.httpx.Request("GET", "https://example.com/reference.png"),
                response=self,
            )

    def iter_bytes(self):
        yield from self._chunks


def make_tool(credentials: dict[str, str] | None = None) -> editor.OasisIntWriteImageEditor:
    tool = editor.OasisIntWriteImageEditor()
    tool.runtime = SimpleNamespace(
        credentials=credentials if credentials is not None else {"openrouter_api_key": "sk-test"}
    )
    return tool


def test_default_request_timeout_allows_long_image_edit_window(monkeypatch):
    fresh_editor = restore_editor_default_env(monkeypatch)

    timeout = fresh_editor.build_request_timeout()

    assert fresh_editor.CONNECT_TIMEOUT_SECONDS == 30.0
    assert fresh_editor.READ_TIMEOUT_SECONDS == 900.0
    assert timeout.connect == 30.0
    assert timeout.pool == 30.0
    assert timeout.read == 900.0
    assert timeout.write == 900.0


def response_with_data_url(image_bytes: bytes) -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "images": [
                        {"type": "image_url", "image_url": {"url": data_url(image_bytes)}}
                    ]
                }
            }
        ]
    }


def mock_dns_to_public_ip(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def mock_dns_to_private_ip(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def test_parse_prompt_directives_support_size_and_aspect_ratio():
    prompt, image_size, aspect_ratio = editor.parse_prompt_directives(
        "保持构图换白底\nsize: 4K\n比例: 16:9"
    )

    assert prompt == "保持构图换白底"
    assert image_size == "4K"
    assert aspect_ratio == "16:9"


def test_parse_prompt_rejects_empty_instruction_after_directives():
    with pytest.raises(ValueError, match="Prompt must still include an edit instruction"):
        editor.parse_prompt_directives("尺寸: 4K\naspect_ratio: 1:1")


def test_build_payload_uses_tuzi_gpt_image_vip_and_reference_data_url():
    ref_url = data_url(png_bytes())
    payload = editor.build_image_edit_payload("改成蓝色背景", ref_url, "2K", "16:9")

    assert payload["model"] == "gpt-image-2-vip"
    assert payload["modalities"] == ["image", "text"]
    assert payload["messages"][0]["content"][0] == {"type": "text", "text": "改成蓝色背景"}
    assert payload["messages"][0]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": ref_url},
    }
    assert payload["image_config"] == {"aspect_ratio": "16:9", "image_size": "2K"}


def test_build_payload_can_switch_to_tuzi_quality_style(monkeypatch):
    monkeypatch.setattr(editor, "PAYLOAD_STYLE", "quality", raising=False)
    monkeypatch.setattr(editor, "QUALITY_STYLE_MODEL_ID", "gpt-image-2", raising=False)
    ref_url = data_url(png_bytes())

    payload = editor.build_image_edit_payload("改成蓝色背景", ref_url, "4K", "16:9")

    assert payload["model"] == "gpt-image-2"
    assert payload["quality"] == "4k"
    assert "image_config" not in payload
    assert payload["messages"][0]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": ref_url},
    }


def test_infer_supported_aspect_ratio_matches_reference_shape():
    assert editor.infer_supported_aspect_ratio(1920, 1080) == "16:9"
    assert editor.infer_supported_aspect_ratio(1080, 1920) == "9:16"


def test_data_url_reference_success_outputs_file_first_and_compact_json(monkeypatch):
    output_bytes = png_bytes((0, 0, 255))
    captured_payloads: list[dict[str, Any]] = []

    def fake_post(url, timeout=None, **kwargs):
        assert url == editor.CHAT_COMPLETIONS_URL
        captured_payloads.append(kwargs["json"])
        return FakeResponse(payload=response_with_data_url(output_bytes))

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(
        make_tool()._invoke(
            {"reference_image": data_url(png_bytes()), "prompt": "把主体颜色改成蓝色"}
        )
    )

    assert messages[0]["message_type"] == "blob"
    assert messages[0]["blob"] == output_bytes
    assert messages[1]["message_type"] == "json"
    payload = messages[1]["payload"]
    assert payload["success"] is True
    assert payload["meta"]["provider"] == "tu-zi"
    assert payload["meta"]["mode"] == "image_edit"
    assert payload["meta"]["model"] == "gpt-image-2-vip"
    assert payload["meta"]["aspect_ratio_source"] == "reference_image"
    assert "base64," not in str(payload)
    assert captured_payloads[0]["messages"][0]["content"][1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )


def test_prompt_aspect_ratio_overrides_reference_shape(monkeypatch):
    captured_payloads: list[dict[str, Any]] = []

    def fake_post(url, timeout=None, **kwargs):
        captured_payloads.append(kwargs["json"])
        return FakeResponse(payload=response_with_data_url(png_bytes((0, 0, 255))))

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(
        make_tool()._invoke(
            {
                "reference_image": data_url(png_bytes(size=(100, 100))),
                "prompt": "改成横版封面\naspect_ratio: 16:9",
            }
        )
    )

    assert captured_payloads[0]["image_config"]["aspect_ratio"] == "16:9"
    assert messages[1]["payload"]["meta"]["aspect_ratio_source"] == "prompt"


def test_b64_json_response_success_outputs_file(monkeypatch):
    output_bytes = png_bytes((0, 255, 0))

    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(
            payload={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {
                                    "type": "output_image",
                                    "b64_json": b64_json(output_bytes),
                                    "mime_type": "image/png",
                                }
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(
        make_tool()._invoke(
            {"reference_image": data_url(png_bytes()), "prompt": "换成绿色背景"}
        )
    )

    assert messages[0]["message_type"] == "blob"
    assert messages[1]["payload"]["meta"]["source_format"] == "b64_json"


def test_markdown_data_url_response_success_outputs_file(monkeypatch):
    output_bytes = png_bytes((0, 0, 200))

    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(
            payload={"choices": [{"message": {"content": f"![result]({data_url(output_bytes)})"}}]}
        )

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(
        make_tool()._invoke(
            {"reference_image": data_url(png_bytes()), "prompt": "改成蓝色背景"}
        )
    )

    assert messages[0]["message_type"] == "blob"
    assert messages[0]["blob"] == output_bytes


def test_corrupted_reference_image_fails_before_post(monkeypatch):
    def fake_post(url, timeout=None, **kwargs):
        raise AssertionError("POST should not be called for corrupted source image")

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    with pytest.raises(Exception, match=r"\[source_image_corrupted\]"):
        list(
            make_tool()._invoke(
                {"reference_image": data_url(b"not an image"), "prompt": "改成白底"}
            )
        )


def test_image_pixel_limit_blocks_decompression_bomb(monkeypatch):
    monkeypatch.setattr(editor, "MAX_IMAGE_PIXELS", 10, raising=False)

    with pytest.raises(editor.ImageProcessingError) as exc_info:
        editor._validate_image_bytes(png_bytes(size=(11, 1)), "image/png")

    assert exc_info.value.category == "image_pixel_limit"


def test_png_with_trailing_polyglot_payload_is_rejected():
    polyglot = png_bytes() + b"<script>alert(1)</script>JUNK" + editor.PNG_IEND_CHUNK

    with pytest.raises(editor.ImageProcessingError) as exc_info:
        editor._validate_image_bytes(polyglot, "image/png")

    assert exc_info.value.category == "corrupted_image"


def test_upstream_no_image_fails_without_success(monkeypatch):
    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(payload={"choices": [{"message": {"content": "no image"}}]})

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    with pytest.raises(editor.ToolError) as exc_info:
        list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))
    assert exc_info.value.category == "upstream_no_image"


def test_partial_candidate_failures_are_reported_in_metadata(monkeypatch):
    output_bytes = png_bytes((0, 255, 0))

    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(
            payload={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {
                                    "type": "output_image",
                                    "b64_json": b64_json(output_bytes),
                                    "mime_type": "image/png",
                                },
                                {
                                    "type": "output_image",
                                    "b64_json": "%%%not-base64%%%",
                                    "mime_type": "image/png",
                                },
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "换背景"}))

    json_payload = messages[-1]["payload"]
    assert json_payload["success"] is True
    assert json_payload["meta"]["partial_failures"][0]["index"] == 2
    assert json_payload["meta"]["partial_failures"][0]["category"] == "decode_failed"


@pytest.mark.parametrize(
    ("status", "category"),
    [(401, "authorization_error"), (403, "authorization_error"), (429, "rate_limit"), (503, "server_unavailable")],
)
def test_runtime_http_errors_are_categorized(monkeypatch, status: int, category: str):
    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(status_code=status, payload={"error": {"message": "upstream says no"}})

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    with pytest.raises(editor.ToolError) as exc_info:
        list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))
    assert exc_info.value.category == category
    if category == "authorization_error":
        assert "upstream says no" not in str(exc_info.value)
    else:
        assert "upstream says no" in str(exc_info.value)


def test_upstream_error_messages_are_redacted(monkeypatch):
    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(
            status_code=429,
            payload={"error": {"message": "bad key sk-secretSECRET123 Bearer abc.def.ghi"}},
        )

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    with pytest.raises(editor.ToolError) as exc_info:
        list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))

    message = str(exc_info.value)
    assert "sk-secretSECRET123" not in message
    assert "Bearer abc.def.ghi" not in message
    assert "[REDACTED]" in message


def test_non_json_success_response_is_structured_error(monkeypatch):
    class NonJsonResponse:
        def raise_for_status(self):
            return None

        def json(self):
            raise ValueError("invalid json")

    monkeypatch.setattr(editor.httpx, "post", lambda *args, **kwargs: NonJsonResponse())

    with pytest.raises(Exception, match=r"\[upstream_invalid_response\]"):
        list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))


def test_post_timeout_is_not_retried(monkeypatch):
    calls = {"post": 0}

    def fake_post(url, timeout=None, **kwargs):
        calls["post"] += 1
        raise editor.httpx.TimeoutException("timeout")

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    with pytest.raises(
        Exception,
        match=r"\[timeout\].*OASISINTWRITE_IMAGE_EDITOR_READ_TIMEOUT_SECONDS",
    ):
        list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))
    assert calls["post"] == 1


def test_https_reference_downloads_and_validates_before_post(monkeypatch):
    monkeypatch.setattr(editor, "ALLOW_REMOTE_REFERENCE_URL", True, raising=False)
    mock_dns_to_public_ip(monkeypatch)
    reference_bytes = png_bytes()
    output_bytes = png_bytes((10, 10, 10))
    calls = {"stream": 0, "post": 0}

    def fake_stream(method, url, timeout=None, **kwargs):
        calls["stream"] += 1
        return FakeStreamResponse(chunks=[reference_bytes], headers={"Content-Type": "image/png"})

    def fake_post(url, timeout=None, **kwargs):
        calls["post"] += 1
        assert kwargs["json"]["messages"][0]["content"][1]["image_url"]["url"].startswith(
            "data:image/png;base64,"
        )
        return FakeResponse(payload=response_with_data_url(output_bytes))

    monkeypatch.setattr(editor.httpx, "stream", fake_stream, raising=False)
    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(
        make_tool()._invoke(
            {
                "reference_image": "https://example.com/reference.png",
                "prompt": "保持构图，改成暖色光",
            }
        )
    )

    assert calls == {"stream": 1, "post": 1}
    assert messages[1]["payload"]["meta"]["reference_image"]["source_format"] == "url"


def test_plain_http_and_private_reference_urls_are_rejected(monkeypatch):
    monkeypatch.setattr(editor, "ALLOW_REMOTE_REFERENCE_URL", True, raising=False)
    with pytest.raises(Exception, match=r"\[unsafe_remote_image_url\]"):
        list(
            make_tool()._invoke(
                {"reference_image": "http://example.com/reference.png", "prompt": "改成白底"}
            )
        )

    mock_dns_to_private_ip(monkeypatch)
    with pytest.raises(Exception, match=r"\[unsafe_remote_image_url\]"):
        list(
            make_tool()._invoke(
                {"reference_image": "https://public.example/reference.png", "prompt": "改成白底"}
            )
        )


def test_cgnat_ip_range_is_rejected_as_unsafe():
    assert editor._is_unsafe_ip_address(editor.ipaddress.ip_address("100.64.0.1"))
    assert editor._is_unsafe_ip_address(editor.ipaddress.ip_address("100.100.100.100"))
    assert editor._is_unsafe_ip_address(editor.ipaddress.ip_address("100.127.255.254"))


def test_remote_reference_url_is_disabled_by_default(monkeypatch):
    mock_dns_to_public_ip(monkeypatch)

    def fake_stream(method, url, timeout=None, **kwargs):
        raise AssertionError("remote reference URL should be disabled by default")

    monkeypatch.setattr(editor.httpx, "stream", fake_stream, raising=False)

    with pytest.raises(editor.ToolError) as exc_info:
        list(
            make_tool()._invoke(
                {"reference_image": "https://example.com/reference.png", "prompt": "改成白底"}
            )
        )
    assert exc_info.value.category == "remote_reference_url_disabled"


def test_remote_reference_url_can_be_enabled_with_environment(monkeypatch):
    try:
        patched = reload_editor_with_env(
            monkeypatch,
            OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_REFERENCE_URL="true",
        )
        mock_dns_to_public_ip(monkeypatch)

        def fake_stream(method, url, timeout=None, **kwargs):
            return FakeStreamResponse(chunks=[png_bytes()], headers={"Content-Type": "image/png"})

        def fake_post(url, timeout=None, **kwargs):
            return FakeResponse(payload=response_with_data_url(png_bytes((10, 10, 10))))

        monkeypatch.setattr(patched.httpx, "stream", fake_stream, raising=False)
        monkeypatch.setattr(patched.httpx, "post", fake_post)

        messages = list(
            make_tool()._invoke(
                {"reference_image": "https://example.com/reference.png", "prompt": "改成白底"}
            )
        )
        assert messages[0]["message_type"] == "blob"
    finally:
        restore_editor_default_env(monkeypatch)


def test_http_dify_signed_file_reference_url_is_allowed_by_default(monkeypatch):
    mock_dns_to_public_ip(monkeypatch)
    reference_url = (
        "http://8.216.36.193/files/8003b099-2114-4e1a-aff0-7428380f5c5a/"
        "file-preview?timestamp=1781304395&nonce=abc&sign=def"
    )

    def fake_stream(method, url, timeout=None, **kwargs):
        assert url == reference_url
        return FakeStreamResponse(chunks=[png_bytes()], headers={"Content-Type": "image/png"})

    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(payload=response_with_data_url(png_bytes((10, 10, 10))))

    monkeypatch.setattr(editor.httpx, "stream", fake_stream, raising=False)
    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(
        make_tool()._invoke(
            {"reference_image": reference_url, "prompt": "改成蓝色科技海报\naspect_ratio: 16:9"}
        )
    )

    assert messages[0]["message_type"] == "blob"


def test_unsafe_internal_dify_files_url_is_rejected_before_fetch(monkeypatch):
    try:
        patched = reload_editor_with_env(
            monkeypatch,
            OASISINTWRITE_IMAGE_EDITOR_DIFY_INTERNAL_FILES_URL="http://169.254.169.254",
        )
        mock_dns_to_public_ip(monkeypatch)
        reference_url = (
            "http://8.216.36.193/files/8003b099-2114-4e1a-aff0-7428380f5c5a/"
            "file-preview?timestamp=1781304395&nonce=abc&sign=def"
        )

        def fake_stream(method, url, timeout=None, **kwargs):
            raise AssertionError("unsafe internal files URL should not be fetched")

        monkeypatch.setattr(patched.httpx, "stream", fake_stream, raising=False)

        with pytest.raises(patched.ToolError) as exc_info:
            list(
                make_tool()._invoke(
                    {"reference_image": reference_url, "prompt": "改成蓝色科技海报"}
                )
            )
        assert exc_info.value.category == "unsafe_internal_files_url"
    finally:
        restore_editor_default_env(monkeypatch)


def test_internal_dify_files_url_allows_single_label_docker_host(monkeypatch):
    try:
        patched = reload_editor_with_env(
            monkeypatch,
            OASISINTWRITE_IMAGE_EDITOR_DIFY_INTERNAL_FILES_URL="http://api:5001",
        )
        mock_dns_to_public_ip(monkeypatch)
        reference_url = (
            "http://8.216.36.193/files/8003b099-2114-4e1a-aff0-7428380f5c5a/"
            "file-preview?timestamp=1781304395&nonce=abc&sign=def"
        )
        expected_fetch_url = (
            "http://api:5001/files/8003b099-2114-4e1a-aff0-7428380f5c5a/"
            "file-preview?timestamp=1781304395&nonce=abc&sign=def"
        )

        def fake_stream(method, url, timeout=None, **kwargs):
            assert url == expected_fetch_url
            return FakeStreamResponse(chunks=[png_bytes()], headers={"Content-Type": "image/png"})

        def fake_post(url, timeout=None, **kwargs):
            return FakeResponse(payload=response_with_data_url(png_bytes((10, 10, 10))))

        monkeypatch.setattr(patched.httpx, "stream", fake_stream, raising=False)
        monkeypatch.setattr(patched.httpx, "post", fake_post)

        messages = list(
            make_tool()._invoke({"reference_image": reference_url, "prompt": "改成蓝色科技海报"})
        )
        assert messages[0]["message_type"] == "blob"
    finally:
        restore_editor_default_env(monkeypatch)


def test_missing_api_key_raises_structured_tool_error():
    with pytest.raises(editor.ToolError) as exc_info:
        list(make_tool({})._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))

    assert exc_info.value.category == "authorization_error"


def test_main_image_request_retries_once_on_transient_503(monkeypatch):
    output_bytes = png_bytes((10, 20, 30))
    calls = []
    sleeps = []

    def fake_post(url, timeout=None, **kwargs):
        calls.append({"url": url, "timeout": timeout, "kwargs": kwargs})
        if len(calls) == 1:
            return FakeResponse(status_code=503, payload={"error": {"message": "temporary overload"}})
        return FakeResponse(
            payload={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {
                                    "type": "output_image",
                                    "b64_json": b64_json(output_bytes),
                                    "mime_type": "image/png",
                                }
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(editor.httpx, "post", fake_post)
    monkeypatch.setattr(editor.time, "sleep", lambda seconds: sleeps.append(seconds))

    messages = list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "换成海报风"}))

    assert len(calls) == 2
    assert sleeps and sleeps[0] > 0
    assert messages[0]["message_type"] == "blob"
    assert messages[0]["blob"] == output_bytes


def test_request_retry_fallthrough_raises_structured_internal_error():
    with pytest.raises(editor.ImageProcessingError) as exc_info:
        editor._request_with_retry("POST", "https://api.tu-zi.com/v1/chat/completions", retry_count=-1)

    assert exc_info.value.category == "internal_error"


def test_remote_download_fallthrough_raises_structured_internal_error(monkeypatch):
    monkeypatch.setattr(editor, "REMOTE_IMAGE_DOWNLOAD_RETRY_COUNT", -1, raising=False)

    with pytest.raises(editor.ImageProcessingError) as exc_info:
        editor._download_remote_image_with_limit("https://example.com/image.png")

    assert exc_info.value.category == "internal_error"


def test_first_bad_candidate_does_not_hide_later_valid_candidate(monkeypatch):
    output_bytes = png_bytes((0, 100, 0))

    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(
            payload={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {
                                    "type": "output_image",
                                    "b64_json": "%%%not-base64%%%",
                                    "mime_type": "image/png",
                                },
                                {
                                    "type": "output_image",
                                    "b64_json": b64_json(output_bytes),
                                    "mime_type": "image/png",
                                },
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(editor.httpx, "post", fake_post)

    messages = list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "换背景"}))

    assert messages[0]["message_type"] == "blob"
    assert messages[0]["blob"] == output_bytes
    assert messages[-1]["payload"]["meta"]["partial_failures"][0]["index"] == 1


def test_remote_download_wall_clock_limit_is_enforced(monkeypatch):
    monkeypatch.setattr(editor, "MAX_DOWNLOAD_WALL_SECONDS", 1, raising=False)
    timeline = iter([100.0, 100.5, 101.5])
    monkeypatch.setattr(time, "monotonic", lambda: next(timeline))

    def fake_stream(method, url, timeout=None, **kwargs):
        return FakeStreamResponse(
            chunks=[b"not-yet-too-large", b"still-dripping"],
            headers={"Content-Type": "image/png"},
        )

    monkeypatch.setattr(editor.httpx, "stream", fake_stream, raising=False)

    with pytest.raises(editor.ImageProcessingError) as exc_info:
        editor._download_remote_image_with_limit("https://example.com/slow.png")

    assert exc_info.value.category == "remote_image_download_timeout"


def test_remote_output_url_is_downloaded_by_default_with_safety_checks(monkeypatch):
    output_bytes = png_bytes((120, 80, 40))
    mock_dns_to_public_ip(monkeypatch)

    def fake_post(url, timeout=None, **kwargs):
        return FakeResponse(
            payload={
                "choices": [
                    {
                        "message": {
                            "images": [
                                {
                                    "type": "image_url",
                                    "image_url": {"url": "https://example.com/output.png"},
                                }
                            ]
                        }
                    }
                ]
            }
        )

    def fake_stream(method, url, timeout=None, **kwargs):
        assert url == "https://example.com/output.png"
        return FakeStreamResponse(chunks=[output_bytes], headers={"Content-Type": "image/png"})

    monkeypatch.setattr(editor.httpx, "post", fake_post)
    monkeypatch.setattr(editor.httpx, "stream", fake_stream, raising=False)

    messages = list(make_tool()._invoke({"reference_image": data_url(png_bytes()), "prompt": "改成白底"}))

    assert messages[0]["blob"] == output_bytes
