from glob import glob

from setuptools import find_packages, setup

package_name = "driveguard_scenario_runner"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    package_data={package_name: ["configs/*.yaml"]},
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/scenarios", glob("scenarios/*.yaml")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Lazaro Segura Pruna",
    maintainer_email="segurap@umich.edu",
    description="Runs DriveGuard driving scenarios end to end.",
    license="Apache-2.0",
    tests_require=["pytest"],
    entry_points={
        "console_scripts": [
            "run_scenario = driveguard_scenario_runner.runner:main",
            "compare_runs = driveguard_scenario_runner.compare:main",
            "report_run = driveguard_scenario_runner.report:main",
            "abort_run = driveguard_scenario_runner.abort:main",
        ],
    },
)
