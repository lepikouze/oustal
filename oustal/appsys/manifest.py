"""The ``oustal-app.toml`` manifest: read and validated before anything of an app is imported.

Example::

    id = "hello"
    version = "1.1.0"
    core_api = ">=1.0,<2"
    name = { fr = "Bonjour", en = "Hello" }
    tagline = { fr = "App de démonstration", en = "Demo app" }
    icon = "hand"
    color = "#4F8A8B"
    entrypoint = "hello:APP"
"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, asdict
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

import oustal_sdk

FILENAME = "oustal-app.toml"
ID = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
ICON = re.compile(r"^[a-z0-9-]{1,40}$")
# Paths of the core under /apps/… and names that would shadow Python modules.
RESERVED = {"store", "static", "api", "edit", "order", "new", "core", "oustal", "oustal_sdk", "oustal_apps", "test", "tests",
            "sys", "os", "json", "re", "time", "site", "typing", "types", "string", "random", "math", "io", "abc",
            "admin", "account", "settings", "auth", "setup"}


class ManifestError(ValueError):
    """Carries a readable reason (English: shown to the administrator with the app id)."""


@dataclass
class Manifest:
    id: str
    version: str
    core_api: str
    name: dict
    entrypoint: str
    tagline: dict = field(default_factory=dict)
    description: dict = field(default_factory=dict)
    category: str = ""
    icon: str = "layout-grid"
    color: str = "#D97757"
    provides: list = field(default_factory=list)
    libraries: list = field(default_factory=list)      # import names the core image must provide (core API 1.4)

    @property
    def package(self) -> str:
        return self.entrypoint.split(":", 1)[0]

    @property
    def attribute(self) -> str:
        return self.entrypoint.split(":", 1)[1]

    def compatible(self, api_version: str = oustal_sdk.API_VERSION) -> bool:
        return Version(api_version) in SpecifierSet(self.core_api)

    def to_dict(self) -> dict:
        return asdict(self)


def _text(data, key, required=False):
    value = data.get(key, {} if not required else None)
    if value is None:
        raise ManifestError(f"missing field: {key}")
    if isinstance(value, str):
        value = {"fr": value, "en": value}
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise ManifestError(f"{key} must be a text or a table of texts per language")
    if required and not any(v.strip() for v in value.values()):
        raise ManifestError(f"{key} is empty")
    return {k: v[:200] for k, v in value.items()}


def parse(data: dict) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("the manifest is not a table")
    app_id = data.get("id")
    if not isinstance(app_id, str) or not ID.match(app_id) or app_id in RESERVED:
        raise ManifestError("id must be 2 to 31 lowercase letters, digits or _, starting with a letter, not reserved")
    version = data.get("version")
    if not isinstance(version, str) or not SEMVER.match(version):
        raise ManifestError("version must be a semantic version x.y.z")
    try:
        Version(version)
    except InvalidVersion as exc:
        raise ManifestError(f"bad version: {exc}")
    core_api = data.get("core_api")
    try:
        if not isinstance(core_api, str) or not core_api.strip():
            raise InvalidSpecifier(str(core_api))
        SpecifierSet(core_api)
    except InvalidSpecifier:
        raise ManifestError("core_api must be a version range such as \">=1.0,<2\"")
    entry = data.get("entrypoint", f"{app_id}:APP")
    if not isinstance(entry, str) or entry.count(":") != 1:
        raise ManifestError("entrypoint must look like \"<package>:APP\"")
    package, attribute = entry.split(":")
    if package != app_id or not attribute.isidentifier():
        raise ManifestError("the entry point package must be named like the app id")
    icon = data.get("icon", "layout-grid")
    color = data.get("color", "#D97757")
    if not isinstance(icon, str) or not ICON.match(icon):
        raise ManifestError("icon must be a Lucide icon name")
    if not isinstance(color, str) or not COLOR.match(color):
        raise ManifestError("color must look like #RRGGBB")
    provides = data.get("provides", [])
    if not isinstance(provides, list) or not all(isinstance(p, str) for p in provides):
        raise ManifestError("provides must be a list of names")
    libraries = data.get("libraries", [])
    if (not isinstance(libraries, list) or len(libraries) > 20
            or not all(isinstance(n, str) and re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$", n) for n in libraries)):
        raise ManifestError("libraries must be a list of Python import names")
    category = data.get("category", "")
    if not isinstance(category, str):
        raise ManifestError("category must be a text")
    return Manifest(id=app_id, version=version, core_api=core_api.strip(), name=_text(data, "name", True), entrypoint=entry,
                    tagline=_text(data, "tagline"), description=_text(data, "description"), category=category[:40],
                    icon=icon, color=color.upper(), provides=provides, libraries=libraries)


def load(folder) -> Manifest:
    path = Path(folder) / FILENAME
    if not path.is_file():
        raise ManifestError(f"{FILENAME} not found")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ManifestError(f"{FILENAME} is not valid TOML: {exc}")
    manifest = parse(data)
    if not (Path(folder) / manifest.package / "__init__.py").is_file():
        raise ManifestError(f"package {manifest.package}/ with an __init__.py is missing")
    return manifest
