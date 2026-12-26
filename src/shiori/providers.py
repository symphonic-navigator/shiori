"""Embedding providers. Addresses come from here or from the user's own configuration, never from a repository."""

from __future__ import annotations

import hashlib
import os
import re
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from .errors import ProviderError, ShioriError
from .models import Model

if TYPE_CHECKING:
    import numpy as np

BACKOFF = 1.0  # seconds before the first retry, doubled for each further one
MAX_WAIT = 30.0


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    key_env: str
    models: dict[str, str] = field(hash=False)
    builtin: bool = False

    @property
    def identity(self) -> str:
        """The name under which a verified provider is recorded.

        Two people may give the same name to different servers, so it includes a fingerprint of the address.
        """
        if self.builtin:
            return self.name
        settings = "\n".join([self.url, *(f"{k}={v}" for k, v in sorted(self.models.items()))])
        return f"{self.name}#{hashlib.sha256(settings.encode()).hexdigest()[:12]}"


BUILTIN = {
    p.name: p
    for p in [
        Provider(
            "tensorx",
            "https://api.tensorx.ai/v1/embeddings",
            "TENSORX_API_KEY",
            {"qwen3-embedding-8b": "qwen/qwen3-embedding-8b"},
            builtin=True,
        ),
        Provider(
            "nanogpt",
            "https://api.nano-gpt.com/api/v1/embeddings",
            "NANOGPT_API_KEY",
            {"qwen3-embedding-8b": "qwen/qwen3-embedding-8b"},
            builtin=True,
        ),
    ]
}


def user_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "shiori" / "config.toml"


def _user_config() -> tuple[str | None, dict[str, Provider]]:
    path = user_config_path()
    if not path.is_file():
        return None, {}

    def fail(message: str) -> ShioriError:
        return ShioriError(f"{path}: {message}", "Correct your own configuration. The README shows an example.")

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise fail(f"not valid TOML: {e}") from None
    if unknown := data.keys() - {"provider", "providers"}:
        raise fail(f"unknown key `{min(unknown)}`. Known: provider, providers.")
    providers: dict[str, Provider] = {}
    tables = data.get("providers", {})
    if not isinstance(tables, dict):
        raise fail("`providers` must hold tables such as [providers.mybox].")
    for name, table in tables.items():
        if name in BUILTIN or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise fail(f"[providers.{name}] needs a name of its own, of letters, digits, `-` and `_`.")
        if not isinstance(table, dict) or table.keys() - {"url", "key_env", "models"}:
            raise fail(f"[providers.{name}] may hold `url`, `key_env` and `models`.")
        url, key_env, models = table.get("url"), table.get("key_env", ""), table.get("models", {})
        if not isinstance(url, str) or not isinstance(key_env, str) or not isinstance(models, dict):
            raise fail(f"[providers.{name}] needs `url` and optionally `key_env`, both texts, and a table `models`.")
        parts = urlsplit(url)
        if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise fail(f"the url of [providers.{name}] must begin with https://, except on localhost.")
        providers[name] = Provider(name, url, key_env, {str(k): str(v) for k, v in models.items()})
    chosen = data.get("provider")
    if chosen is not None and not isinstance(chosen, str):
        raise fail("`provider` must be a name.")
    return chosen, providers


@dataclass(frozen=True)
class Access:
    """The chosen provider and how to authenticate."""

    provider: Provider
    key: str | None
    how: str  # for humans; never the key itself


def resolve() -> Access:
    auth = os.environ.get("SHIORI_AUTH", "")
    if auth not in ("", "proxy"):
        raise ShioriError(f"SHIORI_AUTH={auth} is unknown.", "Set it to `proxy`, or remove it to send your own key.")
    chosen, own = _user_config()
    known = {**BUILTIN, **own}
    name = os.environ.get("SHIORI_PROVIDER") or chosen
    if name and name not in known:
        raise ShioriError(
            f"The provider `{name}` is unknown.",
            f"Choose one of {', '.join(known)}, or describe your own in {user_config_path()}.",
        )
    if auth == "proxy":
        if not name:
            raise ProviderError(
                "SHIORI_AUTH=proxy is set, but no provider: without a key, nothing shows which one to use.",
                f"Set SHIORI_PROVIDER to one of {', '.join(known)}.",
            )
        return Access(known[name], None, "key added by the proxy (SHIORI_AUTH=proxy)")
    if not name:
        name = next((n for n, p in BUILTIN.items() if os.environ.get(p.key_env)), None)
        if not name:
            keys = " or ".join(p.key_env for p in BUILTIN.values())
            raise ProviderError(
                "No embedding provider is set up.",
                f"Set {keys}. In a cloud environment with network secrets, "
                "set SHIORI_AUTH=proxy and SHIORI_PROVIDER instead.",
            )
    provider = known[name]
    if not provider.key_env:
        return Access(provider, None, "no key needed")
    key = os.environ.get(provider.key_env)
    if not key:
        raise ProviderError(
            f"The provider {name} needs a key, but {provider.key_env} is not set.",
            f"Set {provider.key_env}, or SHIORI_AUTH=proxy where a proxy adds the key.",
        )
    return Access(provider, key, f"key from {provider.key_env}")


class _Refused(ProviderError):
    """The provider doesn't accept this request; asking again won't help."""


class Client:
    """Talks to one provider. `patient` for sync; a search rather falls back to words soon."""

    def __init__(self, model: Model, *, patient: bool = True):
        import httpx

        self.access = resolve()
        self.provider = self.access.provider
        self.model = model
        self.model_name = self.provider.models.get(model.id, model.id)
        self._attempts = 4 if patient else 2
        headers = {"Authorization": f"Bearer {self.access.key}"} if self.access.key else {}
        # NanoGPT was measured to take up to 35 seconds for a batch.
        self._http = httpx.Client(headers=headers, timeout=httpx.Timeout(120 if patient else 45, connect=10))

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def embed(self, texts: list[str]) -> np.ndarray:
        """The full vectors, one row per text. Names the text when the provider refuses a single one."""
        try:
            return self._request(texts)
        except _Refused:
            if len(texts) == 1:
                raise
            self._request(["probe"])  # fails as well: it isn't about a text
        for text in texts:
            try:
                self._request([text])
            except _Refused as e:
                raise ProviderError(
                    f"{e} The text begins: {text[:80]!r}", "Let its chunker make smaller or cleaner chunks."
                ) from None
        raise ProviderError(
            f"{self.provider.name} refuses {len(texts)} texts together, but accepts each alone.",
            "Try again, or use another provider.",
        )

    def _request(self, texts: list[str]) -> np.ndarray:
        import httpx

        body = {"model": self.model_name, "input": texts, "encoding_format": "float"}
        problem = ""
        for attempt in range(self._attempts):
            wait = BACKOFF * 2**attempt
            try:
                response = self._http.post(self.provider.url, json=body)
            except httpx.TransportError as e:
                problem = f"{type(e).__name__}: {e}"
            else:
                if response.status_code == 200:
                    return self._vectors(response, len(texts))
                problem = f"status {response.status_code}, {self._reason(response)}"
                if response.status_code != 429 and response.status_code < 500:
                    raise self._refusal(response.status_code, problem)
                after = response.headers.get("Retry-After", "")
                if after.isdigit():
                    wait = min(float(after), MAX_WAIT)
            if attempt + 1 < self._attempts:
                time.sleep(wait)
        raise ProviderError(
            f"The provider {self.provider.name} ({self.provider.url}) didn't answer: {self._clean(problem)}",
            "Check the network with `shiori doctor` and try again, or set SHIORI_PROVIDER to another provider.",
        )

    def _refusal(self, status: int, problem: str) -> ProviderError:
        message = f"The provider {self.provider.name} refused: {self._clean(problem)}."
        if status in (401, 403, 407):
            return ProviderError(message, f"Check your access: {self.access.how}.")
        if status == 404:
            return ProviderError(message, f"Does it offer the model {self.model_name}? See `shiori doctor`.")
        return _Refused(message, "Check the request with `shiori doctor`.")

    def _reason(self, response: Any) -> str:
        try:
            error = response.json()["error"]
            text = error["message"] if isinstance(error, dict) else error
        except (ValueError, KeyError, TypeError):
            text = response.text
        return " ".join(str(text).split())[:300]

    def _clean(self, text: str) -> str:
        return text.replace(self.access.key, "***") if self.access.key else text

    def _vectors(self, response: Any, count: int) -> np.ndarray:
        import numpy as np

        try:
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            rows = np.array([d["embedding"] for d in data], dtype=np.float32)
        except (ValueError, KeyError, TypeError) as e:
            raise ProviderError(
                f"The provider {self.provider.name} sent an answer that isn't a list of vectors ({e!r}).",
                "Does its address end in /embeddings? See `shiori doctor`.",
            ) from None
        if rows.shape != (count, self.model.dimensions) or not np.isfinite(rows).all():
            length = rows.shape[1] if rows.ndim == 2 else 0
            raise ProviderError(
                f"The provider {self.provider.name} sent {len(rows)} vectors of {length} values for {count} texts; "
                f"{self.model.id} has {self.model.dimensions}. So this is another model, or a shortened one.",
                "Correct the model name in your own configuration, or use another provider.",
            )
        return rows
