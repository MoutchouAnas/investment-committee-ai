"""Runtime configuration loaded from the environment and an optional ``.env`` file.

Precedence (highest first): real process environment -> ``.env`` in the current working
directory -> built-in defaults. The ``.env`` file is parsed by a tiny, safe, dependency-free
parser: it never executes anything, never expands variables, never mutates ``os.environ``
and never logs values.

Mock mode is the default (``MOCK_LLM=true``): the deterministic heuristic engine runs fully
offline with no API key. To use a real model set ``MOCK_LLM=false`` **and** ``LLM_PROVIDER``.

Secrets are stored as :class:`pydantic.SecretStr` and masked in ``repr``/``str``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_serializer

__all__ = [
    "ConfigError",
    "LLMProvider",
    "Settings",
    "DEFAULT_MODELS",
    "DEFAULT_BASE_URLS",
    "API_KEY_ENV_VARS",
    "KNOWN_ENV_VARS",
    "parse_dotenv",
    "load_settings",
]


class ConfigError(ValueError):
    """Invalid or incomplete configuration. Messages never contain secret values."""


class LLMProvider(StrEnum):
    """Supported LLM back-ends."""

    MOCK = "mock"
    GEMINI = "gemini"
    GROQ = "groq"
    OPENROUTER = "openrouter"
    OPENAI_COMPAT = "openai_compat"


DEFAULT_MODELS: Final[Mapping[LLMProvider, str]] = {
    LLMProvider.MOCK: "mock-deterministic-v1",
    LLMProvider.GEMINI: "gemini-2.5-flash",
    LLMProvider.GROQ: "llama-3.3-70b-versatile",
    LLMProvider.OPENROUTER: "meta-llama/llama-3.3-70b-instruct:free",
    LLMProvider.OPENAI_COMPAT: "llama3.1",
}
"""Default model per provider (overridable with ``LLM_MODEL``)."""

DEFAULT_BASE_URLS: Final[Mapping[LLMProvider, str]] = {
    LLMProvider.GEMINI: "https://generativelanguage.googleapis.com/v1beta",
    LLMProvider.GROQ: "https://api.groq.com/openai/v1",
    LLMProvider.OPENROUTER: "https://openrouter.ai/api/v1",
    LLMProvider.OPENAI_COMPAT: "http://localhost:11434/v1",  # local Ollama
}
"""Default API base URL per provider (overridable with ``LLM_BASE_URL``)."""

API_KEY_ENV_VARS: Final[Mapping[LLMProvider, tuple[str, ...]]] = {
    LLMProvider.GEMINI: ("GEMINI_API_KEY", "LLM_API_KEY"),
    LLMProvider.GROQ: ("GROQ_API_KEY", "LLM_API_KEY"),
    LLMProvider.OPENROUTER: ("OPENROUTER_API_KEY", "LLM_API_KEY"),
    LLMProvider.OPENAI_COMPAT: ("LLM_API_KEY",),
}
"""Env vars consulted (in order) for each provider's API key."""

_SECRET_VARS: Final = frozenset(
    {"GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "LLM_API_KEY"}
)

KNOWN_ENV_VARS: Final = frozenset(
    {
        "MOCK_LLM",
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_BASE_URL",
        "LLM_TIMEOUT_S",
        "LLM_MAX_RETRIES",
        "LLM_TEMPERATURE",
        "IC_MAX_DOC_CHARS",
        "IC_DEBATE_ROUNDS",
        "IC_OUTPUT_DIR",
    }
    | _SECRET_VARS
)

_DOTENV_MAX_BYTES: Final = 64 * 1024
_KEY_RE: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TRUE: Final = frozenset({"1", "true", "yes", "on", "y"})
_FALSE: Final = frozenset({"0", "false", "no", "off", "n"})
_LOCAL_HOSTS: Final = ("localhost", "127.0.0.1", "[::1]", "host.docker.internal")
_PLACEHOLDER_RE: Final = re.compile(
    r"^(your[_-]?.*|changeme|change[_-]me|xxx+|<.*>|replace[_-]?me|todo|none|null)$", re.I
)


def _is_placeholder(value: str) -> bool:
    """True for template values such as ``YOUR_API_KEY_HERE`` (treated as unset)."""
    return bool(_PLACEHOLDER_RE.match(value.strip()))


# ---------------------------------------------------------------------------
# .env parsing
# ---------------------------------------------------------------------------


def parse_dotenv(text: str) -> dict[str, str]:
    """Parse ``.env`` content into a dict. Malformed lines are silently skipped.

    Supported syntax: ``KEY=value``, ``export KEY=value``, ``#`` comments, single/double
    quoted values (no escape processing, no variable expansion) and inline `` # comments``
    after unquoted values.
    """
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not _KEY_RE.match(key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        elif value[:1] in {"'", '"'}:
            continue  # unterminated quote: skip rather than guess
        else:
            comment_at = value.find(" #")
            if comment_at != -1:
                value = value[:comment_at].rstrip()
        result[key] = value
    return result


def _read_dotenv(path: Path) -> dict[str, str]:
    try:
        if not path.is_file() or path.stat().st_size > _DOTENV_MAX_BYTES:
            return {}
        return parse_dotenv(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


# ---------------------------------------------------------------------------
# Value coercion
# ---------------------------------------------------------------------------


def _parse_bool(name: str, raw: str) -> bool:
    token = raw.strip().lower()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    raise ConfigError(f"{name} must be a boolean (true/false)")


def _parse_number(name: str, raw: str, cast: type[int] | type[float]) -> int | float:
    try:
        return cast(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be a {cast.__name__}") from exc


def _parse_provider(raw: str) -> LLMProvider:
    token = raw.strip().lower().replace("-", "_")
    aliases = {"openai": "openai_compat", "ollama": "openai_compat", "google": "gemini"}
    token = aliases.get(token, token)
    try:
        return LLMProvider(token)
    except ValueError as exc:
        choices = ", ".join(p.value for p in LLMProvider)
        raise ConfigError(f"LLM_PROVIDER must be one of: {choices}") from exc


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class Settings(BaseModel):
    """Immutable, validated runtime settings.

    Build with :meth:`Settings.from_env` (or :func:`load_settings`). Direct construction is
    supported for tests.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    mock_llm: bool = True
    llm_provider: LLMProvider = LLMProvider.MOCK
    llm_model: str | None = Field(default=None, max_length=128)
    llm_base_url: str | None = Field(default=None, max_length=512)
    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    llm_api_key: SecretStr | None = None
    llm_timeout_s: float = Field(default=60.0, gt=0, le=600)
    llm_max_retries: int = Field(default=2, ge=0, le=10)
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    ic_max_doc_chars: int = Field(default=60_000, ge=1_000, le=2_000_000)
    ic_debate_rounds: int = Field(default=2, ge=0, le=5)
    ic_output_dir: Path = Path("outputs")

    # -- construction -------------------------------------------------------

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        dotenv_path: Path | None = Path(".env"),
    ) -> Settings:
        """Load settings from ``environ`` (default ``os.environ``) layered over ``.env``.

        Pass ``dotenv_path=None`` to disable ``.env`` loading (recommended in tests).
        Raises :class:`ConfigError` with the offending variable name (never its value).
        """
        env: dict[str, str] = {}
        if dotenv_path is not None:
            env.update(_read_dotenv(dotenv_path))
        source = os.environ if environ is None else environ
        env.update({k: v for k, v in source.items() if k in KNOWN_ENV_VARS})

        def get(name: str) -> str | None:
            value = env.get(name)
            if value is None or not value.strip():
                return None
            return value.strip()

        kwargs: dict[str, object] = {}
        if (raw := get("MOCK_LLM")) is not None:
            kwargs["mock_llm"] = _parse_bool("MOCK_LLM", raw)
        if (raw := get("LLM_PROVIDER")) is not None:
            kwargs["llm_provider"] = _parse_provider(raw)
        if (raw := get("LLM_MODEL")) is not None:
            kwargs["llm_model"] = raw
        if (raw := get("LLM_BASE_URL")) is not None:
            if not raw.startswith(("http://", "https://")):
                raise ConfigError("LLM_BASE_URL must start with http:// or https://")
            kwargs["llm_base_url"] = raw.rstrip("/")
        for name in sorted(_SECRET_VARS):
            if (raw := get(name)) is not None and not _is_placeholder(raw):
                kwargs[name.lower()] = SecretStr(raw)
        numeric: tuple[tuple[str, type[int] | type[float]], ...] = (
            ("LLM_TIMEOUT_S", float),
            ("LLM_MAX_RETRIES", int),
            ("LLM_TEMPERATURE", float),
            ("IC_MAX_DOC_CHARS", int),
            ("IC_DEBATE_ROUNDS", int),
        )
        for name, cast in numeric:
            if (raw := get(name)) is not None:
                kwargs[name.lower()] = _parse_number(name, raw, cast)
        if (raw := get("IC_OUTPUT_DIR")) is not None:
            kwargs["ic_output_dir"] = Path(raw)

        try:
            return cls.model_validate(kwargs)
        except ValidationError as exc:
            fields = sorted({str(err["loc"][0]).upper() for err in exc.errors() if err["loc"]})
            raise ConfigError(f"invalid configuration for: {', '.join(fields)}") from None

    # -- resolution ---------------------------------------------------------

    def resolved_provider(self) -> LLMProvider:
        """Effective provider: ``MOCK_LLM=true`` always wins and forces the mock engine."""
        if self.mock_llm:
            return LLMProvider.MOCK
        return self.llm_provider

    @property
    def is_mock(self) -> bool:
        """True when the deterministic offline engine will be used."""
        return self.resolved_provider() is LLMProvider.MOCK

    def resolved_model(self) -> str:
        """Model name for the effective provider (``LLM_MODEL`` or provider default)."""
        provider = self.resolved_provider()
        if provider is LLMProvider.MOCK:
            return DEFAULT_MODELS[LLMProvider.MOCK]
        return self.llm_model or DEFAULT_MODELS[provider]

    def resolved_base_url(self) -> str | None:
        """API base URL for the effective provider, or ``None`` in mock mode."""
        provider = self.resolved_provider()
        if provider is LLMProvider.MOCK:
            return None
        return self.llm_base_url or DEFAULT_BASE_URLS[provider]

    def api_key(self) -> str | None:
        """Plain API key for the effective provider (handle with care: never log it)."""
        provider = self.resolved_provider()
        if provider is LLMProvider.MOCK:
            return None
        for env_name in API_KEY_ENV_VARS[provider]:
            secret: SecretStr | None = getattr(self, env_name.lower())
            if secret is not None and secret.get_secret_value():
                return secret.get_secret_value()
        return None

    def is_local_endpoint(self) -> bool:
        """True if the resolved base URL points at the local machine (e.g. Ollama)."""
        url = self.resolved_base_url()
        if url is None:
            return False
        authority = re.sub(r"^https?://", "", url).split("/", 1)[0].lower()
        host = authority.rsplit("@", 1)[-1]
        return host.rsplit(":", 1)[0] in _LOCAL_HOSTS or host in _LOCAL_HOSTS

    @field_serializer("llm_base_url")
    def _serialize_base_url(self, value: str | None) -> str | None:
        if value is None:
            return None
        return re.sub(r"(https?://[^/\s:@\"'<>]+:)[^@\s/\"'<>]+(@)", r"\1**********\2", value)

    def validate_ready(self) -> None:
        """Raise :class:`ConfigError` if the effective provider cannot be used.

        Local OpenAI-compatible endpoints (Ollama) do not require an API key.
        """
        provider = self.resolved_provider()
        if provider is LLMProvider.MOCK:
            return
        if provider is LLMProvider.OPENAI_COMPAT and self.is_local_endpoint():
            return
        if self.api_key() is None:
            names = " or ".join(API_KEY_ENV_VARS[provider])
            raise ConfigError(
                f"provider '{provider.value}' requires {names} (or set MOCK_LLM=true)"
            )

    # -- safe representation -------------------------------------------------

    def _key_state(self, secret: SecretStr | None) -> str:
        return "set" if secret is not None and secret.get_secret_value() else "unset"

    def safe_summary(self) -> dict[str, str]:
        """Loggable view of the settings. Secrets appear only as ``set``/``unset``."""
        if self.resolved_base_url() is None:
            endpoint = "none"
        else:
            endpoint = "local" if self.is_local_endpoint() else "remote"
        return {
            "provider": self.resolved_provider().value,
            "model": self.resolved_model(),
            "mock": str(self.is_mock).lower(),
            "endpoint": endpoint,
            "gemini_api_key": self._key_state(self.gemini_api_key),
            "groq_api_key": self._key_state(self.groq_api_key),
            "openrouter_api_key": self._key_state(self.openrouter_api_key),
            "llm_api_key": self._key_state(self.llm_api_key),
            "timeout_s": f"{self.llm_timeout_s:g}",
            "max_retries": str(self.llm_max_retries),
            "temperature": f"{self.llm_temperature:g}",
            "max_doc_chars": str(self.ic_max_doc_chars),
            "debate_rounds": str(self.ic_debate_rounds),
        }

    def __repr__(self) -> str:
        inner = ", ".join(f"{k}={v!r}" for k, v in self.safe_summary().items())
        return f"Settings({inner})"

    def __str__(self) -> str:
        return self.__repr__()


def load_settings(dotenv_path: Path | None = Path(".env")) -> Settings:
    """Convenience wrapper around :meth:`Settings.from_env` using ``os.environ``."""
    return Settings.from_env(environ=None, dotenv_path=dotenv_path)
