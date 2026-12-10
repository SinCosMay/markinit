"""Operator-only provider profiles and encrypted local credential storage."""

import asyncio
import os
import stat
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken
from pydantic import Field, SecretStr, ValidationError

try:
    import fcntl
except ImportError:  # Local persistence requires POSIX filesystem permissions and locks.
    fcntl = None

from .contracts import Contract
from .free_inference import FREE_MODELS, approved_project, free_only
from .provider import ProviderConfig

ProviderId = Literal["openai", "chatgpt", "anthropic", "gemini", "gemini-adc", "openrouter", "groq", "compatible"]
ModelRole = Literal["bull", "bear", "quant", "skeptic", "judge", "extraction", "verification", "explanation"]
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")
VAULT_LIMIT = 256_000
SELECTION_LIMIT = 16_000


class ModelChoice(Contract):
    provider: ProviderId
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{0,159}$")
    effort: Literal["minimal", "low", "medium", "high", "xhigh"] | None = None


class Selection(Contract):
    default: ModelChoice | None = None
    roles: dict[ModelRole, ModelChoice] = Field(default_factory=dict)


class KeyInput(Contract):
    api_key: SecretStr = Field(min_length=8, max_length=2048)


class TestInput(Contract):
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{0,159}$")
    effort: Literal["minimal", "low", "medium", "high", "xhigh"] | None = None


class ConnectionProbe(Contract):
    connected: bool


CATALOG = {
    "openai": ("OpenAI API", ("api_key",), "https://api.openai.com/v1",
               ("MARKINIT_OPENAI_API_KEY", "OPENAI_API_KEY")),
    "chatgpt": ("ChatGPT plan", ("oauth",), "https://api.openai.com/v1", ()),
    "anthropic": ("Anthropic Claude", ("api_key",), "https://api.anthropic.com/v1",
                  ("MARKINIT_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY")),
    "gemini": ("Google Gemini API", ("api_key",), "https://generativelanguage.googleapis.com/v1beta",
               ("MARKINIT_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "gemini-adc": ("Google Gemini account", ("application_default",),
                   "https://generativelanguage.googleapis.com/v1beta", ()),
    "groq": ("Groq", ("api_key",), "https://api.groq.com/openai/v1", ("MARKINIT_GROQ_API_KEY", "GROQ_API_KEY")),
    "openrouter": ("OpenRouter", ("api_key",), "https://openrouter.ai/api/v1",
                   ("MARKINIT_OPENROUTER_API_KEY", "OPENROUTER_API_KEY")),
    "compatible": ("OpenAI-compatible API", ("api_key",), "", ("MARKINIT_COMPATIBLE_API_KEY",)),
}


def _env_value(names):
    return next((value.strip() for name in names if (value := os.getenv(name, "")).strip()), "")


class StorageError(RuntimeError):
    pass


def _settings_directory(path: Path, *, create=False):
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise StorageError


def _open_private(path: Path, flags: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise StorageError
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_private(path: Path, limit: int) -> bytes | None:
    if fcntl is None:
        raise StorageError
    try:
        _settings_directory(path.parent)
        with os.fdopen(_open_private(path, os.O_RDONLY), "rb") as source:
            data = source.read(limit + 1)
    except FileNotFoundError:
        return None
    except OSError:
        raise StorageError from None
    if len(data) > limit:
        raise StorageError
    return data


@contextmanager
def _settings_lock(directory: Path):
    if fcntl is None:
        raise StorageError
    try:
        _settings_directory(directory, create=True)
        fd = _open_private(directory / "providers.lock", os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)
    except OSError:
        raise StorageError from None


def _write_private(path: Path, data: bytes):
    with NamedTemporaryFile(dir=path.parent, prefix=".markinit-", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)


class _Profile(Contract):
    keys: dict[ProviderId, str] = Field(default_factory=dict, repr=False)
    adc_disconnected: bool | None = None
    selection: Selection | None = None  # Older encrypted profiles included model assignments.


class LocalVault:
    """Keep local API credentials in memory or in an opt-in encrypted profile."""

    def __init__(self, path: Path, key: str, *, generate_key=False):
        self.path = path
        self.storage = "session"
        self._fernet = None
        self._session = _Profile()
        if key or generate_key:
            self.storage = "unavailable"
            with suppress(ValueError, StorageError):
                self._fernet = Fernet(key.encode() if key else self._local_key())

    def _local_key(self) -> bytes:
        path = self.path.with_suffix(".key")
        key = _read_private(path, 64)
        if key is not None:
            return key
        with _settings_lock(path.parent):
            key = _read_private(path, 64)
            if key is None:
                if _read_private(self.path, VAULT_LIMIT) is not None:
                    raise StorageError
                key = Fernet.generate_key()
                _write_private(path, key)
            return key

    def _load(self) -> _Profile:
        sealed = _read_private(self.path, VAULT_LIMIT)
        if sealed is None:
            return _Profile()
        try:
            return _Profile.model_validate_json(self._fernet.decrypt(sealed))
        except (InvalidToken, ValidationError):
            raise StorageError from None

    def read(self) -> _Profile:
        if self.storage == "session":
            return self._session
        if self._fernet is not None:
            try:
                profile = self._load()
            except StorageError:
                self.storage = "unavailable"
            else:
                self.storage = "encrypted"
                return profile
        return _Profile()

    @contextmanager
    def edit(self):
        if self.storage == "session":
            profile = self._session.model_copy(deep=True)
            yield profile
            self._session = profile
            return
        if self._fernet is None:
            raise StorageError
        with _settings_lock(self.path.parent):
            profile = self._load()
            yield profile
            data = profile.model_dump_json(exclude_none=True).encode()
            _write_private(self.path, self._fernet.encrypt(data))


class ProviderSettings:
    def __init__(self):
        self.public = os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1"
        self.editable = not self.public and os.getenv("MARKINIT_LOCAL_SETTINGS") == "1"
        self.local_url = os.getenv("MARKINIT_LOCAL_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
        self.vault = None
        self._selection_path = None
        self.chatgpt = None
        if self.editable:
            from .chatgpt_auth import ChatGPTAuth

            directory = os.getenv("MARKINIT_LOCAL_SETTINGS_DIR")
            server_path = Path(directory).expanduser() if directory else Path.home() / ".config" / "markinit"
            self._selection_path = server_path / "selection.json"
            self.vault = LocalVault(
                server_path / "providers.enc", os.getenv("MARKINIT_LOCAL_VAULT_KEY", ""),
                generate_key=os.getenv("MARKINIT_LOCAL_PERSIST_API_KEYS") == "1",
            )
            if legacy := self.vault.read().selection:
                with suppress(StorageError):
                    self._save_selection(legacy, migrate=True)
            self.chatgpt = ChatGPTAuth(
                server_path / "chatgpt.json",
                f"{self.local_url}/api/settings/oauth/chatgpt/callback",
            )
        self._model_cache: dict[str, list[dict]] = {}
        self._status: dict[str, str] = {}
        self._adc = None
        self._adc_lock = asyncio.Lock()

    def _endpoint(self, provider: str) -> str:
        if provider == "compatible":
            return _env_value(("MARKINIT_COMPATIBLE_BASE_URL",))
        if provider == "openai":
            names = ("MARKINIT_OPENAI_BASE_URL",) if self.public else ("MARKINIT_OPENAI_BASE_URL", "OPENAI_BASE_URL")
            return _env_value(names) or CATALOG[provider][2]
        return CATALOG[provider][2]

    def _key_names(self, provider: str):
        names = CATALOG[provider][3]
        return names[:1] if self.public else names

    def key(self, provider: str) -> str:
        if self.vault and (key := self.vault.read().keys.get(provider)):
            return key
        return _env_value(self._key_names(provider))

    def selection(self, legacy: Selection | None = None) -> Selection:
        if self._selection_path is not None:
            with suppress(StorageError, ValidationError):
                saved = _read_private(self._selection_path, SELECTION_LIMIT)
                if saved is not None:
                    return Selection.model_validate_json(saved)
                if legacy is not None:
                    return legacy
        default = None
        role_choices = {}
        provider = os.getenv("MARKINIT_DEFAULT_PROVIDER", "openai")
        env_model = "MARKINIT_" + provider.upper().replace("-", "_") + "_MODEL"
        model = _env_value((env_model, "OPENAI_MODEL") if provider == "openai" and not self.public else (env_model,))
        account_providers = {"chatgpt", "gemini-adc"} if self.public else set()
        if provider in CATALOG and provider not in account_providers and model:
            effort = os.getenv("MARKINIT_DEFAULT_REASONING_EFFORT", "").strip()
            default = ModelChoice(provider=provider, model=model, effort=effort if effort in EFFORTS else None)
        if free_only() and (not default or not (
                (profile := approved_project(provider, self.key(provider))) and model in profile.model_limits
        )):
            default = next((
                ModelChoice(provider=name, model=preferred)
                for name, models in FREE_MODELS.items()
                if (account := approved_project(name, self.key(name)))
                for preferred in models if preferred in account.model_limits
            ), None)
        for role in ModelRole.__args__:
            prefix = f"MARKINIT_{role.upper()}"
            role_provider = os.getenv(f"{prefix}_PROVIDER", provider)
            role_model = os.getenv(f"{prefix}_MODEL")
            if role_provider not in account_providers and role_model:
                role_choices[role] = ModelChoice(
                    provider=role_provider, model=role_model, effort=os.getenv(f"{prefix}_REASONING_EFFORT") or None,
                )
        return Selection(default=default, roles=role_choices)

    def _save_selection(self, selection: Selection, *, migrate=False):
        path = self._selection_path
        with _settings_lock(path.parent):
            existing = _read_private(path, SELECTION_LIMIT)
            if not migrate or existing is None:
                _write_private(path, selection.model_dump_json().encode())

    def update(self, selection: Selection):
        self._save_selection(selection)

    def store_key(self, provider: str, key: str):
        if "api_key" not in CATALOG[provider][1] or not self._endpoint(provider):
            raise ValueError("This connection does not accept an API key here.")
        if key != key.strip() or any(character.isspace() for character in key):
            raise ValueError("The key must be one nonempty line.")
        with self.vault.edit() as profile:
            profile.keys[provider] = key
        self._model_cache.pop(provider, None)
        self._status.pop(provider, None)

    async def disconnect(self, provider: str):
        if provider == "chatgpt" and self.chatgpt:
            await self.chatgpt.disconnect()
        elif provider == "gemini-adc":
            async with self._adc_lock:
                with self.vault.edit() as profile:
                    profile.adc_disconnected = True
                self._adc = None
        else:
            with self.vault.edit() as profile:
                profile.keys.pop(provider, None)
        self._model_cache.pop(provider, None)
        self._status.pop(provider, None)

    def enable_adc(self):
        if os.getenv("MARKINIT_GOOGLE_ADC") != "1":
            raise ValueError("Enable Google Application Default Credentials in the local server configuration.")
        with self.vault.edit() as profile:
            profile.adc_disconnected = False

    @staticmethod
    def _adc_enabled(profile: _Profile):
        return os.getenv("MARKINIT_GOOGLE_ADC") == "1" and profile.adc_disconnected is False

    async def _google_token(self) -> tuple[str, str]:
        if not self.vault:
            return "", ""
        async with self._adc_lock:
            if not self._adc_enabled(self.vault.read()):
                return "", ""

            def load():
                import google.auth
                from google.auth.transport.requests import Request

                quota = os.getenv("MARKINIT_GOOGLE_QUOTA_PROJECT")
                credentials = self._adc
                project = None
                if credentials is None:
                    credentials, project = google.auth.default(
                        scopes=["https://www.googleapis.com/auth/cloud-platform"],
                        quota_project_id=quota,
                    )
                if not credentials.valid:
                    credentials.refresh(Request())
                return credentials, quota or credentials.quota_project_id or project or ""

            try:
                async with asyncio.timeout(8):
                    self._adc, quota = await asyncio.to_thread(load)
                    return self._adc.token or "", quota
            except Exception:  # noqa: BLE001 - optional credential loading fails closed.
                return "", ""

    async def config(self, provider: ProviderId, model: str = "", effort: str | None = None) -> ProviderConfig | None:
        base = self._endpoint(provider)
        key = self.key(provider)
        quota = ""
        if provider == "chatgpt":
            key = await self.chatgpt.access_token() if self.chatgpt else ""
        elif provider == "gemini-adc":
            key, quota = await self._google_token()
        if not key or not base:
            return None
        defaults = ProviderConfig.for_connection(key, model, base, provider)
        if free_only():
            account = approved_project(provider, key)
            if not account or model not in account.model_limits:
                return None
            if provider == "groq" or model == "gemini-3.8-flash":
                effort = effort if effort in {"low", "medium", "high"} else "low"
            else:
                effort = effort if effort in {"low", "medium", "high"} else "minimal"
            return replace(defaults, reasoning_effort=effort, quota_project=account.account,
                           project_limits=account.account_limits, model_limits=account.model_limits[model])
        if provider == "gemini" and self.public:
            primary_project = os.getenv("MARKINIT_GEMINI_PROJECT", "").strip()
            secondary_project = os.getenv("MARKINIT_GEMINI_FALLBACK_PROJECT", "").strip()
            secondary_key = os.getenv("MARKINIT_GEMINI_FALLBACK_API_KEY", "").strip()

            def limits(prefix):
                values = tuple(os.getenv(f"{prefix}_{dimension}", "") for dimension in ("RPM", "TPM", "RPD"))
                if all(len(value) <= 8 and value.isascii() and value.isdecimal()
                       and 0 < int(value) <= 10_000_000 for value in values):
                    return tuple(map(int, values))
                return None

            primary_limits = limits("MARKINIT_GEMINI_PROJECT")
            secondary_limits = limits("MARKINIT_GEMINI_FALLBACK_PROJECT")
            fallback = None
            if (primary_project and secondary_project and secondary_project != primary_project
                    and primary_limits and secondary_limits and secondary_key and secondary_key != key):
                fallback = replace(defaults, api_key=secondary_key, reasoning_effort=effort,
                                   quota_project=secondary_project, project_limits=secondary_limits)
            return replace(defaults, reasoning_effort=effort, quota_project=primary_project or None,
                           project_limits=primary_limits if primary_project else None, fallback=fallback)
        return replace(
            defaults, api_key=key, model=model, base_url=base, provider=provider,
            reasoning_effort=effort, quota_project=quota or None,
            rate_key="local-chatgpt-profile" if provider == "chatgpt" else None,
        )

    async def debate_configs(self) -> dict[str, ProviderConfig | None]:
        legacy = self.vault.read().selection if self.vault else None
        selection = self.selection(legacy)
        choices = dict(selection.roles)
        if selection.default:
            choices["default"] = selection.default
        unique = list(dict.fromkeys((value.provider, value.model, value.effort) for value in choices.values()))
        resolved = await asyncio.gather(*(self.config(*item) for item in unique), return_exceptions=True)
        profiles = dict(zip(unique, resolved, strict=True))
        configurations = {}
        for role, value in choices.items():
            config = profiles[value.provider, value.model, value.effort]
            configurations[role] = config if isinstance(config, ProviderConfig) else None
        if free_only():
            alternatives = []
            for provider, models in FREE_MODELS.items():
                for model in models:
                    if candidate := await self.config(provider, model):
                        alternatives.append(candidate)
            if not configurations.get("default") and alternatives:
                configurations["default"] = alternatives[0]
            for role, base in configurations.items():
                if base is None:
                    continue
                next_profile = None
                for option in reversed(alternatives):
                    if (option.provider, option.model) != (base.provider, base.model):
                        next_profile = replace(option, fallback=next_profile)
                configurations[role] = replace(base, fallback=next_profile)
        return configurations

    def view(self, allow_local: bool = True) -> dict:
        local = allow_local and self.editable
        profile = self.vault.read() if local else _Profile()
        election = self.selection(profile.selection) if local or not self.editable else Selection()
        providers = []
        for provider, (label, methods, _, _) in CATALOG.items():
            status = self._status.get(provider) if local else None
            managed = bool(_env_value(self._key_names(provider)))
            connected = bool(profile.keys.get(provider)) or managed
            if provider == "chatgpt":
                summary = self.chatgpt.status() if local and self.chatgpt else {}
                connected = bool(summary.get("connected"))
                status = summary.get("status") if not connected or not status else status
            elif provider == "gemini-adc":
                connected = local and self._adc is not None and self._adc_enabled(profile)
            else:
                connected = connected and bool(self._endpoint(provider))
            if free_only():
                connected = bool(approved_project(provider, self.key(provider)))
            providers.append({
                "id": provider, "label": label,
                "auth_methods": methods if local else (),
                "connected": connected,
                "status": status or ("configured" if connected else "disconnected"),
                "managed": managed,
                "available": bool(self._endpoint(provider)),
                "models": self._model_cache.get(provider, []) if local else ([
                    {"id": model, "label": model, "reasoning_efforts": []}
                    for model in project.model_limits
                ] if free_only() and (project := approved_project(provider, self.key(provider))) else []),
                "reasoning_efforts": EFFORTS if provider in {"openai", "chatgpt", "openrouter", "compatible"}
                                     else ("low", "medium", "high"),
            })
        return {"editable": local, "providers": providers,
                "storage": self.vault.storage if local else "server",
                **election.model_dump(mode="json")}
