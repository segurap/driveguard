## Description

<!-- Describe your changes in detail -->

## Simulation Evidence

<!--
Required for PRs affecting simulation behavior or autonomy logic.
Run ./ci/run_autoware.sh from a committed checkout on a GPU host. Commit the new
passing launch-mode run directory for each scenario under results/, and fill
out the evidence block for each run:
-->

```text
Simulation evidence
Run: results/<timestamp>_<scenario>/
Scenario: <scenario_name>
Stack: autoware
Stack configuration: default
Verdict: pass
Mode: launch
Notes: <summary of the run outcome and any relevant observations>
```

## Checklist

- [ ] Code quality checks pass locally (`./ci/run_ci.sh`)
- [ ] Simulation evidence directory is committed under `results/` (if simulation was run)
- [ ] Logs and `result.json` are present and non-empty
