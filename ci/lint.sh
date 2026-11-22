#!/usr/bin/env bash
# DriveGuard CI: Language-Aware Quality Gate (Linting, Formatting, Syntax)
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Auto-activate local .venv if present
if [ -z "$VIRTUAL_ENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
    # shellcheck disable=SC1091
    source "$REPO_ROOT/.venv/bin/activate"
fi

echo "=== [CI: Lint & Static Checks] ==="
echo "Repository: $REPO_ROOT"

ERRORS=0

# 1. Shell Script Syntax
echo ""
echo "-> Checking shell script syntax (bash -n)..."
SHELL_SCRIPTS=$(find "$REPO_ROOT" -type f -name "*.sh" -not -path "*/.*/*")
for script in $SHELL_SCRIPTS; do
    if bash -n "$script"; then
        echo "   ✅ $script"
    else
        echo "   ❌ Syntax error in $script"
        ERRORS=$((ERRORS + 1))
    fi
done

# 2. Python Syntax Compilation
echo ""
echo "-> Checking Python syntax (py_compile)..."
PYTHON_FILES=$(find "$REPO_ROOT" -type f -name "*.py" -not -path "*/.*/*")
for py_file in $PYTHON_FILES; do
    if python3 -m py_compile "$py_file"; then
        echo "   ✅ $py_file"
    else
        echo "   ❌ Python syntax error in $py_file"
        ERRORS=$((ERRORS + 1))
    fi
done

# 3. Code Style & Flake8 Linter (if available)
echo ""
echo "-> Checking Python style (flake8 / ruff)..."
if command -v flake8 >/dev/null 2>&1; then
    echo "   Running flake8..."
    if flake8 "$REPO_ROOT/driveguard_scenario_runner" "$REPO_ROOT/integration" "$REPO_ROOT/ci" \
        --max-line-length=120 \
        --extend-ignore=E203,W503; then
        echo "   ✅ flake8 checks passed"
    else
        echo "   ❌ flake8 reported style violations"
        ERRORS=$((ERRORS + 1))
    fi
elif command -v ruff >/dev/null 2>&1; then
    echo "   Running ruff check..."
    if ruff check "$REPO_ROOT/driveguard_scenario_runner" "$REPO_ROOT/integration" "$REPO_ROOT/ci"; then
        echo "   ✅ ruff checks passed"
    else
        echo "   ❌ ruff reported style violations"
        ERRORS=$((ERRORS + 1))
    fi
else
    echo "   ⚠️ Neither flake8 nor ruff found; skipping PEP 8 linter (install with 'pip install flake8')"
fi

# 4. YAML File Validation
echo ""
echo "-> Checking YAML file syntax..."
YAML_FILES=$(find "$REPO_ROOT" -type f \( -name "*.yaml" -o -name "*.yml" \) -not -path "*/.git/*" -not -path "*/.pytest_cache/*")
if python3 -c "import yaml" >/dev/null 2>&1; then
    for yml in $YAML_FILES; do
        if python3 -c "import yaml; yaml.safe_load(open('$yml', 'r'))" >/dev/null 2>&1; then
            echo "   ✅ $yml"
        else
            echo "   ❌ YAML parse error in $yml"
            ERRORS=$((ERRORS + 1))
        fi
    done
else
    echo "   ⚠️ PyYAML not installed in current Python environment. Performing basic line check..."
    for yml in $YAML_FILES; do
        if [ -s "$yml" ]; then
            echo "   ✅ $yml (non-empty)"
        else
            echo "   ❌ $yml is empty"
            ERRORS=$((ERRORS + 1))
        fi
    done
fi

echo ""
if [ "$ERRORS" -gt 0 ]; then
    echo "❌ Lint and static checks failed with $ERRORS error(s)."
    exit 1
fi

echo "✅ All lint and static checks passed."
exit 0
