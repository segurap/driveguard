"""Build a pinned ROS 2 candidate, verify its comparison, and optionally run a GPU smoke test."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import tempfile


EVIDENCE = Path(__file__).resolve().parent


def extract_candidate(archive, source, expected_digest):
    """Verify source files independently of the tar container metadata."""
    with tarfile.open(archive, "r:*") as bundle:
        files = {}
        seen = set()
        for member in bundle:
            name = PurePosixPath(member.name)
            if (not name.parts or name.is_absolute() or ".." in name.parts
                    or "\\" in member.name or name.as_posix() in seen):
                raise ValueError(f"Invalid or duplicate archive path: {member.name}")
            key = name.as_posix()
            seen.add(key)
            if member.isdir():
                continue
            if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                raise ValueError(f"Unsupported archive member type: {member.name}")
            with bundle.extractfile(member) as stream:
                digest = hashlib.sha256(stream.read()).hexdigest()
            files[key] = (member, bool(member.mode & 0o100), digest)

        # Sorted paths, executable bits, and file contents identify the source.
        manifest = [(name, executable, digest) for name, (_, executable, digest) in sorted(files.items())]
        digest = hashlib.sha256(json.dumps(manifest, separators=(",", ":")).encode()).hexdigest()
        if digest != expected_digest:
            raise ValueError(f"Candidate source checksum mismatch: {archive} ({digest})")

        for name, (member, executable, _) in files.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(member) as stream, target.open("xb") as output:
                shutil.copyfileobj(stream, output)
            target.chmod(0o755 if executable else 0o644)


def smoke_environment(config, config_dir):
    """Check the pinned stack and GPU display before building or launching."""
    autoware = (config_dir / Path(config["autoware_workspace"]).expanduser()).resolve()
    setup = autoware / "install/setup.bash"
    pins = (config_dir / Path(config["pins"]).expanduser()).resolve()
    for path in (setup, pins):
        if not path.is_file():
            raise SystemExit(f"GPU smoke prerequisite missing: {path}")
    commit = subprocess.check_output(["git", "-C", autoware, "rev-parse", "HEAD"], text=True).strip()
    if commit != config["autoware_commit"]:
        raise SystemExit(f"Autoware commit mismatch: got {commit}, expected {config['autoware_commit']}")
    env = os.environ | config["environment"]
    env["DISPLAY"] = env.get("DISPLAY") or config["display"]
    subprocess.run(["nvidia-smi", "-L"], check=True)
    subprocess.run(["xdpyinfo", "-display", env["DISPLAY"]], stdout=subprocess.DEVNULL, check=True)
    return setup, pins, env


def run_smoke(config, ros_setup, workspace, package, setup, pins, env):
    script = """
set -eo pipefail
source "$1"
source "$2"
source "$3/install/setup.bash"
prefix="$(ros2 pkg prefix "$4")"
test "$(realpath "$prefix")" = "$(realpath "$3/install/$4")"
scenario="$prefix/share/$4/scenarios/$6"
test -r "$scenario"
ros2 run "$4" "$5" "$scenario" --stack-config "$7" --pins "$8" \\
  --results-dir "$3/smoke-run" 2>&1 | tee "$3/smoke-run.log"
"""
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script, "gpu-smoke",
         ros_setup, setup, workspace, package, config["command"], config["scenario"],
         config["profile"], pins],
        cwd=workspace, env=env, check=True,
    )

    results = list((workspace / "smoke-run").glob("*/result.json"))
    if len(results) != 1:
        raise SystemExit(f"Expected one smoke result, found {len(results)} in {workspace / 'smoke-run'}")
    result_path = results[0]
    result = json.loads(result_path.read_text(encoding="utf-8"))
    stack = result["stack"]
    if (result["mode"] != "launch" or result["verdict"] != "pass"
            or stack["commit_match"] is not True or stack["expected_commit"] != config["autoware_commit"]):
        raise SystemExit(f"Smoke result failed the launch, verdict, or commit checks: {result_path}")
    for name in ("scenario.yaml", "logs/awsim.log", "logs/autoware.log"):
        if not (result_path.parent / name).is_file():
            raise SystemExit(f"Missing smoke evidence: {result_path.parent / name}")
    print(f"Verified passing GPU smoke result: {result_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path,
                        help="Use a source-verified archive instead of exporting the pinned Git commit.")
    parser.add_argument("--config", type=Path, default=EVIDENCE / "packaging-config.json",
                        help="JSON inputs for the build and comparison.")
    parser.add_argument("--smoke", action="store_true",
                        help="Also run the live AWSIM baseline inside a prepared GPU container.")
    args = parser.parse_args()
    config_path = args.config.resolve()
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        archive = args.archive.resolve() if args.archive is not None else None
        candidate = config["candidate_commit"]
        ros_setup = (config_path.parent / config["ros_setup"]).resolve()
        package = config["package"]
        compare_command = config["compare_command"]
        source_sha256 = config["source_sha256"]
        build_checks = [" ".join(config[key]) for key in ("executables", "scenarios", "profiles")]
        run_a, run_b, expected_report = [
            Path(config[key]) for key in ("run_a", "run_b", "expected_report")
        ]
        smoke = config["smoke"] if args.smoke else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Invalid packaging configuration {config_path}: {exc}\n")
    if not ros_setup.is_file():
        parser.exit(1, f"ROS setup file not found: {ros_setup}\n")
    if archive is not None and not archive.is_file():
        parser.exit(1, f"Candidate archive not found: {archive}\n")
    if archive is None:
        repo = subprocess.check_output(
            ["git", "-C", EVIDENCE, "rev-parse", "--show-toplevel"], text=True,
        ).strip()
        revision = subprocess.check_output(
            ["git", "-C", repo, "rev-parse", "--verify", f"{candidate}^{{commit}}"],
            text=True,
        ).strip()
        if revision != candidate:
            parser.exit(1, "candidate_commit must be the full pinned Git commit SHA.\n")
    smoke_runtime = smoke_environment(smoke, config_path.parent) if smoke is not None else None

    # Build in a distinct workspace so the original evidence is preserved.
    workspace = Path(tempfile.mkdtemp(prefix="driveguard-packaging-"))
    print(f"Reproduction workspace: {workspace}", flush=True)
    source = workspace / "src/driveguard"
    source.mkdir(parents=True)
    if archive is None:
        archive = workspace / "candidate.tar"
        subprocess.run(
            ["git", "-C", repo, "-c", "core.autocrlf=false", "-c", "core.eol=lf",
             "archive", "--format=tar", "-o", archive, candidate],
            check=True,
        )
    try:
        extract_candidate(archive, source, source_sha256)
    except (OSError, ValueError, tarfile.TarError) as exc:
        parser.exit(1, f"Candidate extraction failed: {exc}\n")
    subprocess.run(
        ["bash", EVIDENCE / "build-candidate.sh", workspace, ros_setup, package, *build_checks,
         smoke_runtime[0] if smoke_runtime else ""],
        check=True,
    )

    # ROS overlays are Bash setup scripts. Pass paths as arguments to preserve spaces.
    output = workspace / "scorecard"
    export = """
set -eo pipefail
source "$1"
source "$2/install/setup.bash"
test "$(realpath "$(ros2 pkg prefix "$3")")" = "$(realpath "$2/install/$3")"
ros2 run "$3" "$4" "$5" "$6" --output-dir "$7" 2>&1 | tee "$2/scorecard-export.log"
"""
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", export, "export-scorecard",
         ros_setup, workspace, package, compare_command, source / run_a, source / run_b, output],
        check=True,
    )

    # Verify both reports and the recorded comparison outcomes.
    if not (output / "comparison.md").read_text(encoding="utf-8").strip():
        raise SystemExit("The Markdown scorecard is empty.")
    expected = json.loads((source / expected_report).read_text(encoding="utf-8"))
    actual = json.loads((output / "comparison.json").read_text(encoding="utf-8"))
    if actual["comparable"] != expected["comparable"]:
        raise SystemExit("Exported comparability differs from the expected report.")
    for side in ("a", "b"):
        run = actual["runs"][side]
        if any(run[key] != expected["runs"][side][key] for key in ("run_id", "verdict")):
            raise SystemExit(f"Unexpected run identity or verdict for configuration {side.upper()}.")
    if actual["metrics"] != expected["metrics"]:
        raise SystemExit("Exported metric rows differ from the selected baseline.")
    print("Verified run identities, verdicts, comparability, and all metric rows.")
    print(f"Verified scorecards: {output}")
    if smoke_runtime is not None:
        run_smoke(smoke, ros_setup, workspace, package, *smoke_runtime)


if __name__ == "__main__":
    main()
