#!/usr/bin/env bash
# DriveGuard CI: PR Evidence Verification Runner
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Auto-activate local .venv if present
if [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
fi

echo "=== [CI: Simulation Evidence Verification] ==="
python3 "$SCRIPT_DIR/verify_pr_evidence.py" --results-dir "$REPO_ROOT/results" "$@"
