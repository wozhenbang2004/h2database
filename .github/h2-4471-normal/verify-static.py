import collections
import difflib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

workspace = Path.cwd()
evidence = workspace / "normal-controls-evidence"
evidence.mkdir(exist_ok=True)
test_path = "src/test/org/h2/test/db/TestTriggersConstraints.java"
checkstyle = workspace / "checkstyle-10.21.4-all.jar"
versions = {
    "anchor": "bc41faf62c3e9979f517cd83c33938e4a561b421",
    "candidate": "1b8e3ad5e4bbf73b021549e1135de711984eee23",
}
tool_paths = [
    "src/installer/checkstyle.xml",
    "src/tools/org/h2/build/doc/SpellChecker.java",
    "src/tools/org/h2/build/doc/dictionary.txt",
    "src/tools/org/h2/build/code/CheckTextFiles.java",
]
report = {"scope": "Changed native test file with original project checkers",
          "versions": {}, "commands": [], "passed": False}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(label, command, directory):
    log = evidence / (label + ".log")
    with log.open("w") as output:
        result = subprocess.run(command, cwd=directory, stdout=output,
                                stderr=subprocess.STDOUT)
    item = {"label": label, "command": command, "cwd": str(directory),
            "exit_code": result.returncode, "log": log.name}
    report["commands"].append(item)
    print(label, "exit", result.returncode)
    if result.returncode:
        print(log.read_text()[-4000:])
    return item, log.read_text()


def diagnostics(path):
    root = ET.parse(path).getroot()
    files = root.findall("file")
    if len(files) != 1 or not files[0].get("name", "").endswith(test_path):
        raise RuntimeError("Checkstyle report does not contain the expected source file")
    return [dict(error.attrib) for error in files[0].findall("error")]


try:
    for label, expected in versions.items():
        checkout = workspace / label
        directory = checkout / "h2"
        head = subprocess.check_output(["git", "rev-parse", "HEAD"],
                                       cwd=checkout, text=True).strip()
        if head != expected:
            raise RuntimeError("Unexpected " + label + " checkout")
        report["versions"][label] = {
            "checkout": head, "test_source_sha256": sha(directory / test_path),
            "tool_sha256": {path: sha(directory / path) for path in tool_paths},
        }
    if report["versions"]["anchor"]["tool_sha256"] != report["versions"]["candidate"]["tool_sha256"]:
        raise RuntimeError("Native checkers or original configuration differ")
    report["checkstyle_jar_sha256"] = sha(checkstyle)
    candidate = workspace / "candidate/h2"
    classpath = str(candidate / "temp") + ":" + str(candidate / "bin")
    helper = workspace / ".github/h2-4471-normal/ReadOnlyTextCheck.java"
    classes = workspace / "text-check-classes"
    compiled, _ = run("text-check-compile", ["javac", "-cp", classpath, "-d",
                      str(classes), str(helper)], workspace)
    if compiled["exit_code"]:
        raise RuntimeError("Read-only native format checker compilation failed")
    classpath += ":" + str(classes)
    all_passed = True
    checks = {}
    for label in versions:
        directory = workspace / label / "h2"
        source = directory / test_path
        before = sha(source)
        xml = evidence / (label + "-checkstyle.xml")
        style, _ = run(label + "-checkstyle", ["java", "-jar", str(checkstyle),
                       "-c", str(workspace / "anchor/h2/src/installer/checkstyle.xml"),
                       "-f", "xml", "-o", str(xml), str(source)], workspace)
        spelling, _ = run(label + "-spelling", ["java", "-DspellcheckDir=" + test_path,
                          "-cp", classpath, "org.h2.build.doc.SpellChecker"], directory)
        formatting, text = run(label + "-format", ["java", "-cp", classpath,
                              "ReadOnlyTextCheck", str(source)], directory)
        formatting["native_failure_marker"] = "FAIL at" in text
        checks[label] = diagnostics(xml)
        report["versions"][label]["diagnostics"] = checks[label]
        report["versions"][label]["source_unchanged"] = before == sha(source)
        all_passed &= (style["exit_code"] == 0 and spelling["exit_code"] == 0
                       and formatting["exit_code"] == 0
                       and not formatting["native_failure_marker"]
                       and report["versions"][label]["source_unchanged"])

    old_lines = (workspace / "anchor/h2" / test_path).read_text().splitlines()
    new_lines = (candidate / test_path).read_text().splitlines()
    line_map = {}
    for block in difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_matching_blocks():
        for offset in range(block.size):
            line_map[block.a + offset + 1] = block.b + offset + 1
    old_mapped = []
    for diagnostic in checks["anchor"]:
        line = int(diagnostic["line"])
        if line in line_map:
            mapped = dict(diagnostic)
            mapped["line"] = str(line_map[line])
            old_mapped.append(mapped)
    counter = lambda values: collections.Counter(json.dumps(value, sort_keys=True) for value in values)
    additions = counter(checks["candidate"]) - counter(old_mapped)
    report["checkstyle_comparison"] = {
        "method": "Map identical source lines, preserving rule, severity, column, message and multiplicity",
        "anchor_diagnostics": len(checks["anchor"]),
        "candidate_diagnostics": len(checks["candidate"]),
        "added_diagnostics": [json.loads(value) for value in additions.elements()],
    }
    report["passed"] = bool(all_passed and not additions)
except Exception as error:
    report["failure"] = str(error)
finally:
    (evidence / "static-results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
sys.exit(0 if report["passed"] else 1)
