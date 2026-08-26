from __future__ import annotations

import json
import os
from importlib.metadata import entry_points
from typing import Protocol, cast

from fastapi import FastAPI

from rolloutplane_viz.source import DataSource


class VizPlugin(Protocol):
    source: DataSource

    def mount(self, app: FastAPI) -> None: ...


def load_plugin(name: str, config: dict[str, object] | None = None) -> VizPlugin:
    match = next(iter(entry_points(group="rolloutplane_viz.plugins", name=name)), None)
    if match is None:
        raise RuntimeError(
            f"RolloutPlane Viz plugin {name!r} is not installed. "
            "Install its separate distribution before selecting it."
        )
    factory = match.load()
    return cast(VizPlugin, factory(config or {}))


def plugin_from_environment() -> VizPlugin | None:
    name = os.environ.get("ROLLOUTPLANE_VIZ_PLUGIN")
    if not name:
        return None
    raw = os.environ.get("ROLLOUTPLANE_VIZ_PLUGIN_CONFIG", "{}")
    config = json.loads(raw)
    if not isinstance(config, dict):
        raise RuntimeError("ROLLOUTPLANE_VIZ_PLUGIN_CONFIG must be a JSON object")
    return load_plugin(name, config)
