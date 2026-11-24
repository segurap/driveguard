#!/usr/bin/env bash
# DriveGuard CI: Master Top-Level Runner
# Orchestrates linting, package build, non-GPU test execution, and evidence verification.
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Auto-activate local .venv if present
if [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
fi

SKIP_LINT=false
SKIP_BUILD=false
SKIP_TEST=false
SKIP_EVIDENCE=false
TEST_ARGS=()
EVIDENCE_ARGS=(--latest)

for arg in "$@"; do
    case "$arg" in
        --skip-lint)
            SKIP_LINT=true
            ;;
        --skip-build)
            SKIP_BUILD=true
            ;;
        --skip-test)
            SKIP_TEST=true
            ;;
        --skip-evidence)
            SKIP_EVIDENCE=true
            ;;
        --unit-only)
            TEST_ARGS+=("--unit-only")
            ;;
        --all)
            TEST_ARGS+=("--all")
            ;;
        --fake-stack-only)
            TEST_ARGS+=("--fake-stack-only")
            ;;
        --strict)
            EVIDENCE_ARGS+=("--strict-timestamps")
            ;;
        --help|-h)
            echo "Usage: ./ci/run_ci.sh [options]"
            echo ""
            echo "Options:"
            echo "  --skip-lint        Skip lint and static analysis checks"
            echo "  --skip-build       Skip colcon/package build"
            echo "  --skip-test        Skip test execution"
            echo "  --skip-evidence    Skip PR simulation evidence verification"
            echo "  --all              Require ROS and run the full test suite"
            echo "  --unit-only        Run unit tests only (skip ROS 2 fake stack tests)"
            echo "  --strict           Enforce strict UTC timestamp checking in evidence"
            echo "  --help, -h         Show this help message"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg"
            echo "Run './ci/run_ci.sh --help' for available options."
            exit 1
            ;;
    esac
done

echo "================================================================="
echo "       🚀 DriveGuard CI Suite: Non-GPU Quality Gates"
echo "================================================================="
echo "Repo root: $REPO_ROOT"
echo "Date:      $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
echo ""

FAILURES=()

# Stage 1: Lint & Syntax
if [ "$SKIP_LINT" = false ]; then
    echo "▶️ [Stage 1/4] Running Lint and Static Analysis..."
    if ! "$SCRIPT_DIR/lint.sh"; then
        FAILURES+=("Lint and Static Analysis")
    fi
    echo ""
else
    echo "⏭️ [Stage 1/4] Skipping Lint and Static Analysis."
    echo ""
fi

# Stage 2: Build
if [ "$SKIP_BUILD" = false ]; then
    echo "▶️ [Stage 2/4] Running Non-GPU Package Build..."
    if ! "$SCRIPT_DIR/build.sh"; then
        FAILURES+=("Package Build")
    fi
    echo ""
else
    echo "⏭️ [Stage 2/4] Skipping Package Build."
    echo ""
fi

# Stage 3: Test Execution
if [ "$SKIP_TEST" = false ]; then
    echo "▶️ [Stage 3/4] Running Test Suite..."
    if ! "$SCRIPT_DIR/test.sh" "${TEST_ARGS[@]}"; then
        FAILURES+=("Test Execution")
    fi
    echo ""
else
    echo "⏭️ [Stage 3/4] Skipping Test Execution."
    echo ""
fi

# Stage 4: Evidence Verification
if [ "$SKIP_EVIDENCE" = false ]; then
    echo "▶️ [Stage 4/4] Running Submitted Evidence Verification..."
    if ! "$SCRIPT_DIR/verify_evidence.sh" "${EVIDENCE_ARGS[@]}"; then
        FAILURES+=("Evidence Verification")
    fi
    echo ""
else
    echo "⏭️ [Stage 4/4] Skipping Evidence Verification."
    echo ""
fi

echo "================================================================="
if [ ${#FAILURES[@]} -eq 0 ]; then
    echo "🎉 ALL CI QUALITY GATES PASSED SUCCESSFULLY!"
    echo "================================================================="
    exit 0
else
    echo "❌ CI FAILED: The following stage(s) encountered errors:"
    for fail in "${FAILURES[@]}"; do
        echo "   - $fail"
    done
    echo "================================================================="
    exit 1
fi
