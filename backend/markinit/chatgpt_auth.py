"""Local, public-client Sign in with ChatGPT for the ChatGPT plan provider."""

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime
from math import isfinite
from pathlib import Path
from time import time
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
import jwt
from pydantic import BaseModel, ConfigDict, Field, ValidationError

try:
    import fcntl
except ImportError:  # Local credential storage requires POSIX permissions and locks.
    fcntl = None


_ISSUER = "https://auth.openai.com"
_AUTHORIZE_URL = f"{_ISSUER}/api/accounts/authorize"
_TOKEN_URL = f"{_ISSUER}/api/accounts/oauth/token"
_DISCOVERY_URL = f"{_ISSUER}/.well-known/openid-configuration"
_JWKS_URL = f"{_ISSUER}/.well-known/jwks.json"
_RESOURCE = "https://api.openai.com/v1"
_DYNAMIC_CLIENT = "dynamic_agent_client"
_PLAN_SCOPES = {"chatgpt.tokens.use.direct", "resource.invoke"}
_REQUESTED_SCOPES = _PLAN_SCOPES | {"email", "offline_access", "openid", "profile"}
_TERMINAL_REFRESH_ERRORS = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
}
_ATTEMPT_TTL = 600
_REFRESH_TTL = 30 * 24 * 3600
_HTTP_TIMEOUT = 5
_MAX_BYTES = 128_000
_MAX_VAULT_BYTES = 3 * _MAX_BYTES
_STORAGE_ERROR = "ChatGPT credential storage is unavailable."
_REVOCATION_MESSAGE = (
    "Signed out locally. OpenAI session revocation could not be confirmed. "
    "You can disconnect Markinit in ChatGPT Settings."
)


class ChatGPTAuthError(ValueError):
    """An OAuth or storage failure with a message safe for the local UI."""


class _RequestFailed(ChatGPTAuthError):
    pass


class _Busy(ChatGPTAuthError):
    pass


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class _Attempt(_Record):
    state: str = Field(repr=False)
    nonce: str = Field(repr=False)
    verifier: str = Field(repr=False)
    client_id: str
    redirect_uri: str
    expires_at: float


class _Tokens(_Record):
    access_token: str | None = Field(repr=False)
    refresh_token: str | None = Field(repr=False)
    scopes: list[str]
    expires_at: float
    refresh_at: float
    refresh_expires_at: float

    @property
    def permits_inference(self) -> bool:
        return bool(self.access_token and _PLAN_SCOPES.issubset(self.scopes))


class _Account(_Record):
    client_id: str
    issuer: str = _ISSUER
    subject: str
    email: str | None = Field(default=None, repr=False)
    id_token: str | None = Field(default=None, repr=False)
    tokens: _Tokens | None = Field(default=None, repr=False)

    def clear_tokens(self) -> None:
        self.id_token = None
        self.tokens = None


class _Vault(_Record):
    host_id: str = Field(default_factory=lambda: uuid4().urn)
    callback_path: str | None = None
    account: _Account | None = None
    pending: _Attempt | None = Field(default=None, repr=False)
    retry_client_id: str | None = None
    revocation_unconfirmed: bool = False
    reauthorization_required: bool = False


def _json_object(body: bytes) -> dict:
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        raise ChatGPTAuthError("OpenAI returned invalid OAuth data.") from None
    if not isinstance(value, dict):
        raise ChatGPTAuthError("OpenAI returned invalid OAuth data.")
    return value


def _token_string(value: object) -> str | None:
    if isinstance(value, str) and value.isascii() and value.isprintable() and " " not in value and value:
        return value
    return None


def _refresh_timestamp(value: object) -> float:
    if type(value) in (int, float) and 0 <= value < 253402300800:
        return float(value)
    if isinstance(value, str):
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is not None:
                return date.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return 0


def _parse_tokens(data: dict, now: float, previous: _Tokens | None = None) -> _Tokens:
    scope = data.get("scope")
    if isinstance(scope, str):
        scopes = sorted(_REQUESTED_SCOPES.intersection(scope.split()))
    elif "scope" not in data:
        scopes = previous.scopes if previous else []
    else:
        raise ChatGPTAuthError("OpenAI returned invalid OAuth scopes.")
    access = _token_string(data.get("access_token"))
    refresh = _token_string(data.get("refresh_token"))
    expires_in = data.get("expires_in", 0)
    token_type = data.get("token_type", "")
    if (
        (access is None and (previous is not None or _PLAN_SCOPES.issubset(scopes)))
        or ((previous is not None or "offline_access" in scopes) and refresh is None)
        or (access is not None and (not isinstance(token_type, str) or token_type.lower() != "bearer"))
        or type(expires_in) is not int
        or not 0 <= expires_in <= 3600
        or (access is not None and expires_in == 0)
    ):
        raise ChatGPTAuthError("OpenAI returned an invalid OAuth token set.")
    refresh_at = now + expires_in - min(60, expires_in / 10)
    return _Tokens(
        access_token=access,
        refresh_token=refresh,
        scopes=scopes,
        expires_at=now + expires_in,
        refresh_at=max(refresh_at, _refresh_timestamp(data.get("earliest_refresh_at"))),
        refresh_expires_at=now + _REFRESH_TTL if refresh else 0,
    )


class ChatGPTAuth:
    """One local account connection. The caller owns loopback routes and browser navigation."""

    def __init__(
        self, path: Path, redirect_uri: str, *, transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not re.fullmatch(r"http://127\.0\.0\.1(?::[0-9]{1,5})?/[A-Za-z0-9._~/-]*", redirect_uri):
            raise ChatGPTAuthError("ChatGPT sign-in requires an HTTP callback on 127.0.0.1.")
        uri = urlsplit(redirect_uri)
        port = int(uri.netloc.partition(":")[2] or 80)
        if not 0 < port <= 65535 or any(part in {".", ".."} for part in uri.path.split("/")):
            raise ChatGPTAuthError("The ChatGPT callback URI is invalid.")
        self._path = path.absolute()
        self._callback_path = uri.path
        self._redirect_uri = redirect_uri
        self._transport = transport

    def _check_directory(self) -> None:
        if fcntl is None:
            raise ChatGPTAuthError(_STORAGE_ERROR)
        info = self._path.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ChatGPTAuthError(_STORAGE_ERROR)

    @staticmethod
    def _open_private(path: Path, flags: int) -> int:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise ChatGPTAuthError(_STORAGE_ERROR)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _read(self) -> _Vault:
        try:
            self._check_directory()
            fd = self._open_private(self._path, os.O_RDONLY)
            with os.fdopen(fd, "rb") as source:
                data = source.read(_MAX_VAULT_BYTES + 1)
            if len(data) > _MAX_VAULT_BYTES:
                raise ChatGPTAuthError(_STORAGE_ERROR)
            return _Vault.model_validate_json(data)
        except FileNotFoundError:
            return _Vault()
        except (OSError, ValidationError):
            raise ChatGPTAuthError(_STORAGE_ERROR) from None

    def _write(self, vault: _Vault) -> None:
        data = vault.model_dump_json().encode()
        if len(data) > _MAX_VAULT_BYTES:
            raise ChatGPTAuthError(_STORAGE_ERROR)
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=self._path.parent, delete=False) as file:
                temporary_path = Path(file.name)
                try:
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                    file.close()
                    temporary_path.replace(self._path)
                finally:
                    temporary_path.unlink(missing_ok=True)
        except OSError:
            raise ChatGPTAuthError(_STORAGE_ERROR) from None

    def _lock_fd(self, *, create: bool = False) -> int:
        try:
            if create:
                self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._check_directory()
            return self._open_private(self._path.with_suffix(self._path.suffix + ".lock"), os.O_CREAT | os.O_RDWR)
        except OSError:
            raise ChatGPTAuthError(_STORAGE_ERROR) from None

    @contextmanager
    def _start_lock(self):
        fd = self._lock_fd(create=True)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise _Busy("ChatGPT authentication is busy. Try again shortly.") from None
            yield
        finally:
            os.close(fd)

    @asynccontextmanager
    async def _session_lock(self):
        fd = self._lock_fd()
        try:
            try:
                async with asyncio.timeout(25):
                    while True:
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            await asyncio.sleep(0.025)
                        else:
                            break
            except TimeoutError:
                raise _Busy("ChatGPT authentication is busy. Try again shortly.") from None
            yield
        finally:
            os.close(fd)

    def start(self) -> str:
        """Open the returned authorization URL only in the user's browser."""
        with self._start_lock():
            vault = self._read()
            if vault.callback_path not in (None, self._callback_path):
                raise ChatGPTAuthError("The registered ChatGPT callback path must stay the same.")
            account = vault.account
            attempt = _Attempt(
                state=secrets.token_urlsafe(32), nonce=secrets.token_urlsafe(32),
                verifier=secrets.token_urlsafe(48), redirect_uri=self._redirect_uri,
                client_id=account.client_id if account else vault.retry_client_id or _DYNAMIC_CLIENT,
                expires_at=time() + _ATTEMPT_TTL,
            )
            vault.callback_path = self._callback_path
            vault.pending = attempt
            self._write(vault)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest())
        params = {
            "client_id": attempt.client_id, "ext_agent_host_id": vault.host_id,
            "response_type": "code", "redirect_uri": attempt.redirect_uri,
            "scope": " ".join(sorted(_REQUESTED_SCOPES)), "resource": _RESOURCE,
            "state": attempt.state, "nonce": attempt.nonce, "code_challenge_method": "S256",
            "code_challenge": challenge.decode().rstrip("="),
        }
        if attempt.client_id == _DYNAMIC_CLIENT:
            params["agent_name_hint"] = "Markinit"
        elif account:
            if account.id_token:
                params["id_token_hint"] = account.id_token
            if account.email:
                params["login_hint"] = account.email
            if account.tokens and not account.tokens.permits_inference:
                params["prompt"] = "consent"
        return f"{_AUTHORIZE_URL}?{urlencode(params)}"

    async def callback(
        self, code: str | None, state: str | None, client_id: str | None, error: str | None,
    ) -> None:
        if not state or len(state) != 43 or not state.isascii():
            raise ChatGPTAuthError("The ChatGPT sign-in state is invalid or expired.")
        async with self._session_lock():
            vault = self._read()
            attempt = vault.pending
            if (attempt is None or attempt.expires_at <= time()
                    or attempt.redirect_uri != self._redirect_uri
                    or not secrets.compare_digest(state, attempt.state)):
                raise ChatGPTAuthError("The ChatGPT sign-in state is invalid or expired.")
            vault.pending = None
            self._write(vault)
            if error is not None:
                if error == "access_denied":
                    raise ChatGPTAuthError("ChatGPT sign-in permission was declined.")
                raise ChatGPTAuthError("OpenAI did not complete ChatGPT sign-in.")
            if not _token_string(code) or len(code) > 8192:
                raise ChatGPTAuthError("OpenAI did not return an authorization code.")
            issued_id = attempt.client_id
            if issued_id == _DYNAMIC_CLIENT:
                if not _token_string(client_id) or client_id == _DYNAMIC_CLIENT or len(client_id) > 256:
                    raise ChatGPTAuthError("OpenAI did not return an issued ChatGPT client ID.")
                issued_id = client_id
            elif client_id is not None and client_id != issued_id:
                raise ChatGPTAuthError("The issued ChatGPT client ID did not match the saved registration.")
            status, body = await self._request("POST", _TOKEN_URL, {
                "grant_type": "authorization_code", "client_id": issued_id, "code": code,
                "code_verifier": attempt.verifier, "redirect_uri": attempt.redirect_uri,
                "resource": _RESOURCE,
            })
            received_at = time()
            if status != 200:
                if status == 400 and _json_object(body).get("error") == "invalid_grant":
                    vault.retry_client_id = issued_id
                    self._write(vault)
                    raise ChatGPTAuthError("The ChatGPT authorization code expired. Start a new sign-in.")
                raise ChatGPTAuthError("OpenAI did not exchange the ChatGPT authorization code.")
            data = _json_object(body)
            id_token = _token_string(data.get("id_token"))
            claims = await self._verify_identity(id_token, issued_id, attempt.nonce)
            if vault.account and (vault.account.client_id != issued_id or vault.account.subject != claims["sub"]):
                raise ChatGPTAuthError("The verified ChatGPT identity did not match the saved registration.")
            email = claims.get("email")
            if not isinstance(email, str) or len(email) > 320 or not email.isprintable():
                email = None
            vault.account = _Account(
                client_id=issued_id, subject=claims["sub"], email=email, id_token=id_token,
                tokens=_parse_tokens(data, received_at),
            )
            vault.retry_client_id = None
            vault.revocation_unconfirmed = False
            vault.reauthorization_required = False
            self._write(vault)

    def status(self) -> dict:
        """Report local connection state without protocol identifiers or secrets."""
        try:
            vault = self._read()
        except ChatGPTAuthError:
            return {"connected": False, "status": "storage_unavailable", "message": _STORAGE_ERROR}
        account = vault.account
        tokens = account.tokens if account else None
        now = time()
        connected = bool(tokens and tokens.permits_inference and (
            tokens.expires_at > now or tokens.refresh_expires_at > now
        ))
        status = {"connected": connected, "status": "disconnected"}
        if vault.revocation_unconfirmed:
            status.update(status="revocation_unconfirmed", message=_REVOCATION_MESSAGE)
        elif connected:
            status.update(status="connected")
        elif vault.reauthorization_required or (tokens and tokens.permits_inference):
            status.update(status="reauthorization_required")
        elif tokens:
            status.update(status="plan_disabled")
        if tokens and account.email:
            status["email"] = account.email
        return status

    async def access_token(self) -> str | None:
        """Return a usable bearer token, refreshing the selected registration if needed."""
        try:
            if not self._read().account:
                return None
            async with self._session_lock():
                vault = self._read()
                account = vault.account
                tokens = account.tokens if account else None
                if not tokens or not tokens.permits_inference:
                    return None
                now = time()
                if now >= tokens.refresh_at and now < tokens.refresh_expires_at:
                    tokens = await self._refresh(vault, account, tokens)
                if tokens and tokens.permits_inference and tokens.expires_at > time():
                    return tokens.access_token
        except ChatGPTAuthError:
            pass
        return None

    async def _refresh(self, vault: _Vault, account: _Account, tokens: _Tokens) -> _Tokens | None:
        try:
            status, body = await self._request("POST", _TOKEN_URL, {
                "grant_type": "refresh_token", "client_id": account.client_id,
                "refresh_token": tokens.refresh_token, "resource": _RESOURCE,
            })
        except _RequestFailed:
            return tokens
        if status >= 500 or status == 429:
            return tokens
        if status == 200:
            try:
                replacement = _parse_tokens(_json_object(body), time(), previous=tokens)
            except ChatGPTAuthError:
                # A successful response may already have spent the old refresh token.
                replacement = None
            if replacement is not None:
                account.tokens = replacement
                self._write(vault)
                return replacement
        else:
            error = _json_object(body).get("error")
            if isinstance(error, dict):
                error = error.get("code")
            if status not in {400, 401, 403} or not isinstance(error, str) or error not in _TERMINAL_REFRESH_ERRORS:
                raise ChatGPTAuthError("OpenAI could not refresh ChatGPT credentials.")
        account.clear_tokens()
        vault.reauthorization_required = True
        self._write(vault)
        return None

    async def disconnect(self) -> None:
        """Revoke the renewable session and retain its account registration."""
        current = self._read()
        if not current.account and not current.pending and not current.retry_client_id:
            return
        async with self._session_lock():
            vault = self._read()
            vault.pending = None
            vault.retry_client_id = None
            vault.reauthorization_required = False
            account = vault.account
            refresh = account.tokens.refresh_token if account and account.tokens else None
            try:
                if refresh:
                    vault.revocation_unconfirmed = True
                    vault.revocation_unconfirmed = not await self._revoke(account.client_id, refresh)
            finally:
                if account:
                    account.clear_tokens()
                self._write(vault)

    async def _revoke(self, client_id: str, refresh: str) -> bool:
        endpoint = None
        for attempt in range(2):
            if attempt:
                await asyncio.sleep(0.2)
            try:
                if endpoint is None:
                    status, body = await self._request("GET", _DISCOVERY_URL)
                    if status >= 500:
                        continue
                    if status != 200:
                        return False
                    discovery = _json_object(body)
                    endpoint = discovery.get("revocation_endpoint")
                    if (discovery.get("issuer") != _ISSUER or not isinstance(endpoint, str)
                            or not re.fullmatch(re.escape(_ISSUER) + r"/[A-Za-z0-9_/-]+", endpoint)):
                        return False
                status, body = await self._request("POST", endpoint, {
                    "token": refresh, "token_type_hint": "refresh_token", "client_id": client_id,
                })
                if status < 500:
                    return status == 200 and not body
            except _RequestFailed:
                continue
            except ChatGPTAuthError:
                return False
        return False

    async def _verify_identity(self, token: str | None, client_id: str, nonce: str) -> dict:
        try:
            if token is None:
                raise jwt.InvalidTokenError()
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not _token_string(kid):
                raise jwt.InvalidTokenError()
            status, body = await self._request("GET", _JWKS_URL)
            if status != 200:
                raise ChatGPTAuthError("OpenAI's ChatGPT signing keys are unavailable.")
            keys = _json_object(body).get("keys")
            if not isinstance(keys, list):
                raise jwt.InvalidTokenError()
            matches = [key for key in keys if isinstance(key, dict) and key.get("kid") == kid]
            if len(matches) != 1:
                raise jwt.InvalidTokenError()
            key = matches[0]
            if key.get("kty") != "RSA" or key.get("alg", "RS256") != "RS256" or key.get("use", "sig") != "sig":
                raise jwt.InvalidTokenError()
            if "key_ops" in key and (not isinstance(key["key_ops"], list) or "verify" not in key["key_ops"]):
                raise jwt.InvalidTokenError()
            public_key = jwt.PyJWK.from_dict(key, algorithm="RS256").key
            if public_key.key_size < 2048:
                raise jwt.InvalidTokenError()
            claims = jwt.decode(
                token, public_key, algorithms=["RS256"], issuer=_ISSUER, audience=client_id,
                options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
            )
            for name in ("exp", "iat", "nbf"):
                if name in claims and (type(claims[name]) not in (int, float) or not isfinite(claims[name])):
                    raise jwt.InvalidTokenError()
            if (not _token_string(claims["nonce"]) or not secrets.compare_digest(claims["nonce"], nonce)
                    or not claims["sub"].strip()):
                raise jwt.InvalidTokenError()
            multiple_audiences = isinstance(claims["aud"], list) and len(claims["aud"]) > 1
            if ("azp" in claims or multiple_audiences) and claims.get("azp") != client_id:
                raise jwt.InvalidTokenError()
            return claims
        except ChatGPTAuthError:
            raise
        except (jwt.PyJWTError, TypeError, ValueError, OverflowError, RecursionError):
            raise ChatGPTAuthError("The OpenAI ChatGPT ID token could not be verified.") from None

    async def _request(self, method: str, url: str, form: dict | None = None) -> tuple[int, bytes]:
        try:
            async with asyncio.timeout(_HTTP_TIMEOUT), httpx.AsyncClient(
                transport=self._transport, timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False,
            ) as client:
                async with client.stream(method, url, data=form, headers={
                    "Accept": "application/json", "Accept-Encoding": "identity",
                }) as response:
                    if response.status_code >= 500:
                        return response.status_code, b""
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ChatGPTAuthError("OpenAI returned an unsupported OAuth response encoding.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > _MAX_BYTES:
                            raise ChatGPTAuthError("OpenAI returned an oversized OAuth response.")
                        body.extend(chunk)
                    return response.status_code, bytes(body)
        except (httpx.HTTPError, TimeoutError):
            raise _RequestFailed("OpenAI's ChatGPT OAuth service could not be reached.") from None
