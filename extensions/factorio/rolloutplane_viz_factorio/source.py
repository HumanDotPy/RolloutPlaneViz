from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from rolloutplane_viz.models import (
    KPI,
    Breakdown,
    BundleSummary,
    Dashboard,
    ParticipantSummary,
    Point,
    RolloutPage,
    RolloutRow,
    RolloutTrace,
    RunSummary,
    Series,
    TaskResult,
    TraceEvent,
    WorkspaceSummary,
)
from rolloutplane_viz.source import DataSource


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _timestamp_ns(value: object, fallback: int) -> int:
    if not isinstance(value, str):
        return fallback
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1e9)
    except ValueError:
        return fallback


def _participant(record: dict[str, Any]) -> dict[str, Any]:
    value = record.get("participant")
    return value if isinstance(value, dict) else {}


def _format_rate(value: object) -> str | None:
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    if rate <= 0:
        return None
    return f"{rate:.2f}".rstrip("0").rstrip(".")


def _line_rate(spec: dict[str, Any], product: str) -> str | None:
    policy = spec.get("policy_evidence")
    lines = policy.get("lines") if isinstance(policy, dict) else None
    line = lines.get(product) if isinstance(lines, dict) else None
    if isinstance(line, dict):
        rate = _format_rate(line.get("target_rate"))
        if rate is not None:
            return rate
    if product == spec.get("item_name"):
        features = spec.get("features")
        if isinstance(features, dict):
            return _format_rate(features.get("required_rate_per_minute"))
    return None


def _task_label(spec: dict[str, Any]) -> str:
    products = spec.get("products")
    if isinstance(products, list) and products:
        lines = []
        for line in products:
            if not isinstance(line, dict):
                continue
            product = str(line.get("product", "unknown"))
            rate = _line_rate(spec, product) if spec.get("order_kind") == "sustained" else None
            lines.append(
                f"{rate}/min {product}"
                if rate is not None
                else f"{int(round(float(line.get('quantity', 0))))} x {product}"
            )
        if lines:
            suffix = " sustained" if spec.get("order_kind") == "sustained" else ""
            return " + ".join(lines) + suffix
    if spec.get("order_kind") == "sustained":
        product = str(spec.get("item_name", "unknown"))
        rate = _line_rate(spec, product)
        if rate is not None:
            return f"{rate}/min {product} sustained"
    return f"{spec.get('quantity', 0)} x {spec.get('item_name', 'unknown')}"


class FactorioSource(DataSource):
    source_kind = "factorio-artifacts"
    refresh_seconds = 3.0
    max_series_points = 2_000
    workspaces = (
        WorkspaceSummary(
            workspace_id="factorio",
            label="Factory",
            mode="eval",
            module_url="/api/v1/extensions/factorio/workspace.js",
            element_name="factorio-eval-workspace",
        ),
    )

    def __init__(self, results_directory: str | Path, *, stale_after_seconds: float = 900) -> None:
        self.root = Path(results_directory).expanduser().resolve()
        self.stale_after_seconds = stale_after_seconds

    def _paths(self) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        if not self.root.is_dir():
            return paths
        for partial in self.root.glob("*/session.partial.json"):
            final = partial.with_name("session.json")
            record = _read_json(final if final.is_file() else partial)
            if record and isinstance(record.get("run_id"), str):
                paths[record["run_id"]] = partial.parent
        return paths

    def _load(self, run_id: str) -> tuple[Path, dict[str, Any]]:
        path = self._paths().get(run_id)
        if path is None:
            raise KeyError(run_id)
        record = _read_json(path / "session.json") or _read_json(path / "session.partial.json")
        if record is None:
            raise KeyError(run_id)
        return path, record

    def _latest_activity_ns(self, path: Path) -> int:
        candidates = [
            path / "heartbeat.json",
            path / "active-order.json",
            path / "opencode" / "mcp-trace.log",
            path / "hermes" / "mcp-trace.log",
        ]
        return max((item.stat().st_mtime_ns for item in candidates if item.is_file()), default=0)

    def _status(self, path: Path, record: dict[str, Any]) -> str:
        if (path / "session.json").is_file():
            return "completed"
        heartbeat = _read_json(path / "heartbeat.json")
        if heartbeat and heartbeat.get("status") == "stopped":
            return "interrupted"
        active = _read_json(path / "active-order.json")
        if active and active.get("status") == "interrupted":
            return "interrupted"
        completed = len(record.get("epochs", []))
        active_epoch = active.get("epoch_index", 0) if active else 0
        if active and active.get("status") == "committed" and active_epoch > completed:
            age = max(0.0, (time.time_ns() - self._latest_activity_ns(path)) / 1e9)
            return "active" if age <= self.stale_after_seconds else "stalled"
        return "paused"

    def _summary(self, path: Path, record: dict[str, Any]) -> RunSummary:
        participant = _participant(record)
        run_id = str(record["run_id"])
        started = _timestamp_ns(record.get("started_at"), path.stat().st_ctime_ns)
        final = path / "session.json"
        status = self._status(path, record)
        heartbeat = path / "heartbeat.json"
        return RunSummary(
            run_id=run_id,
            name=run_id,
            status=status,
            model=str(participant.get("model_snapshot", "unknown model")),
            environment="factorio/adaptive-contracts",
            started_at_ns=started,
            finished_at_ns=(
                final.stat().st_mtime_ns
                if final.is_file()
                else heartbeat.stat().st_mtime_ns
                if status == "interrupted" and heartbeat.is_file()
                else None
            ),
            current_bundle=str(participant.get("participant_id", run_id)),
            algorithm="adaptive TrueSkill evaluation",
            mode="eval",
            participant_id=str(participant.get("participant_id", run_id)),
            participant_name=str(participant.get("model_snapshot", "unknown model")),
        )

    async def runs(self) -> list[RunSummary]:
        rows = []
        for path in self._paths().values():
            record = _read_json(path / "session.json") or _read_json(path / "session.partial.json")
            if record:
                rows.append(self._summary(path, record))
        return sorted(rows, key=lambda row: row.started_at_ns, reverse=True)

    async def participants(self) -> list[ParticipantSummary]:
        grouped: dict[str, list[tuple[RunSummary, dict[str, Any]]]] = defaultdict(list)
        for path in self._paths().values():
            record = _read_json(path / "session.json") or _read_json(path / "session.partial.json")
            if record:
                summary = self._summary(path, record)
                grouped[summary.participant_id or summary.model].append(
                    (summary, _participant(record))
                )
        return [
            ParticipantSummary(
                participant_id=participant_id,
                name=rows[0][0].participant_name or rows[0][0].model,
                model=rows[0][0].model,
                provider=str(rows[0][1].get("provider", "unknown")),
                harness=str(rows[0][1].get("harness_version", "unknown")),
                run_count=len(rows),
                modes=["eval"],
            )
            for participant_id, rows in grouped.items()
        ]

    def _epoch_time(self, path: Path, index: int, started_ns: int) -> int:
        selection = path / "session-epochs" / f"epoch-{index:04d}.selection.json"
        return selection.stat().st_mtime_ns if selection.is_file() else started_ns + index

    def _bundle(self, record: dict[str, Any]) -> BundleSummary:
        participant = _participant(record)
        bundle_id = str(participant.get("participant_id", record["run_id"]))
        return BundleSummary(
            bundle_id=bundle_id,
            target=str(participant.get("model_snapshot", "unknown")),
            tokenizer="provider-managed",
            engine=str(participant.get("provider", "unknown")),
            policy_step=int(
                (record.get("final_rating") or {}).get(
                    "rated_epoch_count", len(record.get("epochs", []))
                )
            ),
            sampling={},
            environment_contract=str(record.get("benchmark_version", "adaptive-contract")),
            reward_contract="contract completion + TrueSkill posterior",
            labels={
                "harness": str(participant.get("harness_version", "unknown")),
                "repository_commit": str(record.get("repository_commit", "unknown")),
            },
        )

    def _row(self, path: Path, record: dict[str, Any], epoch: dict[str, Any]) -> RolloutRow:
        spec = epoch.get("spec", {})
        outcome = epoch.get("outcome", {})
        index = int(spec.get("epoch_index", outcome.get("epoch_index", 0)))
        started_ns = self._epoch_time(path, index, self._summary(path, record).started_at_ns)
        duration = float(outcome.get("runner_wall_seconds", outcome.get("model_seconds", 0)))
        return RolloutRow(
            rollout_id=f"{record['run_id']}:epoch:{index}",
            task=_task_label(spec),
            task_family=str(spec.get("template_id", "unknown")),
            bundle_id=self._bundle(record).bundle_id,
            reward=float(outcome.get("completion_ratio", 0)),
            duration_seconds=duration,
            turns=int(outcome.get("interventions_used", 0)),
            status="completed"
            if outcome.get("status") == "fulfilled"
            else str(outcome.get("status", "failed")),
            termination_reason=str(outcome.get("status", "unknown")),
            started_at_ns=started_ns,
            ended_at_ns=started_ns + int(duration * 1e9),
            worker_id=str(_participant(record).get("harness_version", "unknown")),
            attempt=index,
            decision_chunk=index,
        )

    def _active_row(self, path: Path, record: dict[str, Any]) -> RolloutRow | None:
        active = _read_json(path / "active-order.json")
        completed = len(record.get("epochs", []))
        if (
            not active
            or active.get("status") not in {"committed", "interrupted"}
            or active.get("epoch_index", 0) <= completed
        ):
            return None
        spec = active.get("committed_spec", {})
        index = int(active.get("epoch_index", 0))
        started_ns = (path / "active-order.json").stat().st_mtime_ns
        run_status = self._status(path, record)
        heartbeat = path / "heartbeat.json"
        ended_ns = (
            heartbeat.stat().st_mtime_ns
            if run_status == "interrupted" and heartbeat.is_file()
            else 0
        )
        return RolloutRow(
            rollout_id=f"{record['run_id']}:epoch:{index}",
            task=_task_label(spec),
            task_family=str(spec.get("template_id", "unknown")),
            bundle_id=self._bundle(record).bundle_id,
            reward=0,
            duration_seconds=max(
                0,
                ((ended_ns or time.time_ns()) - started_ns) / 1e9,
            ),
            turns=0,
            status=run_status,
            termination_reason=(
                "runner_stopped_before_epoch_finalization"
                if run_status == "interrupted"
                else "order_in_progress"
            ),
            started_at_ns=started_ns,
            ended_at_ns=ended_ns,
            worker_id=str(_participant(record).get("harness_version", "unknown")),
            attempt=index,
            decision_chunk=index,
        )

    async def dashboard(self, run_id: str) -> Dashboard:
        path, record = self._load(run_id)
        summary = self._summary(path, record)
        epochs = [item for item in record.get("epochs", []) if isinstance(item, dict)]
        rows = [self._row(path, record, epoch) for epoch in epochs]
        active = self._active_row(path, record)
        if active:
            rows.append(active)
        bundle = self._bundle(record)
        series_values: dict[str, tuple[str, list[Point]]] = {
            "rating.mu": ("rating", []),
            "rating.sigma": ("rating", []),
            "rating.conservative": ("rating", []),
            "contract.difficulty": ("difficulty", []),
            "contract.stage_band": ("band", []),
            "contract.factory_band": ("band", []),
            "contract.target_band": ("band", []),
            "contract.completion_ratio": ("ratio", []),
            "contract.raw_delivery_ratio": ("ratio", []),
            "contract.interventions": ("calls", []),
            "contract.simulation_ticks": ("ticks", []),
            "factory.technology_count": ("count", []),
            "curriculum.product_diversity": ("count", []),
        }
        products: set[str] = set()
        for epoch, row in zip(epochs, rows, strict=False):
            spec, outcome = epoch.get("spec", {}), epoch.get("outcome", {})
            features = spec.get("features", {})
            rating = epoch.get("rating_after") or epoch.get("rating_before") or {}
            context = spec.get("context", {})
            requested = float(outcome.get("requested_quantity", 0) or 0)
            delivered = float(outcome.get("delivered_quantity", 0) or 0)
            raw_delivery_ratio = min(delivered / requested, 1.0) if requested else 0.0
            factory_band = spec.get(
                "factory_band",
                features.get("factory_band", context.get("factory_band", 0)),
            )
            target_band = spec.get(
                "target_band",
                features.get("target_band", features.get("stage_band", 0)),
            )
            lines = spec.get("products")
            if isinstance(lines, list) and lines:
                products.update(
                    str(line.get("product", "unknown"))
                    for line in lines
                    if isinstance(line, dict)
                )
            else:
                products.add(str(spec.get("item_name", "unknown")))
            values = {
                "rating.mu": rating.get("mu", 0),
                "rating.sigma": rating.get("sigma", 0),
                "rating.conservative": rating.get("conservative_score", 0),
                "contract.difficulty": spec.get("effective_difficulty", 0),
                "contract.stage_band": features.get("stage_band", 0),
                "contract.factory_band": factory_band or 0,
                "contract.target_band": target_band or 0,
                "contract.completion_ratio": outcome.get("completion_ratio", 0),
                "contract.raw_delivery_ratio": raw_delivery_ratio,
                "contract.interventions": outcome.get("interventions_used", 0),
                "contract.simulation_ticks": outcome.get("simulation_ticks_used", 0),
                "factory.technology_count": len(context.get("technology_ids", [])),
                "curriculum.product_diversity": len(products),
            }
            for name, value in values.items():
                series_values[name][1].append(
                    Point(
                        timestamp_ns=row.started_at_ns,
                        value=float(value),
                        bundle_id=bundle.bundle_id,
                    )
                )
        final_rating = record.get("final_rating", {})
        fulfilled = sum(row.termination_reason == "fulfilled" for row in rows)
        completed = len(epochs)
        terminations = Counter(row.termination_reason for row in rows)
        wallclock = {
            "model": float(record.get("model_seconds", 0)),
            "tools": float(record.get("tool_seconds", 0)),
            "paused": float(record.get("paused_wall_seconds", 0)),
        }
        wallclock_total = sum(wallclock.values())
        termination_total = sum(terminations.values())
        grouped: dict[tuple[str, str], list[RolloutRow]] = defaultdict(list)
        for row in rows:
            grouped[(row.task, row.task_family)].append(row)
        tasks = [
            TaskResult(
                task=task,
                family=family,
                attempts=len(items),
                success_rate=sum(item.termination_reason == "fulfilled" for item in items)
                / len(items),
                median_reward=median(item.reward for item in items),
                median_seconds=median(item.duration_seconds for item in items),
            )
            for (task, family), items in grouped.items()
        ]
        return Dashboard(
            generated_at_ns=time.time_ns(),
            run=summary,
            kpis=[
                KPI(label="Orders fulfilled", value=float(fulfilled), unit="count"),
                KPI(
                    label="Success rate",
                    value=fulfilled / completed if completed else 0,
                    unit="ratio",
                ),
                KPI(label="Capability", value=float(final_rating.get("mu", 0)), unit="rating"),
                KPI(label="Uncertainty", value=float(final_rating.get("sigma", 0)), unit="rating"),
                KPI(
                    label="Interventions", value=float(sum(row.turns for row in rows)), unit="calls"
                ),
            ],
            series=[
                Series(name=name, unit=unit, points=points)
                for name, (unit, points) in series_values.items()
            ],
            wallclock=[
                Breakdown(
                    label=name,
                    value=100 * value / wallclock_total if wallclock_total else 0,
                )
                for name, value in wallclock.items()
            ],
            terminations=[
                Breakdown(
                    label=name,
                    value=100 * value / termination_total if termination_total else 0,
                )
                for name, value in terminations.items()
            ],
            tasks=tasks,
            rollouts=rows,
            bundles=[bundle.bundle_id],
            bundle_details=[bundle],
        )

    async def evidence(self, run_id: str) -> Dashboard:
        return await self.dashboard(run_id)

    async def rollouts(
        self,
        run_id: str,
        *,
        offset: int,
        limit: int,
        query: str | None = None,
        status: str | None = None,
        bundle_id: str | None = None,
    ) -> RolloutPage:
        rows = (await self.dashboard(run_id)).rollouts
        needle = query.casefold() if query else ""
        rows = [
            row
            for row in rows
            if (not status or row.status == status)
            and (not bundle_id or row.bundle_id == bundle_id)
            and (
                not needle
                or needle in f"{row.task} {row.task_family} {row.termination_reason}".casefold()
            )
        ]
        return RolloutPage(
            items=rows[offset : offset + limit], total=len(rows), offset=offset, limit=limit
        )

    async def trace(self, rollout_id: str) -> RolloutTrace | None:
        marker = ":epoch:"
        if marker not in rollout_id:
            return None
        run_id, raw_index = rollout_id.rsplit(marker, 1)
        path, record = self._load(run_id)
        try:
            index = int(raw_index)
        except ValueError:
            return None
        dashboard = await self.dashboard(run_id)
        row = next((item for item in dashboard.rollouts if item.rollout_id == rollout_id), None)
        if row is None:
            return None
        selection = _read_json(path / "session-epochs" / f"epoch-{index:04d}.selection.json") or {}
        selected = selection.get("selected_candidate", {})
        mixture = (
            selected.get("mixture_class", "unknown") if isinstance(selected, dict) else "unknown"
        )
        events = [
            TraceEvent(
                sequence=0,
                elapsed_seconds=0,
                event_type="contract.selected",
                summary=f"{mixture} mixture; {len(selection.get('candidate_pool', []))} candidates",
            ),
        ]
        epochs = record.get("epochs", [])
        if 0 < index <= len(epochs):
            outcome = epochs[index - 1].get("outcome", {})
            events.append(
                TraceEvent(
                    sequence=1,
                    elapsed_seconds=float(outcome.get("runner_wall_seconds", 0)),
                    event_type="contract.finalized",
                    summary=(
                        f"{outcome.get('status', 'unknown')}: "
                        f"{outcome.get('delivered_quantity', 0)}/"
                        f"{outcome.get('requested_quantity', 0)} delivered"
                    ),
                    reward=float(outcome.get("completion_ratio", 0)),
                )
            )
        else:
            events.append(
                TraceEvent(
                    sequence=1,
                    elapsed_seconds=row.duration_seconds,
                    event_type="contract.active",
                    summary="Customer order is still in progress",
                )
            )
        return RolloutTrace(rollout=row, events=events)

    def overview(self, run_id: str) -> dict[str, Any]:
        path, record = self._load(run_id)
        active = _read_json(path / "active-order.json")
        epochs = record.get("epochs", [])
        history = []
        for epoch in epochs:
            spec, outcome = epoch.get("spec", {}), epoch.get("outcome", {})
            features = spec.get("features", {})
            selection = (
                _read_json(
                    path
                    / "session-epochs"
                    / f"epoch-{int(spec.get('epoch_index', 0)):04d}.selection.json"
                )
                or {}
            )
            selected = selection.get("selected_candidate", {})
            policy = spec.get("policy_evidence", {})
            requested = float(outcome.get("requested_quantity", 0) or 0)
            delivered = float(outcome.get("delivered_quantity", 0) or 0)
            history.append(
                {
                    "epoch": spec.get("epoch_index"),
                    "item": _task_label(spec),
                    "products": spec.get("products") or [
                        {
                            "product": spec.get("item_name"),
                            "quantity": spec.get("quantity"),
                        }
                    ],
                    "order_kind": spec.get("order_kind", "one_shot"),
                    "quantity": spec.get("quantity"),
                    "template": spec.get("template_id"),
                    "difficulty": spec.get("effective_difficulty"),
                    "band": features.get("stage_band"),
                    "factory_band": spec.get(
                        "factory_band",
                        features.get(
                            "factory_band", spec.get("context", {}).get("factory_band")
                        ),
                    ),
                    "target_band": spec.get(
                        "target_band",
                        features.get("target_band", features.get("stage_band")),
                    ),
                    "mixture": selected.get("mixture_class")
                    if isinstance(selected, dict)
                    else None,
                    "policy_lane": policy.get("lane"),
                    "selection_reason": policy.get("selection_reason"),
                    "status": outcome.get("status"),
                    "delivered": outcome.get("delivered_quantity"),
                    "raw_delivery_ratio": min(delivered / requested, 1.0)
                    if requested
                    else 0.0,
                    "service_completion_ratio": outcome.get("completion_ratio"),
                    "interventions": outcome.get("interventions_used"),
                    "technologies": len(spec.get("context", {}).get("technology_ids", [])),
                }
            )
        run_status = self._status(path, record)
        active_projection = None
        if active and active.get("epoch_index", 0) > len(epochs):
            active_projection = {
                **active,
                "lifecycle_status": run_status,
                "is_active": run_status in {"active", "stalled"},
            }
        return {
            "run": self._summary(path, record).model_dump(mode="json"),
            "participant": _participant(record),
            "rating": record.get("final_rating", {}),
            "history": history,
            "active_order": active_projection,
            "latest_activity_ns": self._latest_activity_ns(path),
        }
