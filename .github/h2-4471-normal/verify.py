import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

workspace = Path.cwd()
evidence = workspace / "normal-controls-evidence"
evidence.mkdir(exist_ok=True)
selector = workspace / ".github/h2-4471-normal/ControlSelection.java"
lob_source = workspace / ".github/h2-4471-normal/NormalLobChecks.java"
expected_test_sha256 = "8cabe125310c07faa281e05be51d1af013fa46cf4553190b57d883fab6844c10"
methods = [
    "testReferentialDeleteSetDefault",
    "testReferentialActionIsolation",
    "testReferentialActionWithTrigger",
]
classpath = "src/java9/precompiled:src/java10/precompiled:temp:bin:ext/*:normal-control-classes"
lob_cases = [(scenario, isolation) for scenario in ["cascade", "trigger"]
             for isolation in ["READ_COMMITTED", "SNAPSHOT"]]
versions = [("baseline", sys.argv[1]), ("candidate", sys.argv[2])]
environment = {
    "platform": platform.platform(),
    "uname": list(platform.uname()),
    "runner_image": os.environ.get("ImageOS"),
    "runner_image_version": os.environ.get("ImageVersion"),
    "java": subprocess.run(["java", "-version"], capture_output=True, text=True).stderr,
    "javac": subprocess.run(["javac", "-version"], capture_output=True, text=True).stdout,
    "workflow_sha": os.environ.get("GITHUB_SHA"),
    "run_id": os.environ.get("GITHUB_RUN_ID"),
    "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
    "selector_sha256": hashlib.sha256(selector.read_bytes()).hexdigest(),
    "lob_source_sha256": hashlib.sha256(lob_source.read_bytes()).hexdigest(),
    "default_jvm_args": ["-ea", "-Xmx512m", "-Duser.timezone=Etc/UTC"],
    "lob_jvm_args": ["-ea", "-Xmx128m", "-Duser.timezone=Etc/UTC"],
}
(evidence / "environment.json").write_text(json.dumps(environment, indent=2) + "\n")
results = {}

for label, expected_sha in versions:
    checkout = workspace / label
    directory = checkout / "h2"
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=checkout, text=True
    ).strip()
    source = directory / "src/test/org/h2/test/db/TestTriggersConstraints.java"
    source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    result = {
        "checkout": head,
        "expected_checkout": expected_sha,
        "test_source_sha256": source_sha256,
        "methods": methods,
        "scope": "Temporary selector invokes three native test methods with native beforeTest/afterTest",
    }
    results[label] = result
    if head != expected_sha or source_sha256 != expected_test_sha256:
        result["identity"] = "FAIL"
        continue
    result["identity"] = "PASS"
    commands = [
        ("build", ["./build.sh", "jar"]),
        ("selector_compile", ["javac", "-cp", classpath, "-d",
                              "normal-control-classes", str(selector), str(lob_source)]),
        ("controls", ["java", "-ea", "-Xmx512m", "-Duser.timezone=Etc/UTC",
                      "-cp", classpath, "ControlSelection"]),
    ]
    if label == "candidate":
        commands.append(("native_constraints_class",
                         ["java", "-ea", "-Xmx512m", "-Duser.timezone=Etc/UTC",
                          "-cp", classpath, "org.h2.test.db.TestTriggersConstraints"]))
    for scenario, isolation in lob_cases:
        commands.append(("lob_" + scenario + "_" + isolation,
                         ["java", "-ea", "-Xmx128m", "-Duser.timezone=Etc/UTC",
                          "-cp", classpath, "NormalLobChecks", scenario, isolation]))
    result["required_stages"] = [stage for stage, command in commands]
    for stage, command in commands:
        log = evidence / (label + "-" + stage + ".log")
        with log.open("w") as output:
            execution = subprocess.run(
                command, cwd=directory, stdout=output, stderr=subprocess.STDOUT
            )
        result[stage] = {"command": command, "exit_code": execution.returncode,
                         "log": log.name}
        lines = log.read_text().splitlines()
        result[stage]["uncaught_thread_exception"] = any(
            "Exception in thread" in line for line in lines
        )
        if execution.returncode:
            print(label, stage, "FAILED")
            print(log.read_text()[-6000:])
            break
        if stage.startswith("lob_"):
            marker = "PASS NormalLobChecks " + command[-2] + " " + command[-1]
            result[stage]["pass_marker"] = marker in lines
            print(label, log.read_text())
            if not result[stage]["pass_marker"]:
                break
        if stage == "controls":
            result["passed_methods"] = [
                name for name in methods if "PASS " + name in lines
            ]
            result["uncaught_thread_exception"] = any(
                "Exception in thread" in line for line in lines
            )
            print(label, log.read_text())
    result["dependency_sha256"] = {
        item.name: hashlib.sha256(item.read_bytes()).hexdigest()
        for item in sorted((directory / "ext").glob("*.jar"))
    }

same_dependencies = results["baseline"].get("dependency_sha256") == results["candidate"].get("dependency_sha256")
passed = same_dependencies and all(
    result.get("controls", {}).get("exit_code") == 0
    and result.get("passed_methods") == methods
    and not result.get("uncaught_thread_exception", True)
    and all(result.get(stage, {}).get("exit_code") == 0
            and not result.get(stage, {}).get("uncaught_thread_exception", True)
            for stage in result.get("required_stages", []))
    and all(result.get("lob_" + scenario + "_" + isolation, {}).get("pass_marker")
            for scenario, isolation in lob_cases)
    for result in results.values()
)
report = {"scope": "Paired referential controls and normal LOB close; candidate native constraints class",
          "passed": passed,
          "same_dependencies": same_dependencies, "results": results}
(evidence / "results.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
sys.exit(0 if passed else 1)
