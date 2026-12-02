#!/usr/bin/env python3
"""Run unchanged H2 tests for the failures observed in run 46930424768.

This is a causal diagnostic, not a replacement for the default test run.
Each selected sequence uses a fresh JVM. A zero exit cannot establish that
the full-suite history or asynchronous LOB-cleaner failure is absent.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time


root = Path.cwd()
out = Path(os.environ.get("H2_PR_DIAG_OUTPUT", root / "default-failure-diagnosis"))
out.mkdir(exist_ok=True)
native = (root / "src/test/org/h2/test/TestAll.java").read_text()
start = native.index('        System.setProperty("h2.maxMemoryRows"')
end = native.index('\n\n        // System.setProperty("h2.modifyOnWrite"', start)
bootstrap = native[start:end]
source = '''package org.h2.test;

public final class DefaultFailureProbe {
    public static void main(String[] args) throws Exception {
        Class.forName("org.h2.test.TestAll");
        org.h2.test.utils.SelfDestructor.startCountdown(4 * 60);
        TestAll.printSystemInfo();
BOOTSTRAP
        TestAll config = new TestAll();
        boolean aes = "auto-server-aes".equals(args[0]);
        config.big = !aes;
        config.cipher = aes ? "AES" : null;
        config.traceTest = aes;
        System.out.println("DIAGNOSTIC_START " + args[0] + " " + config);
        config.beforeTest();
        try {
            switch (args[0]) {
            case "script-then-crash-big":
                new org.h2.test.scripts.TestScript().runTest(config);
                new org.h2.test.synth.TestCrashAPI().runTest(config);
                break;
            case "open-close-big":
                new org.h2.test.db.TestOpenClose().runTest(config);
                break;
            case "auto-server-aes":
                new org.h2.test.server.TestAutoServer().runTest(config);
                break;
            case "multi-thread-then-power-off-big":
                new org.h2.test.db.TestMultiThread().runTest(config);
                new org.h2.test.db.TestPowerOff().runTest(config);
                break;
            default:
                throw new IllegalArgumentException(args[0]);
            }
        } finally {
            config.afterTest();
        }
        System.out.println("DIAGNOSTIC_END " + args[0]
                + " parentFailure=" + TestAll.atLeastOneTestFailed);
        System.exit(TestAll.atLeastOneTestFailed ? 1 : 0);
    }
}
'''.replace("BOOTSTRAP", bootstrap)
java_source = out / "DefaultFailureProbe.java"
java_source.write_text(source)
classes = out / "classes"
classes.mkdir(exist_ok=True)

# Keep the same precompiled classes, temp/bin, classpath order and default
# test heap. The four selected native classes do not need PG/SLF4J extras.
native_cp = (
    "src/java10/precompiled:src/java9/precompiled:temp:bin:"
    "ext/postgresql-42.7.2.jar:ext/javax.servlet-api-4.0.1.jar:"
    "ext/jakarta.servlet-api-5.0.0.jar:ext/lucene-core-9.7.0.jar:"
    "ext/lucene-analysis-common-9.7.0.jar:ext/lucene-queryparser-9.7.0.jar:"
    "ext/org.osgi.core-5.0.0.jar:ext/org.osgi.service.jdbc-1.1.0.jar:"
    "ext/jts-core-1.19.0.jar:ext/slf4j-api-2.0.7.jar:"
    "ext/slf4j-nop-2.0.7.jar:ext/asm-9.5.jar:"
    + str(Path(os.environ["JAVA_HOME"]) / "../lib/tools.jar")
)
javac = str(Path(os.environ["JAVA_HOME"]) / "bin/javac")
compile_cmd = [javac, "-cp", native_cp, "-d", str(classes), str(java_source)]
with (out / "compile.log").open("wb") as log:
    compiled = subprocess.run(compile_cmd, stdout=log, stderr=subprocess.STDOUT)
if compiled.returncode:
    raise SystemExit(compiled.returncode)

tracked = [
    "src/test/org/h2/test/TestAll.java",
    "src/test/org/h2/test/TestBase.java",
    "src/test/org/h2/test/TestDb.java",
    "src/test/org/h2/test/scripts/TestScript.java",
    "src/test/org/h2/test/synth/TestCrashAPI.java",
    "src/test/org/h2/test/db/TestOpenClose.java",
    "src/test/org/h2/test/server/TestAutoServer.java",
    "src/test/org/h2/test/db/TestMultiThread.java",
    "src/test/org/h2/test/db/TestPowerOff.java",
    "src/main/org/h2/jdbc/meta/DatabaseMetaLocal.java",
    "src/main/org/h2/mvstore/db/LobStorageMap.java",
]
record = {
    "head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    "java": subprocess.run(["java", "-version"], capture_output=True, text=True).stderr,
    "native_source_sha256": {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in tracked},
    "bootstrap_sha256": hashlib.sha256(bootstrap.encode()).hexdigest(),
    "runner_sha256": hashlib.sha256(java_source.read_bytes()).hexdigest(),
    "compile_command": compile_cmd,
    "limitation": "Selected unchanged native classes/sequences, each in a fresh JVM; not the complete default-suite history. Asynchronous errors remain separately visible in raw logs.",
    "cases": [],
}
if "--compile-only" not in sys.argv:
    for case in ["script-then-crash-big", "open-close-big", "auto-server-aes", "multi-thread-then-power-off-big"]:
        command = ["java", "-ea", "-Xmx128m", "-Duser.timezone=Etc/UTC", "-cp",
                   native_cp + ":" + str(classes), "org.h2.test.DefaultFailureProbe", case]
        log_path = out / (case + ".log")
        started = time.time()
        with log_path.open("wb") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        item = {"case": case, "command": command, "exit_code": result.returncode,
                "elapsed_seconds": round(time.time() - started, 3), "log": log_path.name,
                "log_sha256": hashlib.sha256(log_path.read_bytes()).hexdigest()}
        record["cases"].append(item)
        (out / "results.json").write_text(json.dumps(record, indent=2) + "\n")
        print(json.dumps(item), flush=True)
else:
    (out / "results.json").write_text(json.dumps(record, indent=2) + "\n")

# The diagnostic workflow keeps actual parent test failures as failures.
raise SystemExit(1 if any(c["exit_code"] for c in record["cases"]) else 0)
