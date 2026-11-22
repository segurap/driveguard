import pytest

from driveguard_scenario_runner.stack_config import (
    CONFIGS_DIR,
    DEFAULT_STACK_CONFIG,
    StackConfigError,
    available_configs,
    commit_matches,
    load_stack_config,
)


def test_shipped_configs_load():
    names = available_configs()
    assert "autoware-a" in names and "autoware-b" in names
    for name in names:
        config = load_stack_config(name)
        assert config.name == name
        assert config.autoware_dir


def test_default_config_is_the_current_pin():
    config = load_stack_config(DEFAULT_STACK_CONFIG)
    assert config.autoware_path().name == "autoware"
    assert config.expected_autoware_commit.startswith("c200559")


def test_load_by_explicit_path(tmp_path):
    f = tmp_path / "custom.yaml"
    f.write_text("name: custom\nautoware_dir: /opt/autoware\nextra_env: {A: '1'}\n")
    config = load_stack_config(f)
    assert config.name == "custom"
    assert config.environment() == {"A": "1"}
    assert config.source_path == str(f)


def test_unknown_name_lists_available():
    with pytest.raises(StackConfigError, match="autoware-a"):
        load_stack_config("no-such-config")


@pytest.mark.parametrize("text", [
    "name: x\n",  # missing autoware_dir
    "name: x\nautoware_dir: /a\ntypo_key: 1\n",  # unknown key
    "name: x\nautoware_dir: ''\n",  # empty required value
    "name: x\nautoware_dir: /a\nextra_env: {A: 1}\n",  # non-string env value
    "- a\n- b\n",  # not a mapping
])
def test_invalid_config_rejected(tmp_path, text):
    f = tmp_path / "bad.yaml"
    f.write_text(text)
    with pytest.raises(StackConfigError):
        load_stack_config(f)


def test_commit_matches_handles_abbreviations_and_unknowns():
    assert commit_matches("c200559", "c2005594240cc60d7e143f4ddbbb5d266a8ee019") is True
    assert commit_matches("c2005594240cc60d7e143f4ddbbb5d266a8ee019", "c200559") is True
    assert commit_matches("c200559", "deadbee") is False
    assert commit_matches(None, "c200559") is None
    assert commit_matches("c200559", None) is None


def test_configs_dir_is_packaged():
    assert CONFIGS_DIR.is_dir()
    assert sorted(p.stem for p in CONFIGS_DIR.glob("*.yaml")) == available_configs()
