"""Async aiohttp client for the HomeTasker API."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
import json
from typing import Any
import urllib.parse

import aiohttp

from .const import BASE_URL, DEFAULT_FIREBASE_AUTH_DOMAIN, DEFAULT_LANGUAGE
from .helpers import extract_items_list

_FIREBASE_CONFIG_CACHE: dict[str, dict[str, Any]] = {}
_GOOGLE_OAUTH_CACHE: dict[tuple[str, str], dict[str, str]] = {}


class HomeTaskerError(Exception):
    """Base exception for HomeTasker API errors."""

    def __init__(self, status: int | None, body: str, url: str = "") -> None:
        self.status = status
        self.body = body
        self.url = url
        message = f"HTTP {status} from {url}: {body}" if status is not None and url else body
        super().__init__(message)


class HomeTaskerAuthError(HomeTaskerError):
    """Raised when authentication or token refresh fails."""


class HomeTaskerConnectionError(HomeTaskerError):
    """Raised on network or timeout errors."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _drop_none(mapping: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mapping.items() if v is not None}


def _normalize_auth_domain(domain: str) -> str:
    cleaned = domain.strip()
    if "://" in cleaned:
        cleaned = urllib.parse.urlparse(cleaned).netloc
    cleaned = cleaned.split("/", 1)[0].strip().rstrip("/")
    return cleaned or DEFAULT_FIREBASE_AUTH_DOMAIN


def extract_id_token_from_url(token_or_url: str) -> str:
    """Extract an OAuth id_token from a redirect URL (# or ?), or return a raw token."""
    raw = token_or_url.strip()
    if "://" not in raw and "id_token=" not in raw:
        return raw
    parsed = urllib.parse.urlparse(raw)
    for part in (parsed.fragment, parsed.query):
        if part:
            qs = urllib.parse.parse_qs(part)
            if "id_token" in qs and qs["id_token"]:
                return qs["id_token"][0]
    if "id_token=" in raw:
        qs = urllib.parse.parse_qs(raw.lstrip("#?"))
        if "id_token" in qs and qs["id_token"]:
            return qs["id_token"][0]
    return raw


async def _read_json_response(
    resp: aiohttp.ClientResponse,
    url: str,
) -> Any:
    raw = await resp.text()
    if resp.status >= 400:
        if resp.status in (401, 403):
            raise HomeTaskerAuthError(resp.status, raw or resp.reason or "Unauthorized", url)
        raise HomeTaskerError(resp.status, raw or resp.reason or "HTTP error", url)
    if not raw.strip():
        return {"status": resp.status}
    try:
        return json.loads(raw)
    except ValueError:
        return {"raw": raw}


async def async_fetch_firebase_config(
    session: aiohttp.ClientSession,
    auth_domain: str = DEFAULT_FIREBASE_AUTH_DOMAIN,
    *,
    timeout: int = 15,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Fetch public Firebase web config from https://<authDomain>/__/firebase/init.json."""
    domain = _normalize_auth_domain(auth_domain)
    if use_cache and domain in _FIREBASE_CONFIG_CACHE:
        return dict(_FIREBASE_CONFIG_CACHE[domain])

    url = f"https://{domain}/__/firebase/init.json"
    try:
        async with session.get(
            url,
            headers={"Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            data = await _read_json_response(resp, url)
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise HomeTaskerConnectionError(None, f"Network error fetching Firebase config: {exc}", url) from exc

    if (
        not isinstance(data, dict)
        or not isinstance(data.get("apiKey"), str)
        or not data["apiKey"]
        or not isinstance(data.get("authDomain"), str)
        or not data["authDomain"]
    ):
        raise HomeTaskerError(
            502, "Firebase init.json response missing required 'apiKey' or 'authDomain'.", url
        )

    if use_cache:
        _FIREBASE_CONFIG_CACHE[domain] = dict(data)
    return dict(data)


async def async_fetch_google_oauth_config(
    session: aiohttp.ClientSession,
    firebase_api_key: str | None = None,
    auth_domain: str | None = None,
    *,
    timeout: int = 15,
    use_cache: bool = True,
) -> dict[str, str]:
    """Discover Google OAuth client_id and redirect_uri via Firebase accounts:createAuthUri."""
    api_key = firebase_api_key
    resolved_domain = auth_domain
    if not api_key or not resolved_domain:
        cfg = await async_fetch_firebase_config(
            session,
            auth_domain=resolved_domain or DEFAULT_FIREBASE_AUTH_DOMAIN,
            timeout=timeout,
            use_cache=use_cache,
        )
        api_key = api_key or str(cfg["apiKey"])
        resolved_domain = resolved_domain or str(cfg["authDomain"])

    norm_domain = _normalize_auth_domain(resolved_domain)
    redirect_uri = f"https://{norm_domain}/__/auth/handler"
    cache_key = (api_key, redirect_uri)
    if use_cache and cache_key in _GOOGLE_OAUTH_CACHE:
        return dict(_GOOGLE_OAUTH_CACHE[cache_key])

    url = (
        "https://identitytoolkit.googleapis.com/v1/accounts:createAuthUri"
        f"?key={urllib.parse.quote(api_key, safe='')}"
    )
    try:
        async with session.post(
            url,
            json={"providerId": "google.com", "continueUri": redirect_uri},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            data = await _read_json_response(resp, url)
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise HomeTaskerConnectionError(
            None, f"Network error fetching Google OAuth config: {exc}", url
        ) from exc

    auth_uri = data.get("authUri") if isinstance(data, dict) else None
    if not isinstance(auth_uri, str) or not auth_uri:
        raise HomeTaskerError(502, "Firebase createAuthUri response missing 'authUri'.", url)

    qs = urllib.parse.parse_qs(urllib.parse.urlparse(auth_uri).query)
    client_id = qs.get("client_id", [None])[0]
    if not client_id:
        raise HomeTaskerError(502, "Firebase createAuthUri 'authUri' missing 'client_id'.", url)

    result = {
        "client_id": str(client_id),
        "redirect_uri": redirect_uri,
        "auth_uri": auth_uri,
    }
    if use_cache:
        _GOOGLE_OAUTH_CACHE[cache_key] = dict(result)
    return dict(result)


async def async_google_oauth_url(
    session: aiohttp.ClientSession,
    nonce: str,
    *,
    timeout: int = 15,
) -> str:
    """Build the browser Google OAuth URL for obtaining an id_token."""
    oauth_cfg = await async_fetch_google_oauth_config(session, timeout=timeout)
    params = urllib.parse.urlencode(
        {
            "client_id": oauth_cfg["client_id"],
            "redirect_uri": oauth_cfg["redirect_uri"],
            "response_type": "id_token",
            "scope": "openid email profile",
            "nonce": nonce,
        }
    )
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"


TokenUpdateCallback = Callable[[dict[str, str | None]], Awaitable[None]]


class HomeTaskerApiClient:
    """Async API client for HomeTasker and Firebase Identity Toolkit."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        token: str | None = None,
        refresh_token: str | None = None,
        firebase_refresh_token: str | None = None,
        base_url: str = BASE_URL,
        language: str = DEFAULT_LANGUAGE,
        timeout: int = 30,
        on_tokens_updated: TokenUpdateCallback | None = None,
    ) -> None:
        self._session = session
        self.token: str | None = token or None
        self.refresh_token: str | None = refresh_token or None
        self.firebase_refresh_token: str | None = firebase_refresh_token or None
        self.base_url = base_url.rstrip("/")
        self.language = language
        self.timeout = timeout
        self._on_tokens_updated = on_tokens_updated
        self._firebase_api_key: str | None = None
        self._refresh_lock = asyncio.Lock()

    async def _get_firebase_api_key(self) -> str:
        if not self._firebase_api_key:
            cfg = await async_fetch_firebase_config(self._session)
            self._firebase_api_key = str(cfg["apiKey"])
        return self._firebase_api_key

    async def _notify_tokens_updated(self) -> None:
        if self._on_tokens_updated is not None:
            await self._on_tokens_updated(
                {
                    "token": self.token,
                    "refresh_token": self.refresh_token,
                    "firebase_refresh_token": self.firebase_refresh_token,
                }
            )

    def _store_auth_response(self, resp: Any) -> None:
        if not isinstance(resp, dict):
            return
        if resp.get("token"):
            self.token = str(resp["token"])
        new_rt = resp.get("refresh_token") or resp.get("refreshToken")
        if new_rt:
            self.refresh_token = str(new_rt)

    def _build_headers(
        self,
        path: str,
        auth: bool,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Language": self.language,
        }
        skip_auth = path == "/auth" or path.startswith("/auth/refresh/")
        if auth and not skip_auth:
            if not self.token:
                raise HomeTaskerAuthError(401, "Missing HomeTasker access token.")
            headers["Authorization"] = f"Bearer {self.token}"
        if extra_headers:
            headers.update(extra_headers)
        return headers

    async def _http_json(
        self,
        method: str,
        url: str,
        *,
        body: Any = None,
        headers: dict[str, str] | None = None,
        data: bytes | str | None = None,
    ) -> Any:
        req_headers = dict(headers or {})
        kwargs: dict[str, Any] = {
            "headers": req_headers,
            "timeout": aiohttp.ClientTimeout(total=self.timeout),
        }
        if data is not None:
            kwargs["data"] = data
        elif body is not None:
            kwargs["json"] = body
            req_headers.setdefault("Content-Type", "application/json")

        try:
            async with self._session.request(method.upper(), url, **kwargs) as resp:
                return await _read_json_response(resp, url)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise HomeTaskerConnectionError(None, f"Network error: {exc}", url) from exc

    async def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
        auth: bool = True,
        retry_on_401: bool = True,
    ) -> Any:
        norm_path = path if path.startswith("/") else f"/{path}"
        if "/houses/0" in norm_path and (
            norm_path == "/houses/0" or norm_path.startswith("/houses/0/")
        ):
            raise HomeTaskerError(
                400, "Refusing request with invalid house_id=0 (/houses/0 guard).", norm_path
            )

        url = f"{self.base_url}{norm_path}"
        if query:
            filtered = _drop_none(query)
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        skip_auth = norm_path == "/auth" or norm_path.startswith("/auth/refresh/")
        if auth and not skip_auth and not self.token:
            await self.async_refresh_tokens()

        used_token = self.token
        req_headers = self._build_headers(norm_path, auth, headers)
        try:
            return await self._http_json(method, url, body=body, headers=req_headers)
        except HomeTaskerAuthError:
            if not (retry_on_401 and auth and not skip_auth):
                raise
            if not self.refresh_token and not self.firebase_refresh_token:
                raise
            await self.async_refresh_tokens(expected_stale_token=used_token)
            retry_headers = self._build_headers(norm_path, True, headers)
            return await self._http_json(method, url, body=body, headers=retry_headers)

    async def async_refresh_tokens(
        self, *, expected_stale_token: str | None = None
    ) -> dict[str, Any]:
        """Refresh HomeTasker backend JWT, falling back to Firebase refresh token."""
        async with self._refresh_lock:
            if (
                expected_stale_token is not None
                and self.token
                and self.token != expected_stale_token
            ):
                return {"token": self.token, "refresh_token": self.refresh_token}

            last_auth_error: HomeTaskerAuthError | None = None
            if self.refresh_token:
                encoded = urllib.parse.quote(self.refresh_token, safe="")
                try:
                    resp = await self._request(
                        "GET",
                        f"/auth/refresh/{encoded}",
                        auth=False,
                        retry_on_401=False,
                    )
                    self._store_auth_response(resp)
                    if not self.token:
                        raise HomeTaskerAuthError(
                            401, "HomeTasker refresh response did not contain a token."
                        )
                    await self._notify_tokens_updated()
                    return resp if isinstance(resp, dict) else {"token": self.token}
                except HomeTaskerAuthError as exc:
                    last_auth_error = exc

            if self.firebase_refresh_token:
                resp = await self._async_exchange_firebase_refresh_token(
                    self.firebase_refresh_token
                )
                return resp

            if last_auth_error is not None:
                raise last_auth_error
            raise HomeTaskerAuthError(401, "No refresh token available.")

    async def _async_exchange_firebase_refresh_token(
        self, firebase_refresh_token: str
    ) -> dict[str, Any]:
        api_key = await self._get_firebase_api_key()
        form_body = urllib.parse.urlencode(
            {"grant_type": "refresh_token", "refresh_token": firebase_refresh_token}
        )
        url = f"https://securetoken.googleapis.com/v1/token?key={urllib.parse.quote(api_key, safe='')}"
        fb = await self._http_json(
            "POST",
            url,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            data=form_body,
        )
        if not isinstance(fb, dict) or not fb.get("id_token"):
            raise HomeTaskerAuthError(401, "Failed to refresh Firebase ID token.")
        if fb.get("refresh_token"):
            self.firebase_refresh_token = str(fb["refresh_token"])
        return await self.async_exchange_firebase_token(str(fb["id_token"]))

    async def async_exchange_firebase_token(
        self, firebase_id_token: str, photo_url: str | None = None
    ) -> dict[str, Any]:
        """Exchange a Firebase idToken for a HomeTasker JWT pair via POST /auth."""
        resp = await self._request(
            "POST",
            "/auth",
            body={"idToken": firebase_id_token, "PhotoUrl": photo_url},
            auth=False,
            retry_on_401=False,
        )
        self._store_auth_response(resp)
        if not self.token:
            raise HomeTaskerAuthError(401, "HomeTasker /auth response missing access token.")
        await self._notify_tokens_updated()
        return resp if isinstance(resp, dict) else {"token": self.token}

    async def async_login_with_google_id_token(
        self, google_id_token_or_url: str, photo_url: str | None = None
    ) -> dict[str, Any]:
        """Authenticate using a Google OAuth ID token or full redirect URL."""
        raw_id_token = extract_id_token_from_url(google_id_token_or_url)
        if not raw_id_token:
            raise HomeTaskerAuthError(401, "No id_token found in redirect URL.")
        api_key = await self._get_firebase_api_key()
        url = (
            "https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp"
            f"?key={urllib.parse.quote(api_key, safe='')}"
        )
        fb = await self._http_json(
            "POST",
            url,
            body={
                "postBody": urllib.parse.urlencode(
                    {"providerId": "google.com", "id_token": raw_id_token}
                ),
                "requestUri": "http://localhost",
                "returnIdpCredential": True,
                "returnSecureToken": True,
            },
        )
        if not isinstance(fb, dict) or not fb.get("idToken"):
            raise HomeTaskerAuthError(401, "Firebase signInWithIdp failed to return idToken.")
        if fb.get("refreshToken"):
            self.firebase_refresh_token = str(fb["refreshToken"])
        return await self.async_exchange_firebase_token(
            str(fb["idToken"]), photo_url=photo_url or fb.get("photoUrl")
        )

    async def async_login_with_refresh_token(self, refresh_token: str) -> dict[str, Any]:
        """Validate and activate an existing HomeTasker refresh token."""
        cleaned = refresh_token.strip()
        if not cleaned:
            raise HomeTaskerAuthError(401, "Refresh token cannot be empty.")
        self.token = None
        self.refresh_token = cleaned
        return await self.async_refresh_tokens()

    # --- Profile & Houses ---

    async def async_get_profile(self) -> dict[str, Any]:
        """Fetch current user profile via GET /users/profile."""
        resp = await self._request("GET", "/users/profile")
        return resp if isinstance(resp, dict) else {}

    async def async_get_houses(self) -> list[dict[str, Any]]:
        """List houses via GET /houses."""
        resp = await self._request("GET", "/houses")
        return extract_items_list(resp, "houses")

    # --- Zones ---

    async def async_get_zones(self, house_id: int) -> list[dict[str, Any]]:
        """List zones in a house via GET /houses/{house_id}/zones."""
        resp = await self._request("GET", f"/houses/{house_id}/zones")
        return extract_items_list(resp, "zones")

    # --- Tasks ---

    async def async_get_tasks(
        self, house_id: int, *, executor_id: int | None = None
    ) -> list[dict[str, Any]]:
        """List tasks in a house via GET /houses/{house_id}/tasks."""
        resp = await self._request(
            "GET", f"/houses/{house_id}/tasks", query={"executor_id": executor_id}
        )
        return extract_items_list(resp, "tasks")

    async def async_complete_tasks(
        self,
        house_id: int,
        task_ids: list[int],
        completer_id: int,
        *,
        completion_date: str | None = None,
        zone_name: str = "UTC",
        completion_type: str | None = None,
        next_deadline: str | None = None,
    ) -> Any:
        """Complete tasks via POST /houses/{house_id}/tasks/complete."""
        body = _drop_none(
            {
                "task_ids": task_ids,
                "completion_date": completion_date or _utc_now_iso(),
                "completer_id": completer_id,
                "type": completion_type,
                "next_deadline": next_deadline,
            }
        )
        return await self._request(
            "POST",
            f"/houses/{house_id}/tasks/complete",
            body=body,
            headers={"zone_name": zone_name},
        )

    async def async_skip_task(self, house_id: int, task_id: int) -> Any:
        """Skip a task via POST /houses/{house_id}/tasks/{task_id}/skip."""
        return await self._request("POST", f"/houses/{house_id}/tasks/{task_id}/skip")

    async def async_uncomplete_task(
        self, house_id: int, task_id: int, log_id: int | str
    ) -> Any:
        """Undo task completion via POST /houses/{house_id}/tasks/{task_id}/uncomplete/{log_id}."""
        return await self._request(
            "POST", f"/houses/{house_id}/tasks/{task_id}/uncomplete/{log_id}"
        )

    # --- Members ---

    async def async_get_members(self, house_id: int) -> list[dict[str, Any]]:
        """List house members via GET /houses/{house_id}/users."""
        resp = await self._request("GET", f"/houses/{house_id}/users")
        return extract_items_list(resp, "users", "members")
