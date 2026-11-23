from types import SimpleNamespace

import pytest

from integration import apply_gnss_patch, setup_autoware_faults


@pytest.mark.parametrize("layout", ["isolated", "merged"])
def test_installs_missing_patch_and_skips_up_to_date_workspace(tmp_path, monkeypatch, layout):
    workspace = tmp_path / "autoware"
    setup = workspace / "install/setup.bash"
    setup.parent.mkdir(parents=True)
    setup.touch()
    (setup.parent / ".colcon_install_layout").write_text(layout)
    gnss, lidar = list(setup_autoware_faults.installations(workspace, layout))
    originals = {
        gnss[0]: apply_gnss_patch.ORIGINAL,
        lidar[0]: b"\nimport os\nimport launch\n\nremappings = [\n    "
        + setup_autoware_faults.LIDAR_ORIGINAL + b"\n]\n",
    }
    for package, source, installed, patch in (gnss, lidar):
        source.parent.mkdir(parents=True)
        installed.parent.mkdir(parents=True)
        source.write_bytes(originals[package])
        installed.write_bytes(patch(originals[package]) if package == gnss[0] else originals[package])

    builds = []

    def run(command, **kwargs):
        if command[0] == "pgrep":
            return SimpleNamespace(returncode=1)
        assert kwargs["cwd"] == workspace
        assert ("--merge-install" in command) == (layout == "merged")
        assert command[-2:] == ["--packages-select", lidar[0]]
        builds.append(command)
        lidar[2].write_bytes(lidar[1].read_bytes())

    monkeypatch.setattr(setup_autoware_faults.subprocess, "run", run)
    monkeypatch.setattr(setup_autoware_faults.tempfile, "gettempdir", lambda: str(tmp_path))
    with pytest.raises(ValueError, match="remaps are missing"):
        setup_autoware_faults.install(workspace, check_only=True)
    assert not builds
    setup_autoware_faults.install(workspace, check_only=False)
    setup_autoware_faults.install(workspace, check_only=False)
    assert len(builds) == 1
    assert lidar[2].read_bytes().count(b"import os") == 1
    assert setup_autoware_faults.LIDAR_PATCHED in lidar[2].read_bytes()
