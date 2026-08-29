# RolloutPlane Viz: Factorio

This optional distribution projects FactorioEnv adaptive-contract artifacts into RolloutPlane Viz. It is deliberately absent from the core wheel and registers itself through the `rolloutplane_viz.plugins` entry-point group.

```powershell
uv sync --extra dev
$env:ROLLOUTPLANE_VIZ_PLUGIN = "factorio"
$env:ROLLOUTPLANE_VIZ_PLUGIN_CONFIG = '{"results_directory":"D:\\Users\\WillR\\Documents\\FactorioEnv\\benchmark\\results"}'
uv run rolloutplane-viz --port 8061
```

The source treats `session.json` as the only definitive completion record. A `completed_at` field in `session.partial.json` describes the latest persisted epoch and does not end the session. New runners emit `heartbeat.json`; an unfinalized committed order is reported as active while its heartbeat or harness trace is fresh and stalled after the configured threshold.
