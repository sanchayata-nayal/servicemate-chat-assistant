
import sys
import json
import subprocess
import platform
import sqlite3

from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4


BASE_DIR = Path(__file__).resolve().parents[1]

RUN_ID = (
    datetime.now(timezone.utc)
    .strftime("%Y%m%dT%H%M%SZ")
    + "-"
    + uuid4().hex[:8]
)

EVIDENCE_DIR = (
    BASE_DIR
    / "evidence"
    / "VA08"
    / RUN_ID
)


def run_command(name, arguments):

    command = [sys.executable, *arguments]

    print("\n" + "=" * 65)
    print("RUN ID:", RUN_ID)
    print("TASK:", name)
    print("COMMAND:", subprocess.list2cmdline(command))
    print("=" * 65)

    started = datetime.now(timezone.utc)

    result = subprocess.run(
        command,
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False
    )

    finished = datetime.now(timezone.utc)

    output_path = (
        EVIDENCE_DIR / f"{name}.txt"
    )

    # Preserve captured output without rewriting it.
    output_path.write_bytes(result.stdout)

    print(
        result.stdout.decode(
            "utf-8",
            errors="replace"
        )
    )

    record = {
        "task": name,
        "command": command,
        "started_utc": started.isoformat(),
        "finished_utc": finished.isoformat(),
        "duration_seconds": (
            finished - started
        ).total_seconds(),
        "exit_code": result.returncode,
        "passed": result.returncode == 0,
        "evidence_file": output_path.name
    }

    print("EXIT CODE:", result.returncode)

    return record


def get_git_commit():

    try:

        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            check=False
        )

        if result.returncode == 0:

            return result.stdout.strip()

    except FileNotFoundError:

        pass

    return None


def main():

    EVIDENCE_DIR.mkdir(
        parents=True,
        exist_ok=False
    )

    tasks = [
        (
            "01_regression_tests",
            [
                "-m",
                "pytest",
                "tests",
                "-v",
                f"--junitxml={EVIDENCE_DIR / 'pytest.xml'}"
            ]
        ),
        (
            "02_reliability_demo",
            ["-m", "scripts.demo_va05"]
        ),
        (
            "03_failure_rate",
            ["-m", "scripts.failure_rate"]
        ),
        (
            "04_recovery_demo",
            ["-m", "scripts.demo_va06"]
        ),
        (
            "05_calendar_demo",
            ["-m", "scripts.demo_va07"]
        )
    ]

    results = []

    for name, arguments in tasks:

        record = run_command(
            name,
            arguments
        )

        results.append(record)

    all_passed = all(
        item["passed"]
        for item in results
    )

    summary = {
        "project": "ServiceMate Group 111 V04",
        "task": "VA08",
        "run_id": RUN_ID,
        "git_commit": get_git_commit(),
        "python_version": platform.python_version(),
        "sqlite_version": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "total_commands": len(results),
        "successful_commands": sum(
            item["passed"]
            for item in results
        ),
        "all_commands_passed": all_passed,
        "results": results
    }

    summary_path = (
        EVIDENCE_DIR / "run_summary.json"
    )

    summary_path.write_text(
        json.dumps(
            summary,
            indent=2
        ),
        encoding="utf-8"
    )

    print("\n" + "=" * 65)
    print("SERVICEMATE VA08 - FINAL RUN SUMMARY")
    print("=" * 65)

    print("Run ID:", RUN_ID)
    print("Git commit:", summary["git_commit"])
    print("Python:", summary["python_version"])
    print("SQLite:", summary["sqlite_version"])

    for item in results:

        status = (
            "PASSED"
            if item["passed"]
            else "FAILED"
        )

        print(
            f"{item['task']}: {status}"
        )

    print(
        "Successful commands:",
        summary["successful_commands"],
        "/",
        len(results)
    )

    print("Evidence directory:", EVIDENCE_DIR)

    print(
        "FINAL STATUS:",
        "SUCCESS" if all_passed else "FAILED"
    )

    return 0 if all_passed else 1


if __name__ == "__main__":

    raise SystemExit(main())
