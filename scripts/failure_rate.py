
import json

from pathlib import Path

from servicemate.tools.reliability import (
    FailureInjector
)


def main():

    total_attempts = 10000

    injector = FailureInjector(
        failure_probability=0.20,
        seed=111
    )

    for _ in range(total_attempts):

        injector.should_fail()

    statistics = injector.statistics()

    failures = statistics[
        "injected_failures"
    ]

    observed_rate = statistics[
        "observed_failure_rate"
    ]

    expected_failures = (
        total_attempts * 0.20
    )

    print("=" * 55)

    print("SERVICEMATE GROUP 111 - V04")

    print("RANDOM FAILURE RATE VERIFICATION")

    print("=" * 55)

    print("Random seed: 111")

    print("Configured failure probability: 20%")

    print("Total attempts:", total_attempts)

    print("Expected failures:", expected_failures)

    print("Observed failures:", failures)

    print(
        "Non-injected attempts:",
        total_attempts - failures
    )

    print(
        f"Observed failure rate: "
        f"{observed_rate * 100:.2f}%"
    )

    # Allow reasonable statistical variation.
    assert 0.18 <= observed_rate <= 0.22

    print("FAILURE RATE TEST PASSED")

    statistics["seed"] = 111

    statistics["expected_failures"] = (
        expected_failures
    )

    statistics["acceptance_range"] = [
        0.18, 0.22
    ]

    evidence_dir = (
        Path(__file__).resolve().parents[1]
        / "evidence"
    )

    evidence_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    output_path = (
        evidence_dir
        / "VA05_failure_rate.json"
    )

    output_path.write_text(
        json.dumps(
            statistics,
            indent=2
        ),
        encoding="utf-8"
    )

    print("Evidence saved:", output_path)


if __name__ == "__main__":

    main()
