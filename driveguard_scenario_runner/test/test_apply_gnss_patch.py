"""The no-Git patch must be safe to rerun and reject unexpected inputs."""
from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[2] / "integration" / "apply_gnss_patch.py"
RELATIVE = Path(
    "tier4_universe_launch/tier4_localization_launch/launch/pose_twist_estimator/pose_twist_estimator.launch.xml"
)
ORIGINAL = '<let name="sub_gnss_pose_cov" value="/sensing/gnss/pose_with_covariance"/>'


def run_script(repo):
    return subprocess.run([sys.executable, str(SCRIPT), "--autoware-launch-repo", str(repo)],
                          capture_output=True, text=True)


def test_apply_and_rerun(tmp_path):
    path = tmp_path / RELATIVE
    path.parent.mkdir(parents=True)
    path.write_text("<launch>\n  " + ORIGINAL + "\n</launch>\n")
    result = run_script(tmp_path)
    assert result.returncode == 0
    patched = path.read_text()
    assert "$(env DRIVEGUARD_GNSS_INPUT /sensing/gnss/pose_with_covariance)" in patched
    result = run_script(tmp_path)
    assert result.returncode == 0 and "Already configured" in result.stdout
    assert path.read_text() == patched


def test_ambiguous_file_is_unchanged(tmp_path):
    path = tmp_path / RELATIVE
    path.parent.mkdir(parents=True)
    original = ORIGINAL + "\n" + ORIGINAL
    path.write_text(original)
    result = run_script(tmp_path)
    assert result.returncode != 0
    assert path.read_text() == original
