"""The vector space: vectors are comparable only within one model, length and document preparation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .config import Config
from .encoding import valid
from .errors import ShioriError, SpaceMismatch
from .files import SHIORI
from .store import FORMAT, dump, objects

if TYPE_CHECKING:
    from .providers import Client

FILE = f"{SHIORI}/space.json"
PREPARATION = "plain"  # documents are embedded without a prefix

# Short texts of different kinds. Changing them changes nothing for existing repositories.
PROBES = (
    "The barkeeper pours a beer for the tired hero.",
    "Eine verlorene Katze sitzt auf dem Dach der alten Mühle.",
    "def parse(line): return json.loads(line)",
)

# Lowest similarity of a probe that still counts as the same model. Measured on 26.12.2026:
# TensorX and NanoGPT agree to at least 0.9938, NanoGPT with itself to 0.9937, other models are near 0.
THRESHOLD = 0.98


@dataclass(frozen=True)
class Space:
    model: str
    dimensions: int
    preparation: str
    probes: tuple[tuple[str, str], ...]  # text, vector
    providers: tuple[str, ...]  # already verified

    def fits(self, config: Config) -> bool:
        return (self.model, self.dimensions, self.preparation) == (config.model.id, config.dimensions, PREPARATION)

    def with_provider(self, identity: str) -> Space:
        return replace(self, providers=tuple(sorted({*self.providers, identity})))

    def dump(self) -> bytes:
        return dump(
            {
                "format": FORMAT,
                "model": self.model,
                "dimensions": self.dimensions,
                "preparation": self.preparation,
                "probes": [{"text": t, "vector": v} for t, v in self.probes],
                "providers": list(self.providers),
            }
        )


def _parse(data: dict) -> Space | None:
    try:
        space = Space(
            data["model"],
            data["dimensions"],
            data["preparation"],
            tuple((p["text"], p["vector"]) for p in data["probes"]),
            tuple(sorted(str(p) for p in data["providers"])),
        )
    except (KeyError, TypeError):
        return None
    good = type(space.dimensions) is int and space.probes and all(valid(v, space.dimensions) for _, v in space.probes)
    return space if good else None


def read_space(config: Config) -> Space | None:
    """The recorded space. After a merge, our side with the providers of both."""
    try:
        raw = (config.dir / "space.json").read_bytes()
    except FileNotFoundError:
        return None
    found = [s for s in map(_parse, objects(raw, FILE)) if s]
    if not found:
        raise ShioriError(f"{FILE} is damaged.", "Restore it from Git, or run `shiori sync --rebuild`.")
    first = next((s for s in found if s.fits(config)), found[0])
    for other in found:
        if (other.model, other.dimensions, other.preparation) == (first.model, first.dimensions, first.preparation):
            for provider in other.providers:
                first = first.with_provider(provider)
    return first


def mismatch(space: Space, config: Config) -> str:
    return (
        f"The vectors belong to {space.model} with {space.dimensions} dimensions, "
        f"but .shiori/config.toml asks for {config.model.id} with {config.dimensions}."
    )


def require_fit(space: Space, config: Config) -> None:
    if not space.fits(config):
        raise ShioriError(
            mismatch(space, config), "Run `shiori sync --rebuild` to embed everything again, or restore the setting."
        )


def create(config: Config, client: Client) -> Space:
    from .vectors import encode, shorten

    vectors = encode(shorten(client.embed(list(PROBES)), config.dimensions))
    probes = tuple(zip(PROBES, vectors, strict=True))
    return Space(config.model.id, config.dimensions, PREPARATION, probes, (client.provider.identity,))


def similarity(space: Space, full_vectors) -> float:
    """The lowest similarity between the recorded probes and a provider's vectors for them."""
    from .vectors import decode, shorten

    recorded = shorten(decode([v for _, v in space.probes]), space.dimensions)
    return float((recorded * shorten(full_vectors, space.dimensions)).sum(axis=1).min())


def require_same_model(space: Space, full_vectors, provider: str) -> float:
    value = similarity(space, full_vectors)
    if not value >= THRESHOLD:
        raise SpaceMismatch(
            f"The model of the provider {provider} differs from the one that made the vectors here: "
            f"the probe texts agree only to {value:.3f}, needed are {THRESHOLD}.",
            f"Use another provider ({', '.join(space.providers)} worked), "
            f"or correct the model name of {provider} in your own configuration.",
        )
    return value
