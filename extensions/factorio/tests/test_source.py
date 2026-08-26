from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from rolloutplane_viz_factorio.source import FactorioSource


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def make_run(root: Path, name: str, model: str = "muse") -> Path:
    path = root / name
    participant_id = f"participant-{model}"
    record = {
        "run_id": name,
        "started_at": "2026-08-26T12:00:00Z",
        "benchmark_version": "adaptive-contract-benchmark-0.2.0-dev",
        "repository_commit": "abc123",
        "participant": {
            "participant_id": participant_id,
            "model_snapshot": model,
            "provider": "provider",
            "harness_version": "opencode-persistent-v1",
        },
        "epochs": [
            {
                "spec": {
                    "epoch_index": 1,
                    "item_name": "copper-plate",
                    "quantity": 100,
                    "template_id": "consolidate-smelting",
                    "effective_difficulty": 4.2,
                    "features": {"stage_band": 0},
                    "context": {"technology_ids": ["automation"]},
                },
                "outcome": {
                    "status": "fulfilled",
                    "completion_ratio": 1,
                    "delivered_quantity": 100,
                    "requested_quantity": 100,
                    "interventions_used": 8,
                    "simulation_ticks_used": 1200,
                    "runner_wall_seconds": 20,
                },
                "rating_before": {"mu": 0, "sigma": 2, "conservative_score": -6},
                "rating_after": {"mu": 3, "sigma": 1.5, "conservative_score": -1.5},
            }
        ],
        "final_rating": {"mu": 3, "sigma": 1.5, "conservative_score": -1.5},
        "model_seconds": 18,
        "tool_seconds": 2,
    }
    write_json(path / "session.partial.json", record)
    write_json(
        path / "session-epochs" / "epoch-0001.selection.json",
        {
            "candidate_pool": [{"item_name": "copper-plate"}],
            "selected_candidate": {"mixture_class": "consolidation"},
        },
    )
    return path


@pytest.mark.asyncio
async def test_projects_multiple_participants_orders_and_progression(tmp_path: Path) -> None:
    first = make_run(tmp_path, "run-muse", "muse")
    make_run(tmp_path, "run-ox", "ox-alpha")
    write_json(
        first / "active-order.json",
        {
            "status": "committed",
            "epoch_index": 2,
            "candidate_pool": [],
            "committed_spec": {
                "epoch_index": 2,
                "item_name": "steel-plate",
                "quantity": 200,
                "template_id": "frontier-early-automation",
                "effective_difficulty": 7.1,
                "features": {"stage_band": 1},
            },
        },
    )
    write_json(first / "heartbeat.json", {"status": "running"})

    source = FactorioSource(tmp_path)
    runs = await source.runs()
    assert {run.participant_name for run in runs} == {"muse", "ox-alpha"}
    assert next(run for run in runs if run.run_id == "run-muse").status == "active"
    assert len(await source.participants()) == 2

    dashboard = await source.dashboard("run-muse")
    assert [row.status for row in dashboard.rollouts] == ["completed", "active"]
    assert sum(value.value for value in dashboard.wallclock) == pytest.approx(100)
    assert sum(value.value for value in dashboard.terminations) == pytest.approx(100)
    assert (
        next(series for series in dashboard.series if series.name == "contract.stage_band")
        .points[0]
        .value
        == 0
    )
    overview = source.overview("run-muse")
    assert overview["history"][0]["mixture"] == "consolidation"
    assert overview["active_order"]["committed_spec"]["item_name"] == "steel-plate"


@pytest.mark.asyncio
async def test_partial_completed_at_does_not_mark_session_completed(tmp_path: Path) -> None:
    path = make_run(tmp_path, "run-live")
    record = json.loads((path / "session.partial.json").read_text())
    record["completed_at"] = "2026-08-26T12:01:00Z"
    write_json(path / "session.partial.json", record)
    write_json(
        path / "active-order.json",
        {"status": "committed", "epoch_index": 2, "committed_spec": {}},
    )
    old = time.time() - 60
    os.utime(path / "active-order.json", (old, old))

    source = FactorioSource(tmp_path, stale_after_seconds=10)
    assert (await source.runs())[0].status == "stalled"

    write_json(path / "session.json", record)
    assert (await source.runs())[0].status == "completed"
