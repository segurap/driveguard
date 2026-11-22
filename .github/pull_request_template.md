## Description

<!-- Describe your changes in detail -->

## Simulation Evidence

<!--
Required for PRs affecting simulation behavior or autonomy logic.
Run the simulation locally or on Cloud GPU, commit the run directory under results/,
and fill out this block according to DriveGuard CI Design Section 3:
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
