from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from rolloutplane_viz_factorio.source import FactorioSource


class FactorioPlugin:
    def __init__(self, results_directory: str | Path, *, stale_after_seconds: float = 900) -> None:
        self.source = FactorioSource(results_directory, stale_after_seconds=stale_after_seconds)

    def mount(self, app: FastAPI) -> None:
        module = files("rolloutplane_viz_factorio").joinpath("static/workspace.js")

        @app.get("/api/v1/extensions/factorio/workspace.js", response_class=FileResponse)
        async def workspace_module() -> FileResponse:
            return FileResponse(str(module), media_type="text/javascript")

        @app.get("/api/v1/extensions/factorio/runs/{run_id}/overview")
        async def factorio_overview(run_id: str) -> dict[str, object]:
            try:
                return self.source.overview(run_id)
            except KeyError as error:
                raise HTTPException(status_code=404, detail="run not found") from error


def create_plugin(config: dict[str, object]) -> FactorioPlugin:
    root = config.get("results_directory")
    if not isinstance(root, str) or not root:
        raise RuntimeError("Factorio plugin requires a results_directory string")
    stale = config.get("stale_after_seconds", 900)
    if not isinstance(stale, int | float):
        raise RuntimeError("stale_after_seconds must be numeric")
    return FactorioPlugin(root, stale_after_seconds=float(stale))
