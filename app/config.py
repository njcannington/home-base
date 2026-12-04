"""Reads models.toml and .env: which models exist, and which can be used now.

    catalog = load()                # models.toml, keys from the environment
    catalog.models                  # usable models, cheapest first
    catalog.get("haiku")            # one of them, or None
    catalog.next_after("haiku")     # the next one up, or None at the top

A model is usable only when its provider's key is set. Leaving a key out
of .env takes that provider's models out of routing entirely.
"""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # Ubuntu 22.04 ships Python 3.10
    import tomli as tomllib

HERE = Path(__file__).resolve().parent
MODELS_FILE = Path(os.environ.get("HOME_BASE_MODELS_FILE") or HERE / "models.toml")
ENV_FILE = HERE.parent / ".env"


class ConfigError(ValueError):
    pass


@dataclass
class ModelSpec:
    name: str        # what the router and the log call it
    provider: str    # anthropic | openrouter
    id: str          # the provider's model id
    use_for: str     # shown to the router
    price: str = ""
    images: bool = False  # reads photos (models.toml `images = true`)
    options: dict = field(default_factory=dict)  # provider-specific extras


@dataclass
class Catalog:
    models: list       # usable ModelSpecs, cheapest first
    providers: dict    # provider name -> its settings, with "api_key" filled in
    router: str = None   # None when the router model isn't usable
    rules: str = None
    fallback: str = None
    default: str = None
    skipped: list = field(default_factory=list)  # names left out for a missing key

    def get(self, name):
        return next((m for m in self.models if m.name == name), None)

    def names(self, images=False):
        """Usable model names, cheapest first. images=True: only those that
        read photos."""
        return [m.name for m in self.models if m.images or not images]

    def sees_images(self, name):
        model = self.get(name)
        return bool(model and model.images)

    def next_after(self, name, images=False):
        """The next model up from `name`. images=True skips any that can't
        read photos."""
        names = self.names()
        if name not in names:
            return None
        for later in names[names.index(name) + 1:]:
            if not images or self.sees_images(later):
                return later
        return None

    def for_images(self, name):
        """`name` if it reads photos, otherwise the first model up from it
        that does, otherwise the cheapest one that does (None if none can)."""
        if self.sees_images(name):
            return name
        return self.next_after(name, images=True) or next(iter(self.names(images=True)), None)


def load(path=MODELS_FILE, env=None):
    with open(path, "rb") as f:
        return from_dict(tomllib.load(f), os.environ if env is None else env)


def from_dict(data, env):
    providers = {}
    for name, settings in data.get("providers", {}).items():
        key = env.get(settings.get("key", ""), "").strip()
        if key:
            providers[name] = {**settings, "api_key": key}

    models, skipped, seen = [], [], set()
    for entry in data.get("models", []):
        spec = ModelSpec(
            name=entry["name"], provider=entry["provider"], id=entry["id"],
            use_for=entry.get("use_for", ""), price=entry.get("price", ""),
            images=bool(entry.get("images", False)),
            options={k: v for k, v in entry.items()
                     if k not in ("name", "provider", "id", "use_for", "price", "images")})
        if spec.name in seen:
            raise ConfigError(f"model {spec.name} is listed twice")
        seen.add(spec.name)
        if spec.provider in providers:
            models.append(spec)
        else:
            skipped.append(spec.name)
    if not models:
        keys = sorted({p.get("key") for p in data.get("providers", {}).values()})
        raise ConfigError("No model can be used: set at least one of "
                          f"{', '.join(keys)} in .env")

    catalog = Catalog(models=models, providers=providers, skipped=skipped)
    usable = set(catalog.names())

    def pick(role, otherwise):
        name = data.get(role)
        return name if name in usable else otherwise

    catalog.router = pick("router", None)
    catalog.rules = pick("rules", models[0].name)
    catalog.fallback = pick("fallback", models[-1].name)
    catalog.default = pick("default", models[-1].name)
    return catalog


def load_env(path=ENV_FILE):
    """Read KEY=value lines from .env into the environment, without
    overriding anything already set. The systemd service reads .env itself;
    this is for running by hand."""
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value:
            os.environ.setdefault(key, value)
