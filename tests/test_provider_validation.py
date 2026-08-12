"""Provider validation tests for OasisIntWrite image editor."""

import pytest

from provider.oasisintwrite_image_editor_provider import (
    OasisIntWriteImageEditorProvider,
    ToolProviderCredentialValidationError,
)


def test_provider_requires_api_key():
    provider = OasisIntWriteImageEditorProvider()

    with pytest.raises(ToolProviderCredentialValidationError, match="API Key is required"):
        provider._validate_credentials({})


def test_provider_rejects_non_sk_key():
    provider = OasisIntWriteImageEditorProvider()

    with pytest.raises(ToolProviderCredentialValidationError, match="start with 'sk-'"):
        provider._validate_credentials({"openrouter_api_key": "bad-key"})


def test_provider_accepts_sk_key_and_api_key_alias():
    provider = OasisIntWriteImageEditorProvider()

    provider._validate_credentials({"openrouter_api_key": "sk-test"})
    provider._validate_credentials({"api_key": "sk-test"})
