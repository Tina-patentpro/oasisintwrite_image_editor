"""OasisIntWrite image editing tool for Dify with file-first image delivery."""

from __future__ import annotations

import base64
import binascii
import io
import ipaddress
import math
import os
import random
import re
import socket
import time
import warnings
from typing import Any, Generator
from urllib.parse import parse_qsl, urljoin, urlparse, urlunparse

import httpx
from PIL import Image, ImageFile, UnidentifiedImageError

try:
    from dify_plugin import Tool
    from dify_plugin.entities.tool import ToolInvokeMessage
except ModuleNotFoundError:  # pragma: no cover - local test fallback only

    class ToolInvokeMessage(dict):
        """Local fallback for tests when dify_plugin is unavailable."""

    class Tool:
        """Local fallback for tests when dify_plugin is unavailable."""

        def create_json_message(self, payload: dict[str, Any]) -> ToolInvokeMessage:
            return ToolInvokeMessage({"message_type": "json", "payload": payload})

        def create_blob_message(
            self,
            blob: bytes,
            meta: dict[str, Any] | None = None,
            save_as: str | None = None,
        ) -> ToolInvokeMessage:
            return ToolInvokeMessage(
                {
                    "message_type": "blob",
                    "blob": blob,
                    "meta": meta or {},
                    "save_as": save_as,
                }
            )


MODEL_ID = "gpt-image-2-vip"
QUALITY_STYLE_MODEL_ID = os.getenv("OASISINTWRITE_IMAGE_EDITOR_QUALITY_STYLE_MODEL_ID", "gpt-image-2")
PAYLOAD_STYLE = os.getenv("OASISINTWRITE_IMAGE_EDITOR_PAYLOAD_STYLE", "image_config").strip().lower()
SERVICE_PROVIDER = "tu-zi"
CHAT_COMPLETIONS_URL = "https://api.tu-zi.com/v1/chat/completions"
HTTPX_REQUEST_ERROR = getattr(httpx, "RequestError", getattr(httpx, "RequestException", Exception))
DEFAULT_IMAGE_SIZE = "2K"
DEFAULT_ASPECT_RATIO = "1:1"
SUPPORTED_IMAGE_SIZES = {"1K", "2K", "4K"}
SUPPORTED_ASPECT_RATIOS = (
    "1:8",
    "1:4",
    "9:16",
    "2:3",
    "3:4",
    "4:5",
    "1:1",
    "5:4",
    "4:3",
    "3:2",
    "16:9",
    "21:9",
    "4:1",
    "8:1",
)
SUPPORTED_REFERENCE_MIME_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MIME_TYPE_ALIASES = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-png": "image/png",
}
UNSAFE_REMOTE_HOSTNAMES = {
    "localhost",
    "metadata.google.internal",
    "metadata.azure.com",
}
SIZE_DIRECTIVE_PATTERN = re.compile(
    r"(?im)^\s*(?:尺寸|size)\s*[:：]\s*([A-Za-z0-9.]+)\s*$"
)
ASPECT_RATIO_DIRECTIVE_PATTERN = re.compile(
    r"(?im)^\s*(?:比例|aspect[_\s-]?ratio)\s*[:：]\s*(\S.*?)\s*$"
)
MARKDOWN_IMAGE_PATTERN = re.compile(r"!\[.*?\]\(((?:https?://|data:image/)[^\)]+)\)")
DATA_URL_PATTERN = re.compile(
    r"^data:(?P<mime>[-\w.+/]+);base64,(?P<data>.+)$", re.IGNORECASE | re.DOTALL
)
BASE64_WHITESPACE_PATTERN = re.compile(r"\s+")
PNG_IEND_CHUNK = b"\x00\x00\x00\x00IEND\xaeB`\x82"
JPEG_EOI_MARKER = b"\xff\xd9"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
REMOTE_IMAGE_HEADERS = {"Accept": "image/*"}
DEFAULT_CONNECT_TIMEOUT_SECONDS = 30.0
DEFAULT_READ_TIMEOUT_SECONDS = 900.0
DEFAULT_MAX_IMAGE_BYTES = 20971520
DEFAULT_MAX_IMAGE_PIXELS = 33000000
DEFAULT_MAX_DOWNLOAD_WALL_SECONDS = 60.0
DEFAULT_RETRY_BACKOFF_BASE_SECONDS = 0.5
DEFAULT_RETRY_JITTER_SECONDS = 0.25
MAX_REMOTE_IMAGE_REDIRECTS = 3
UNSAFE_IP_NETWORKS = (
    ipaddress.ip_network("100.64.0.0/10"),
)
SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{6,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9_.-]+", re.IGNORECASE),
)
MAX_UPSTREAM_ERROR_MESSAGE_LENGTH = 500


def _env_float(name: str, default: float, min_value: float) -> float:
    raw_value = os.getenv(name)
    if raw_value is None or not raw_value.strip():
        return default
    try:
        parsed_value = float(raw_value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed_value) or parsed_value < min_value:
        return default
    return parsed_value


def _env_int(name: str, default: int, min_value: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None or not raw_value.strip():
        return default
    try:
        parsed_value = int(raw_value)
    except (TypeError, ValueError):
        return default
    if parsed_value < min_value:
        return default
    return parsed_value


def _env_bool(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None or not raw_value.strip():
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    return default


CONNECT_TIMEOUT_SECONDS = _env_float(
    "OASISINTWRITE_IMAGE_EDITOR_CONNECT_TIMEOUT_SECONDS",
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    0.1,
)
READ_TIMEOUT_SECONDS = _env_float(
    "OASISINTWRITE_IMAGE_EDITOR_READ_TIMEOUT_SECONDS",
    DEFAULT_READ_TIMEOUT_SECONDS,
    1.0,
)
MAX_IMAGE_BYTES = _env_int(
    "OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_BYTES",
    DEFAULT_MAX_IMAGE_BYTES,
    1,
)
MAX_IMAGE_PIXELS = _env_int(
    "OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_PIXELS",
    DEFAULT_MAX_IMAGE_PIXELS,
    1,
)
ALLOW_REMOTE_REFERENCE_URL = _env_bool(
    "OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_REFERENCE_URL",
    False,
)
ALLOW_HTTP_DIFY_FILE_REFERENCE_URL = _env_bool(
    "OASISINTWRITE_IMAGE_EDITOR_ALLOW_HTTP_DIFY_FILE_REFERENCE_URL",
    True,
)
DIFY_INTERNAL_FILES_URL = (
    os.getenv("OASISINTWRITE_IMAGE_EDITOR_DIFY_INTERNAL_FILES_URL")
    or os.getenv("INTERNAL_FILES_URL")
    or os.getenv("PLUGIN_DIFY_INNER_API_URL")
    or ""
).strip()
ALLOW_REMOTE_OUTPUT_URL = _env_bool(
    "OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_OUTPUT_URL",
    True,
)
MAX_DOWNLOAD_WALL_SECONDS = _env_float(
    "OASISINTWRITE_IMAGE_EDITOR_MAX_DOWNLOAD_WALL_SECONDS",
    DEFAULT_MAX_DOWNLOAD_WALL_SECONDS,
    1.0,
)
REMOTE_IMAGE_DOWNLOAD_RETRY_COUNT = 2
REMOTE_IMAGE_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
ImageFile.LOAD_TRUNCATED_IMAGES = False


class ImageCandidate:
    __slots__ = ("source_format", "value", "mime_type")

    def __init__(self, source_format: str, value: Any, mime_type: str | None = None):
        self.source_format = source_format
        self.value = value
        self.mime_type = mime_type


class PreparedImage:
    __slots__ = ("source_format", "image_bytes", "mime_type", "width", "height", "filename")

    def __init__(
        self,
        source_format: str,
        image_bytes: bytes,
        mime_type: str,
        width: int,
        height: int,
        filename: str,
    ):
        self.source_format = source_format
        self.image_bytes = image_bytes
        self.mime_type = mime_type
        self.width = width
        self.height = height
        self.filename = filename


class PreparedReferenceImage:
    __slots__ = ("data_url", "source_format", "mime_type", "width", "height", "byte_count")

    def __init__(
        self,
        data_url: str,
        source_format: str,
        mime_type: str,
        width: int,
        height: int,
        byte_count: int,
    ):
        self.data_url = data_url
        self.source_format = source_format
        self.mime_type = mime_type
        self.width = width
        self.height = height
        self.byte_count = byte_count


class ImageProcessingError(RuntimeError):
    """Raised when an image cannot be transformed into a valid Dify file."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category


class ToolError(Exception):
    """Structured tool error with a stable category for Dify/runtime callers."""

    def __init__(self, category: str, message: str):
        super().__init__(_format_error_message(category, message))
        self.category = category
        self.message = message


def _format_error_message(category: str, message: str) -> str:
    return f"[{category}] {message}"


def _sanitize_upstream_error_message(message: str) -> str:
    sanitized = message or ""
    for pattern in SECRET_PATTERNS:
        sanitized = pattern.sub("[REDACTED]", sanitized)
    if len(sanitized) > MAX_UPSTREAM_ERROR_MESSAGE_LENGTH:
        sanitized = sanitized[:MAX_UPSTREAM_ERROR_MESSAGE_LENGTH] + "..."
    return sanitized


def _raise_tool_error(category: str, message: str) -> None:
    raise ToolError(category, message)


def normalize_image_size(value: str) -> str:
    return value.strip().upper()


def normalize_aspect_ratio(value: str) -> str:
    matched = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", value or "")
    if not matched:
        raise ValueError(
            "Invalid aspect ratio directive. Supported values: "
            + ", ".join(SUPPORTED_ASPECT_RATIOS)
        )
    width = int(matched.group(1))
    height = int(matched.group(2))
    if width <= 0 or height <= 0:
        raise ValueError(
            "Invalid aspect ratio directive. Supported values: "
            + ", ".join(SUPPORTED_ASPECT_RATIOS)
        )
    return f"{width}:{height}"


def _aspect_ratio_value(value: str) -> float:
    width, height = value.split(":", 1)
    return int(width) / int(height)


def infer_supported_aspect_ratio(width: int, height: int) -> str:
    try:
        numeric_width = int(width)
        numeric_height = int(height)
    except (TypeError, ValueError):
        return DEFAULT_ASPECT_RATIO
    if numeric_width <= 0 or numeric_height <= 0:
        return DEFAULT_ASPECT_RATIO

    target_ratio = numeric_width / numeric_height
    return min(
        SUPPORTED_ASPECT_RATIOS,
        key=lambda supported: abs(math.log(target_ratio / _aspect_ratio_value(supported))),
    )


def build_request_timeout() -> httpx.Timeout:
    return httpx.Timeout(
        timeout=READ_TIMEOUT_SECONDS,
        connect=CONNECT_TIMEOUT_SECONDS,
        read=READ_TIMEOUT_SECONDS,
        write=READ_TIMEOUT_SECONDS,
        pool=CONNECT_TIMEOUT_SECONDS,
    )


def parse_prompt_directives(prompt: str) -> tuple[str, str, str | None]:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Prompt is required and must be a string")

    size_matches = list(SIZE_DIRECTIVE_PATTERN.finditer(prompt))
    aspect_ratio_matches = list(ASPECT_RATIO_DIRECTIVE_PATTERN.finditer(prompt))
    selected_size = DEFAULT_IMAGE_SIZE
    selected_aspect_ratio: str | None = None

    for match in size_matches:
        candidate = normalize_image_size(match.group(1))
        if candidate not in SUPPORTED_IMAGE_SIZES:
            raise ValueError("Invalid image size directive. Supported values: 1K, 2K, 4K")
        selected_size = candidate

    for match in aspect_ratio_matches:
        candidate = normalize_aspect_ratio(match.group(1))
        if candidate not in SUPPORTED_ASPECT_RATIOS:
            raise ValueError(
                "Invalid aspect ratio directive. Supported values: "
                + ", ".join(SUPPORTED_ASPECT_RATIOS)
            )
        selected_aspect_ratio = candidate

    cleaned_lines: list[str] = []
    for line in prompt.splitlines():
        if SIZE_DIRECTIVE_PATTERN.match(line) or ASPECT_RATIO_DIRECTIVE_PATTERN.match(line):
            continue
        stripped = line.strip()
        if stripped:
            cleaned_lines.append(stripped)

    cleaned_prompt = "\n".join(cleaned_lines).strip()
    if (size_matches or aspect_ratio_matches) and not cleaned_prompt:
        raise ValueError("Prompt must still include an edit instruction after removing directives")

    return cleaned_prompt or prompt.strip(), selected_size, selected_aspect_ratio


def parse_prompt_and_image_size(prompt: str) -> tuple[str, str]:
    cleaned_prompt, selected_size, _selected_aspect_ratio = parse_prompt_directives(prompt)
    return cleaned_prompt, selected_size


def build_image_edit_payload(
    prompt: str,
    reference_image_data_url: str,
    image_size: str,
    aspect_ratio: str,
) -> dict[str, Any]:
    payload = {
        "model": QUALITY_STYLE_MODEL_ID if PAYLOAD_STYLE == "quality" else MODEL_ID,
        "modalities": ["image", "text"],
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": prompt,
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": reference_image_data_url,
                        },
                    },
                ],
            }
        ],
        "max_tokens": 1000,
    }
    if PAYLOAD_STYLE == "quality":
        payload["quality"] = image_size.lower()
    else:
        payload["image_config"] = {
            "aspect_ratio": aspect_ratio,
            "image_size": image_size,
        }
    return payload


def _response_message(response_data: dict[str, Any]) -> dict[str, Any]:
    try:
        message = response_data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return {}
    return message if isinstance(message, dict) else {}


def _normalize_mime_type(value: str | None) -> str | None:
    if not value or not isinstance(value, str):
        return None
    normalized = value.split(";", 1)[0].strip().lower()
    return MIME_TYPE_ALIASES.get(normalized, normalized)


def _detect_source_format(value: str) -> str:
    return "data_url" if isinstance(value, str) and value.startswith("data:image/") else "url"


def extract_image_candidates(response_data: dict[str, Any]) -> list[ImageCandidate]:
    message = _response_message(response_data)
    candidates: list[ImageCandidate] = []

    def _append_value(value: Any, mime_type: str | None = None) -> None:
        if isinstance(value, str) and value:
            candidates.append(
                ImageCandidate(
                    source_format=_detect_source_format(value),
                    value=value,
                    mime_type=_normalize_mime_type(mime_type),
                )
            )
        elif isinstance(value, dict):
            url = value.get("url")
            nested_mime = value.get("mime_type") or value.get("mimeType") or mime_type
            if isinstance(url, str) and url:
                candidates.append(
                    ImageCandidate(
                        source_format=_detect_source_format(url),
                        value=url,
                        mime_type=_normalize_mime_type(nested_mime),
                    )
                )

    def _append_part(part: dict[str, Any]) -> None:
        mime_type = part.get("mime_type") or part.get("mimeType")
        _append_value(part.get("image_url"), mime_type)
        _append_value(part.get("imageUrl"), mime_type)
        _append_value(part.get("url"), mime_type)
        b64_json = part.get("b64_json")
        if isinstance(b64_json, str) and b64_json:
            candidates.append(
                ImageCandidate(
                    source_format="b64_json",
                    value=b64_json,
                    mime_type=_normalize_mime_type(mime_type),
                )
            )
        text = part.get("text")
        if isinstance(text, str):
            for matched_url in MARKDOWN_IMAGE_PATTERN.findall(text):
                candidates.append(
                    ImageCandidate(
                        source_format=_detect_source_format(matched_url),
                        value=matched_url,
                    )
                )

    content = message.get("content")
    if isinstance(content, str):
        for matched_url in MARKDOWN_IMAGE_PATTERN.findall(content):
            candidates.append(
                ImageCandidate(
                    source_format=_detect_source_format(matched_url),
                    value=matched_url,
                )
            )
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                _append_part(part)

    images_field = message.get("images")
    if isinstance(images_field, list):
        for item in images_field:
            if isinstance(item, str):
                candidates.append(
                    ImageCandidate(
                        source_format=_detect_source_format(item),
                        value=item,
                    )
                )
            elif isinstance(item, dict):
                _append_part(item)

    deduped: list[ImageCandidate] = []
    seen: set[tuple[str, str]] = set()
    for candidate in candidates:
        if not isinstance(candidate.value, str):
            continue
        key = (candidate.source_format, candidate.value)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(candidate)
    return deduped


def _raise_image_too_large(label: str = "图片") -> None:
    raise ImageProcessingError(
        "image_too_large",
        f"{label}超过大小上限：{MAX_IMAGE_BYTES} bytes",
    )


def _assert_image_size(byte_count: int, label: str = "图片") -> None:
    if byte_count > MAX_IMAGE_BYTES:
        _raise_image_too_large(label)


def _assert_pixel_count(width: int, height: int, label: str = "图片") -> None:
    try:
        pixel_count = int(width) * int(height)
    except (TypeError, ValueError):
        return
    if pixel_count > MAX_IMAGE_PIXELS:
        raise ImageProcessingError(
            "image_pixel_limit",
            f"{label}像素数超过上限：{pixel_count} > {MAX_IMAGE_PIXELS}",
        )


def _max_base64_encoded_length() -> int:
    return ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 1024


def _assert_base64_encoded_length(encoded_value: str, label: str = "base64 图片") -> None:
    if len(encoded_value) > _max_base64_encoded_length():
        _raise_image_too_large(label)


def _estimate_base64_decoded_size(cleaned_value: str) -> int:
    if not cleaned_value:
        return 0
    padding = len(cleaned_value) - len(cleaned_value.rstrip("="))
    return max(0, (len(cleaned_value) * 3) // 4 - padding)


def _clean_base64_value(encoded_value: str) -> str:
    _assert_base64_encoded_length(encoded_value)
    cleaned = BASE64_WHITESPACE_PATTERN.sub("", encoded_value)
    estimated_size = _estimate_base64_decoded_size(cleaned)
    _assert_image_size(estimated_size, "base64 图片")
    return cleaned


def _decode_base64_bytes(encoded_value: str) -> bytes:
    cleaned = _clean_base64_value(encoded_value)
    try:
        image_bytes = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageProcessingError("decode_failed", f"图片解码失败: {exc}") from exc
    _assert_image_size(len(image_bytes))
    return image_bytes


def _extension_for_mime_type(mime_type: str) -> str:
    return {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/webp": "webp",
        "image/gif": "gif",
        "image/bmp": "bmp",
        "image/tiff": "tiff",
    }.get(mime_type, "bin")


def _validate_png_chunk_tail(image_bytes: bytes) -> None:
    if not image_bytes.startswith(PNG_SIGNATURE):
        raise ImageProcessingError("corrupted_image", "图片损坏或截断: PNG 签名无效")
    offset = len(PNG_SIGNATURE)
    while True:
        if offset + 12 > len(image_bytes):
            raise ImageProcessingError("corrupted_image", "图片损坏或截断: PNG chunk 不完整")
        length = int.from_bytes(image_bytes[offset : offset + 4], "big")
        chunk_type = image_bytes[offset + 4 : offset + 8]
        next_offset = offset + 12 + length
        if next_offset > len(image_bytes):
            raise ImageProcessingError("corrupted_image", "图片损坏或截断: PNG chunk 长度无效")
        if chunk_type == b"IEND":
            if next_offset != len(image_bytes):
                raise ImageProcessingError("corrupted_image", "图片包含 IEND 后附加数据")
            return
        offset = next_offset


def _validate_image_bytes(image_bytes: bytes, declared_mime_type: str | None) -> tuple[str, int, int]:
    if not image_bytes:
        raise ImageProcessingError("upstream_no_image", "提取到的图片字节为空")
    _assert_image_size(len(image_bytes))

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as image:
                width, height = image.size
                _assert_pixel_count(width, height)
                detected_format = image.format
                image.verify()

            with Image.open(io.BytesIO(image_bytes)) as image:
                image.load()
                width, height = image.size
                _assert_pixel_count(width, height)
                detected_format = image.format or detected_format
    except ImageProcessingError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombWarning) as exc:
        raise ImageProcessingError("corrupted_image", f"图片损坏或截断: {exc}") from exc

    detected_mime_type = Image.MIME.get(detected_format or "")
    if not detected_mime_type:
        raise ImageProcessingError("mime_mismatch", "图片 MIME 无法识别")
    detected_mime_type = _normalize_mime_type(detected_mime_type) or detected_mime_type

    declared_mime_type = _normalize_mime_type(declared_mime_type)
    if declared_mime_type and declared_mime_type != detected_mime_type:
        raise ImageProcessingError(
            "mime_mismatch",
            f"MIME 不匹配：声明为 {declared_mime_type}，实际为 {detected_mime_type}",
        )

    if detected_mime_type == "image/png":
        _validate_png_chunk_tail(image_bytes)

    if detected_mime_type == "image/jpeg":
        eoi_offset = image_bytes.rfind(JPEG_EOI_MARKER)
        if eoi_offset == -1:
            raise ImageProcessingError("corrupted_image", "图片损坏或截断: JPEG 缺少 EOI")
        if eoi_offset + len(JPEG_EOI_MARKER) != len(image_bytes):
            raise ImageProcessingError("corrupted_image", "图片包含 EOI 后附加数据")

    return detected_mime_type, width, height


def _is_unsafe_ip_address(ip_address: ipaddress._BaseAddress) -> bool:
    return (
        ip_address.is_private
        or ip_address.is_loopback
        or ip_address.is_link_local
        or ip_address.is_multicast
        or ip_address.is_reserved
        or ip_address.is_unspecified
        or str(ip_address) == "100.100.100.200"
        or any(ip_address in network for network in UNSAFE_IP_NETWORKS)
    )


def _is_unsafe_remote_hostname(hostname: str) -> bool:
    normalized = hostname.strip().strip("[]").lower().rstrip(".")
    if not normalized:
        return True
    if normalized in UNSAFE_REMOTE_HOSTNAMES or normalized.endswith(".localhost"):
        return True
    try:
        ip_address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    return _is_unsafe_ip_address(ip_address)


def _resolve_remote_hostname_addresses(hostname: str, port: int) -> list[ipaddress._BaseAddress]:
    try:
        resolved = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 主机无法解析") from exc

    addresses: list[ipaddress._BaseAddress] = []
    for item in resolved:
        try:
            sockaddr = item[4]
            address = ipaddress.ip_address(sockaddr[0])
        except (IndexError, TypeError, ValueError):
            continue
        addresses.append(address)

    if not addresses:
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 未解析到有效 IP")
    return addresses


def _is_signed_dify_file_preview_url(parsed: Any) -> bool:
    if not ALLOW_HTTP_DIFY_FILE_REFERENCE_URL:
        return False
    if parsed.scheme.lower() != "http":
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 80):
        return False
    if not re.fullmatch(r"/files/[^/]+/file-preview", parsed.path or ""):
        return False
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    return all(query.get(key) for key in ("timestamp", "nonce", "sign"))


def _validate_remote_image_url_safety(url: str) -> None:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme == "https":
        default_port = 443
        allowed_ports = (None, 443)
    elif _is_signed_dify_file_preview_url(parsed):
        default_port = 80
        allowed_ports = (None, 80)
    else:
        raise ImageProcessingError(
            "unsafe_remote_image_url",
            "Remote image URL must use https, except signed Dify file-preview http URLs.",
        )
    hostname = parsed.hostname
    if not hostname:
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 缺少主机名")
    if parsed.username or parsed.password:
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 不得包含用户名或密码")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 端口无效") from exc
    if port not in allowed_ports:
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 仅允许默认端口")
    if _is_unsafe_remote_hostname(hostname):
        raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 指向本机、内网或保留地址")
    for resolved_ip in _resolve_remote_hostname_addresses(hostname, port or default_port):
        if _is_unsafe_ip_address(resolved_ip):
            raise ImageProcessingError("unsafe_remote_image_url", "远程图片 URL 解析到本机、内网或保留地址")


def _validate_internal_dify_files_base_url(base_url: str) -> None:
    parsed = urlparse(base_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ImageProcessingError(
            "unsafe_internal_files_url",
            "Dify 内部文件访问地址必须是 http(s) URL",
        )
    if parsed.username or parsed.password:
        raise ImageProcessingError(
            "unsafe_internal_files_url",
            "Dify 内部文件访问地址不得包含用户名或密码",
        )
    hostname = parsed.hostname
    if not hostname:
        raise ImageProcessingError("unsafe_internal_files_url", "Dify 内部文件访问地址缺少主机名")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ImageProcessingError("unsafe_internal_files_url", "Dify 内部文件访问地址端口无效") from exc
    normalized = hostname.strip().strip("[]").lower().rstrip(".")
    if _is_unsafe_remote_hostname(normalized):
        raise ImageProcessingError(
            "unsafe_internal_files_url",
            "Dify 内部文件访问地址指向本机、元数据、内网或保留地址",
        )
    # Docker compose service names such as "api" are allowed intentionally. Fully
    # qualified names and IP literals are resolved and checked to prevent env-var
    # pollution from routing signed file previews to cloud metadata endpoints.
    if "." in normalized or ":" in normalized:
        default_port = 443 if parsed.scheme.lower() == "https" else 80
        for resolved_ip in _resolve_remote_hostname_addresses(hostname, port or default_port):
            if _is_unsafe_ip_address(resolved_ip):
                raise ImageProcessingError(
                    "unsafe_internal_files_url",
                    "Dify 内部文件访问地址解析到本机、内网、元数据或保留地址",
                )


def _internal_dify_file_preview_fetch_url(url: str) -> str:
    parsed = urlparse(url)
    if not _is_signed_dify_file_preview_url(parsed) or not DIFY_INTERNAL_FILES_URL:
        return url

    base = urlparse(DIFY_INTERNAL_FILES_URL)
    _validate_internal_dify_files_base_url(DIFY_INTERNAL_FILES_URL)

    base_path = base.path.rstrip("/")
    fetch_path = f"{base_path}{parsed.path}" if base_path else parsed.path
    return urlunparse((base.scheme, base.netloc, fetch_path, "", parsed.query, ""))


def _ensure_reference_remote_url_allowed(url: str) -> None:
    if not ALLOW_REMOTE_REFERENCE_URL and not _is_signed_dify_file_preview_url(urlparse(url)):
        raise ImageProcessingError(
            "remote_reference_url_disabled",
            "远程参考图 URL 已被配置禁用；请通过 Dify file/base64_data 传入图片，"
            "或显式设置 OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_REFERENCE_URL=true",
        )
    _validate_remote_image_url_safety(url)


def _retry_after_seconds(response: httpx.Response | Any) -> float | None:
    value = getattr(response, "headers", {}).get("Retry-After")
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed < 0:
        return None
    return min(parsed, MAX_DOWNLOAD_WALL_SECONDS)


def _retry_delay_seconds(attempt: int, response: httpx.Response | Any | None = None) -> float:
    retry_after = _retry_after_seconds(response) if response is not None else None
    if retry_after is not None:
        return retry_after
    return DEFAULT_RETRY_BACKOFF_BASE_SECONDS * (2 ** max(attempt - 1, 0)) + (
        random.random() * DEFAULT_RETRY_JITTER_SECONDS
    )


def _request_with_retry(
    method: str,
    url: str,
    retry_count: int,
    retryable_status_codes: set[int] | None = None,
    **kwargs: Any,
) -> httpx.Response:
    if retry_count < 0:
        raise ImageProcessingError("internal_error", "HTTP retry_count must be non-negative")
    attempts = retry_count + 1
    request_timeout = kwargs.pop("timeout", build_request_timeout())
    requester = httpx.post if method.upper() == "POST" else httpx.get
    retryable_status_codes = retryable_status_codes or set()

    for attempt in range(1, attempts + 1):
        try:
            response = requester(url, timeout=request_timeout, **kwargs)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            if status_code in retryable_status_codes and attempt < attempts:
                time.sleep(_retry_delay_seconds(attempt, exc.response))
                continue
            raise
        except (httpx.TimeoutException, HTTPX_REQUEST_ERROR):
            raise

    raise ImageProcessingError("internal_error", "Unexpected retry flow while sending HTTP request")


def _content_length(headers: Any) -> int | None:
    try:
        value = headers.get("Content-Length") or headers.get("content-length")
    except AttributeError:
        return None
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _download_remote_image_with_limit(url: str) -> tuple[bytes, dict[str, str]]:
    current_url = url
    redirects_followed = 0
    started_at = time.monotonic()

    while True:
        _validate_remote_image_url_safety(current_url)
        fetch_url = _internal_dify_file_preview_fetch_url(current_url)
        attempts = REMOTE_IMAGE_DOWNLOAD_RETRY_COUNT + 1
        request_timeout = build_request_timeout()
        redirect_target: str | None = None

        for attempt in range(1, attempts + 1):
            try:
                with httpx.stream(
                    "GET",
                    fetch_url,
                    timeout=request_timeout,
                    headers=REMOTE_IMAGE_HEADERS,
                    follow_redirects=False,
                ) as response:
                    headers = dict(response.headers)
                    if 300 <= response.status_code < 400:
                        location = headers.get("Location") or headers.get("location")
                        if not location:
                            raise ImageProcessingError(
                                "remote_image_redirect_failed",
                                "远程图片重定向缺少 Location",
                            )
                        if redirects_followed >= MAX_REMOTE_IMAGE_REDIRECTS:
                            raise ImageProcessingError(
                                "remote_image_redirect_failed",
                                "远程图片重定向次数过多",
                            )
                        redirect_target = urljoin(current_url, location)
                        _validate_remote_image_url_safety(redirect_target)
                        redirects_followed += 1
                        break

                    response.raise_for_status()
                    declared_length = _content_length(headers)
                    if declared_length is not None:
                        _assert_image_size(declared_length, "远程图片")

                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        if not chunk:
                            continue
                        if time.monotonic() - started_at > MAX_DOWNLOAD_WALL_SECONDS:
                            raise ImageProcessingError(
                                "remote_image_download_timeout",
                                "远程图片下载超过总时长上限",
                            )
                        total += len(chunk)
                        _assert_image_size(total, "远程图片")
                        chunks.append(chunk)
                    return b"".join(chunks), headers
            except ImageProcessingError:
                raise
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code if exc.response is not None else None
                if status_code in REMOTE_IMAGE_RETRYABLE_STATUS_CODES and attempt < attempts:
                    time.sleep(_retry_delay_seconds(attempt, exc.response))
                    continue
                raise
            except (httpx.TimeoutException, HTTPX_REQUEST_ERROR):
                if attempt == attempts:
                    raise
                time.sleep(_retry_delay_seconds(attempt))

        if redirect_target is not None:
            current_url = redirect_target
            continue

        raise ImageProcessingError("internal_error", "Unexpected retry flow while downloading remote image")


def _extract_http_error_message(exc: httpx.HTTPStatusError) -> str:
    message = str(exc)
    try:
        detail = exc.response.json()
        if isinstance(detail, dict) and "error" in detail:
            error = detail["error"]
            if isinstance(error, dict):
                message = error.get("message", message)
            elif isinstance(error, str):
                message = error
    except Exception:
        pass
    return _sanitize_upstream_error_message(message)


def _categorize_http_error(status_code: int, message: str) -> str:
    lowered = message.lower()
    if status_code in {401, 403}:
        return "authorization_error"
    if status_code == 429:
        return "rate_limit"
    if status_code == 503:
        return "server_unavailable"
    if status_code == 402 or "quota" in lowered or "credit" in lowered:
        return "quota_exceeded"
    return "upstream_http_error"


def _prepare_data_url_candidate(candidate: ImageCandidate, index: int) -> PreparedImage:
    if not isinstance(candidate.value, str):
        raise ImageProcessingError("decode_failed", "图片解码失败: data URL 不是字符串")
    matched = DATA_URL_PATTERN.match(candidate.value)
    if not matched:
        raise ImageProcessingError("decode_failed", "图片解码失败: data URL 格式无效")

    declared_mime_type = _normalize_mime_type(candidate.mime_type or matched.group("mime"))
    image_bytes = _decode_base64_bytes(matched.group("data"))
    return _prepare_image_from_bytes(
        image_bytes=image_bytes,
        declared_mime_type=declared_mime_type,
        source_format="data_url",
        index=index,
    )


def _prepare_b64_json_candidate(candidate: ImageCandidate, index: int) -> PreparedImage:
    if not isinstance(candidate.value, str):
        raise ImageProcessingError("decode_failed", "图片解码失败: b64_json 不是字符串")
    image_bytes = _decode_base64_bytes(candidate.value)
    return _prepare_image_from_bytes(
        image_bytes=image_bytes,
        declared_mime_type=candidate.mime_type,
        source_format="b64_json",
        index=index,
    )


def _prepare_bytes_candidate(candidate: ImageCandidate, index: int) -> PreparedImage:
    if not isinstance(candidate.value, (bytes, bytearray, memoryview)):
        raise ImageProcessingError("decode_failed", "图片解码失败: 参考图字节无效")
    return _prepare_image_from_bytes(
        image_bytes=bytes(candidate.value),
        declared_mime_type=candidate.mime_type,
        source_format="bytes",
        index=index,
    )


def _prepare_remote_url_candidate(candidate: ImageCandidate, index: int) -> PreparedImage:
    image_bytes, headers = _download_remote_image_with_limit(candidate.value)
    declared_mime_type = _normalize_mime_type(candidate.mime_type or headers.get("Content-Type"))
    return _prepare_image_from_bytes(
        image_bytes=image_bytes,
        declared_mime_type=declared_mime_type,
        source_format="url",
        index=index,
    )


def _prepare_image_from_bytes(
    image_bytes: bytes,
    declared_mime_type: str | None,
    source_format: str,
    index: int,
) -> PreparedImage:
    detected_mime_type, width, height = _validate_image_bytes(image_bytes, declared_mime_type)
    extension = _extension_for_mime_type(detected_mime_type)
    return PreparedImage(
        source_format=source_format,
        image_bytes=image_bytes,
        mime_type=detected_mime_type,
        width=width,
        height=height,
        filename=f"oasisintwrite-image-editor-output-{index}.{extension}",
    )


def materialize_image_candidate(
    candidate: ImageCandidate,
    index: int,
    *,
    allow_remote_url: bool | None = None,
) -> PreparedImage:
    if candidate.source_format == "data_url":
        return _prepare_data_url_candidate(candidate, index)
    if candidate.source_format == "b64_json":
        return _prepare_b64_json_candidate(candidate, index)
    if candidate.source_format == "url":
        if allow_remote_url is None:
            allow_remote_url = ALLOW_REMOTE_OUTPUT_URL
        if not allow_remote_url:
            raise ImageProcessingError(
                "remote_image_url_disabled",
                "远程图片 URL 下载默认关闭；请让上游返回 data URL 或 b64_json，"
                "或显式设置 OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_OUTPUT_URL=true",
            )
        return _prepare_remote_url_candidate(candidate, index)
    if candidate.source_format == "bytes":
        return _prepare_bytes_candidate(candidate, index)
    raise ImageProcessingError("upstream_no_image", f"不支持的图片格式 {candidate.source_format}")


def _get_field(value: Any, names: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        for name in names:
            if name in value and value[name] is not None:
                return value[name]
    for name in names:
        if hasattr(value, name):
            field_value = getattr(value, name)
            if field_value is not None:
                return field_value
    return None


def _candidate_from_reference_image(reference_image: Any) -> ImageCandidate:
    if reference_image is None:
        raise ImageProcessingError("source_image_missing", "请提供一张参考图")

    if isinstance(reference_image, (bytes, bytearray, memoryview)):
        return ImageCandidate("bytes", bytes(reference_image))

    if isinstance(reference_image, str):
        value = reference_image.strip()
        if not value:
            raise ImageProcessingError("source_image_missing", "请提供一张参考图")
        if value.startswith("data:image/"):
            return ImageCandidate("data_url", value)
        if value.startswith(("http://", "https://")):
            _ensure_reference_remote_url_allowed(value)
            return ImageCandidate("url", value)
        return ImageCandidate("b64_json", value)

    byte_value = _get_field(reference_image, ("blob", "bytes", "content", "data"))
    if isinstance(byte_value, (bytes, bytearray, memoryview)):
        mime_type = _normalize_mime_type(_get_field(reference_image, ("mime_type", "mimeType")))
        return ImageCandidate("bytes", bytes(byte_value), mime_type=mime_type)

    data_value = _get_field(reference_image, ("data", "base64_data", "base64", "b64_json"))
    if isinstance(data_value, str) and data_value.strip():
        candidate = _candidate_from_reference_image(data_value)
        candidate.mime_type = candidate.mime_type or _normalize_mime_type(
            _get_field(reference_image, ("mime_type", "mimeType"))
        )
        return candidate

    url_value = _get_field(reference_image, ("url", "remote_url", "download_url", "preview_url"))
    if isinstance(url_value, str) and url_value.strip():
        candidate = _candidate_from_reference_image(url_value)
        candidate.mime_type = candidate.mime_type or _normalize_mime_type(
            _get_field(reference_image, ("mime_type", "mimeType"))
        )
        return candidate

    raise ImageProcessingError("source_image_missing", "未能从 reference_image 中读取参考图")


def _map_reference_processing_error(exc: ImageProcessingError) -> ImageProcessingError:
    mapping = {
        "decode_failed": "source_image_decode_failed",
        "corrupted_image": "source_image_corrupted",
        "upstream_no_image": "source_image_missing",
        "image_too_large": "source_image_too_large",
    }
    return ImageProcessingError(mapping.get(exc.category, exc.category), str(exc))


def prepare_reference_image(reference_image: Any) -> PreparedReferenceImage:
    candidate = _candidate_from_reference_image(reference_image)
    try:
        prepared = materialize_image_candidate(candidate, index=0, allow_remote_url=True)
    except ImageProcessingError as exc:
        raise _map_reference_processing_error(exc) from exc
    except httpx.TimeoutException as exc:
        raise ImageProcessingError("source_image_fetch_failed", "参考图下载超时") from exc
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code if exc.response is not None else "unknown"
        raise ImageProcessingError("source_image_fetch_failed", f"参考图下载失败: HTTP {status_code}") from exc
    except HTTPX_REQUEST_ERROR as exc:
        raise ImageProcessingError("source_image_fetch_failed", f"参考图下载失败: {exc}") from exc

    if prepared.mime_type not in SUPPORTED_REFERENCE_MIME_TYPES:
        raise ImageProcessingError(
            "unsupported_source_image_format",
            f"参考图格式不支持: {prepared.mime_type}；支持 PNG/JPEG/WebP/GIF",
        )

    encoded = base64.b64encode(prepared.image_bytes).decode("ascii")
    return PreparedReferenceImage(
        data_url=f"data:{prepared.mime_type};base64,{encoded}",
        source_format=prepared.source_format,
        mime_type=prepared.mime_type,
        width=prepared.width,
        height=prepared.height,
        byte_count=len(prepared.image_bytes),
    )


def _image_summary(image: PreparedImage) -> dict[str, Any]:
    return {
        "filename": image.filename,
        "mime_type": image.mime_type,
        "width": image.width,
        "height": image.height,
        "source_format": image.source_format,
    }


def _reference_summary(reference_image: PreparedReferenceImage) -> dict[str, Any]:
    return {
        "mime_type": reference_image.mime_type,
        "width": reference_image.width,
        "height": reference_image.height,
        "byte_count": reference_image.byte_count,
        "source_format": reference_image.source_format,
    }


def _build_json_payload(
    images: list[PreparedImage],
    reference_image: PreparedReferenceImage,
    image_size: str,
    aspect_ratio: str,
    aspect_ratio_source: str,
    partial_failures: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    source_formats = [image.source_format for image in images]
    partial_failures = partial_failures or []
    return {
        "success": True,
        "images": [_image_summary(image) for image in images],
        "count": len(images),
        "meta": {
            "provider": SERVICE_PROVIDER,
            "mode": "image_edit",
            "model": MODEL_ID,
            "image_size": image_size,
            "aspect_ratio": aspect_ratio,
            "aspect_ratio_source": aspect_ratio_source,
            "reference_image": _reference_summary(reference_image),
            "source_format": source_formats[0] if len(source_formats) == 1 else "mixed",
            "source_formats": source_formats,
            "file_count": len(images),
            "validation_passed": True,
            "partial_failures": partial_failures,
        },
    }


class OasisIntWriteImageEditor(Tool):
    """Edit one image with one instruction through Tu-Zi Chat Completions and gpt-image-2-vip."""

    def _create_blob_file_message(self, image: PreparedImage) -> ToolInvokeMessage:
        metadata = {
            "mime_type": image.mime_type,
            "filename": image.filename,
            "width": image.width,
            "height": image.height,
        }
        try:
            return self.create_blob_message(blob=image.image_bytes, meta=metadata)
        except TypeError:
            return self.create_blob_message(
                blob=image.image_bytes,
                meta={"mime_type": image.mime_type},
                save_as=image.filename,
            )
        except Exception as exc:  # pragma: no cover - exercised via tests with stubs
            raise ImageProcessingError("file_wrap_failed", f"文件封装失败: {exc}") from exc

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        api_key = self.runtime.credentials.get("openrouter_api_key") or self.runtime.credentials.get("api_key")
        if not api_key:
            raise ToolError(
                "authorization_error",
                "API Key is required. Please configure it in the plugin settings.",
            )

        try:
            cleaned_prompt, image_size, prompt_aspect_ratio = parse_prompt_directives(
                tool_parameters.get("prompt")
            )
            reference_image = prepare_reference_image(tool_parameters.get("reference_image"))
        except ValueError as exc:
            raise ToolError("parameter_error", str(exc)) from exc
        except ImageProcessingError as exc:
            raise ToolError(exc.category, str(exc)) from exc

        if prompt_aspect_ratio:
            aspect_ratio = prompt_aspect_ratio
            aspect_ratio_source = "prompt"
        else:
            aspect_ratio = infer_supported_aspect_ratio(reference_image.width, reference_image.height)
            aspect_ratio_source = (
                "reference_image"
                if reference_image.width > 0 and reference_image.height > 0
                else "fallback"
            )

        payload = build_image_edit_payload(
            cleaned_prompt,
            reference_image.data_url,
            image_size,
            aspect_ratio,
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "OasisIntWrite Image Editor",
        }

        try:
            response = _request_with_retry(
                "POST",
                CHAT_COMPLETIONS_URL,
                retry_count=1,
                retryable_status_codes={502, 503, 504},
                json=payload,
                headers=headers,
            )
            try:
                response_data = response.json()
            except Exception as exc:
                raise ImageProcessingError(
                    "upstream_invalid_response",
                    "上游返回了非 JSON 或无效 JSON 响应",
                ) from exc

            candidates = extract_image_candidates(response_data)
            if not candidates:
                raise ImageProcessingError("upstream_no_image", "上游无图：未能从 API 响应中提取图像内容")

            prepared_images: list[PreparedImage] = []
            deferred_errors: list[dict[str, Any]] = []
            for index, candidate in enumerate(candidates, start=1):
                try:
                    prepared_images.append(materialize_image_candidate(candidate, index))
                except ImageProcessingError as exc:
                    deferred_errors.append(
                        {
                            "index": index,
                            "category": exc.category,
                            "message": _sanitize_upstream_error_message(str(exc)),
                        }
                    )

            if not prepared_images:
                first_error = deferred_errors[0] if deferred_errors else None
                if first_error:
                    raise ImageProcessingError(first_error["category"], first_error["message"])
                raise ImageProcessingError("upstream_no_image", "上游无图：未能生成任何可交付图像")

            file_messages = [self._create_blob_file_message(image) for image in prepared_images]
            if not file_messages:
                raise ImageProcessingError("file_wrap_failed", "文件封装失败：未能创建任何 Dify file")

            for file_message in file_messages:
                yield file_message

            yield self.create_json_message(
                _build_json_payload(
                    prepared_images,
                    reference_image,
                    image_size,
                    aspect_ratio,
                    aspect_ratio_source,
                    deferred_errors,
                )
            )
        except ImageProcessingError as exc:
            raise ToolError(exc.category, str(exc)) from exc
        except httpx.TimeoutException as exc:
            raise ToolError(
                "timeout",
                "API request timeout. The Tu-Zi image edit request exceeded the timeout window. "
                "Please try again, or increase OASISINTWRITE_IMAGE_EDITOR_READ_TIMEOUT_SECONDS.",
            ) from exc
        except httpx.HTTPStatusError as exc:
            message = _extract_http_error_message(exc)
            category = _categorize_http_error(exc.response.status_code, message)
            if category == "authorization_error":
                raise ToolError(
                    category,
                    "API authorization failed. Please check the configured API Key.",
                ) from exc
            raise ToolError(category, f"API error: {message}") from exc
        except HTTPX_REQUEST_ERROR as exc:
            raise ToolError(
                "connection_error",
                f"Network error: {_sanitize_upstream_error_message(str(exc))}",
            ) from exc


__all__ = [
    "OasisIntWriteImageEditor",
    "ImageCandidate",
    "ImageProcessingError",
    "PreparedImage",
    "PreparedReferenceImage",
    "ToolError",
    "build_image_edit_payload",
    "extract_image_candidates",
    "infer_supported_aspect_ratio",
    "materialize_image_candidate",
    "parse_prompt_directives",
    "parse_prompt_and_image_size",
    "prepare_reference_image",
]
