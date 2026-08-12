"""Provider credential validation for oasisintwrite_image_editor."""

try:
    from dify_plugin import ToolProvider
    from dify_plugin.errors.tool import ToolProviderCredentialValidationError
except ModuleNotFoundError:  # pragma: no cover - local test fallback only

    class ToolProvider:
        """Local fallback for tests when dify_plugin is unavailable."""

    class ToolProviderCredentialValidationError(ValueError):
        """Local fallback for tests when dify_plugin is unavailable."""


class OasisIntWriteImageEditorProvider(ToolProvider):
    """Validate Tu-Zi-compatible credentials locally without network calls."""

    def _validate_credentials(self, credentials: dict) -> None:
        api_key = credentials.get("openrouter_api_key") or credentials.get("api_key")
        if not api_key:
            raise ToolProviderCredentialValidationError("API Key is required")

        if not isinstance(api_key, str) or not api_key.startswith("sk-"):
            raise ToolProviderCredentialValidationError(
                "Invalid API Key format. API Key should start with 'sk-'"
            )
