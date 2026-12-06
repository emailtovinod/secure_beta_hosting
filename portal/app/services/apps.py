"""App registry: loads deploy/apps.yml, mirrors it into the DB, resolves hosts and entitlements."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from ..db import Database, utcnow

SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,28}[a-z0-9])?$")
RESERVED = {"beta", "admin", "www", "mail", "api", "portal", "auth", "login", "static", "cdn", "ns1", "ns2", "mx"}
ACCESS_MODES = {"approved", "per_app", "admin"}


class AppsConfigError(ValueError):
    pass


@dataclass
class AppSpec:
    slug: str
    name: str
    image: str
    port: int
    access: str = "approved"
    description: str = ""
    health: str = ""
    env_file: str = ""
    environment: dict = field(default_factory=dict)
    volumes: list[str] = field(default_factory=list)
    command: list[str] | str | None = None
    user: str = ""
    read_only: bool = True
    memory: str = "512m"
    cpus: str = "1.0"
    enabled: bool = True


def parse_apps(data: dict) -> list[AppSpec]:
    if not isinstance(data, dict) or "apps" not in data or not isinstance(data["apps"], list):
        raise AppsConfigError("apps.yml must contain a top-level 'apps:' list")
    out: list[AppSpec] = []
    seen: set[str] = set()
    for i, raw in enumerate(data["apps"]):
        if not isinstance(raw, dict):
            raise AppsConfigError(f"apps[{i}] must be a mapping")
        for key in ("slug", "name", "image", "port"):
            if key not in raw:
                raise AppsConfigError(f"apps[{i}] is missing required field '{key}'")
        slug = str(raw["slug"]).strip().lower()
        if not SLUG_RE.match(slug):
            raise AppsConfigError(f"apps[{i}].slug '{slug}' must match {SLUG_RE.pattern}")
        if slug in RESERVED:
            raise AppsConfigError(f"apps[{i}].slug '{slug}' is reserved")
        if slug in seen:
            raise AppsConfigError(f"duplicate slug '{slug}'")
        seen.add(slug)
        try:
            port = int(raw["port"])
        except (TypeError, ValueError):
            raise AppsConfigError(f"apps[{i}].port must be an integer")
        if not 1 <= port <= 65535:
            raise AppsConfigError(f"apps[{i}].port out of range")
        access = str(raw.get("access", "approved"))
        if access not in ACCESS_MODES:
            raise AppsConfigError(f"apps[{i}].access must be one of {sorted(ACCESS_MODES)}")
        volumes = raw.get("volumes") or []
        if not isinstance(volumes, list):
            raise AppsConfigError(f"apps[{i}].volumes must be a list")
        for v in volumes:
            if not isinstance(v, str) or ":" not in v:
                raise AppsConfigError(f"apps[{i}].volumes entries must look like 'name:/path'")
            name = v.split(":", 1)[0]
            if name.startswith(("/", ".", "~")):
                raise AppsConfigError(f"apps[{i}].volumes: bind mounts are not allowed; use a named volume ('{name}')")
        env = raw.get("environment") or {}
        if not isinstance(env, dict):
            raise AppsConfigError(f"apps[{i}].environment must be a mapping")
        out.append(AppSpec(
            slug=slug,
            name=str(raw["name"]).strip(),
            image=str(raw["image"]).strip(),
            port=port,
            access=access,
            description=str(raw.get("description", "")).strip(),
            health=str(raw.get("health", "") or "").strip(),
            env_file=str(raw.get("env_file", "") or "").strip(),
            environment={str(k): str(v) for k, v in env.items()},
            volumes=[str(v) for v in volumes],
            command=raw.get("command"),
            user=str(raw.get("user", "") or ""),
            read_only=bool(raw.get("read_only", True)),
            memory=str(raw.get("memory", "512m")),
            cpus=str(raw.get("cpus", "1.0")),
            enabled=bool(raw.get("enabled", True)),
        ))
    return out


def load_apps(path: str) -> list[AppSpec]:
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return parse_apps(data)


def sync_apps(db: Database, specs: list[AppSpec]) -> None:
    """Upsert apps.yml into the apps table. Admin toggles (enabled) made in the UI are kept unless the
    file disables the app. Apps removed from the file are disabled, not deleted (history is kept)."""
    now = utcnow()
    with db.tx() as c:
        slugs = [s.slug for s in specs]
        for order, s in enumerate(specs):
            row = c.execute("SELECT enabled FROM apps WHERE slug=?", (s.slug,)).fetchone()
            enabled = int(s.enabled) if (row is None or not s.enabled) else row["enabled"]
            c.execute(
                """INSERT INTO apps(slug, name, description, access, enabled, sort_order, updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(slug) DO UPDATE SET name=excluded.name, description=excluded.description,
                   access=excluded.access, enabled=?, sort_order=excluded.sort_order, updated_at=excluded.updated_at""",
                (s.slug, s.name, s.description, s.access, enabled, order, now, enabled),
            )
        if slugs:
            placeholders = ",".join("?" * len(slugs))
            c.execute(f"UPDATE apps SET enabled=0, updated_at=? WHERE slug NOT IN ({placeholders})", (now, *slugs))
        else:
            c.execute("UPDATE apps SET enabled=0, updated_at=?", (now,))


def slug_from_host(host: str, base_domain: str) -> str | None:
    host = (host or "").split(":")[0].strip().lower()
    suffix = "." + base_domain.lower()
    if not host.endswith(suffix):
        return None
    label = host[: -len(suffix)]
    if not label or "." in label:
        return None
    return label


def list_enabled(db: Database) -> list:
    return db.q("SELECT * FROM apps WHERE enabled=1 ORDER BY sort_order, slug")


def get_app(db: Database, slug: str):
    return db.one("SELECT * FROM apps WHERE slug=?", (slug,))


def is_entitled(db: Database, user, app) -> bool:
    """Does this (approved) user get through to this app?"""
    if user is None or app is None or not app["enabled"]:
        return False
    if user["status"] != "approved":
        return False
    if user["is_admin"]:
        return True
    if app["access"] == "admin":
        return False
    if app["access"] == "approved":
        return True
    # per_app
    return db.one("SELECT 1 FROM app_grants WHERE user_id=? AND app_slug=?", (user["id"], app["slug"])) is not None


def entitled_apps(db: Database, user) -> list:
    return [a for a in list_enabled(db) if is_entitled(db, user, a)]
