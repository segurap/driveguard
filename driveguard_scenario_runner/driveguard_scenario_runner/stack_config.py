"""Stack configuration profiles: which Autoware build a run launches (FR-03).

A profile names one supported Autoware configuration so runs record which stack
produced them and comparisons can verify equivalence. Profiles are YAML files in
the package's configs/ directory, or an explicit path to a YAML file.
"""
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Optional, Tuple

import yaml

CONFIGS_DIR = Path(__file__).parent / "configs"
DEFAULT_STACK_CONFIG = "autoware-a"
DEFAULT_LAUNCHER = "~/.local/bin/autoware_LTerm2"


class StackConfigError(ValueError):
    pass


@dataclass(frozen=True)
class StackConfig:
    name: str
    autoware_dir: str
    description: str = ""
    launcher: str = DEFAULT_LAUNCHER
    extra_env: Tuple[Tuple[str, str], ...] = ()
    expected_autoware_commit: Optional[str] = None
    source_path: Optional[str] = field(default=None, compare=False)

    def autoware_path(self) -> Path:
        return Path(self.autoware_dir).expanduser()

    def launcher_path(self) -> Path:
        return Path(self.launcher).expanduser()

    def environment(self) -> dict:
        return dict(self.extra_env)


def available_configs() -> list:
    return sorted(p.stem for p in CONFIGS_DIR.glob("*.yaml"))


def commit_matches(expected: Optional[str], actual: Optional[str]) -> Optional[bool]:
    """Compare commits of possibly different abbreviation lengths; None = unknown."""
    if not all(isinstance(value, str) and re.fullmatch(r'[0-9a-f]{7,40}', value)
               for value in (expected, actual)):
        return None
    return actual.startswith(expected) or expected.startswith(actual)


def load_stack_config(name_or_path) -> StackConfig:
    path = Path(name_or_path)
    if not path.exists() and path.suffix not in (".yaml", ".yml"):
        path = CONFIGS_DIR / f"{name_or_path}.yaml"
    try:
        data = yaml.safe_load(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("stack config must be a YAML mapping")
        env = data.get("extra_env")
        if env is not None:
            if not isinstance(env, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in env.items()
            ):
                raise ValueError("extra_env must map strings to strings")
            data["extra_env"] = tuple(sorted(env.items()))
        config = StackConfig(**data, source_path=str(path))  # unknown or missing keys raise TypeError
        expected = config.expected_autoware_commit
        if expected is not None and (not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{7,40}', expected)):
            raise ValueError('expected_autoware_commit must be a Git commit of 7 to 40 hexadecimal characters')
        for key in ("name", "autoware_dir"):
            if not isinstance(getattr(config, key), str) or not getattr(config, key):
                raise ValueError(f"{key} must be a non-empty string")
        return config
    except OSError as e:
        raise StackConfigError(
            f"stack config {name_or_path!r} not found (available: {', '.join(available_configs()) or 'none'}): {e}"
        ) from e
    except (yaml.YAMLError, ValueError, TypeError) as e:
        raise StackConfigError(f"{path}: {type(e).__name__}: {e}") from e
