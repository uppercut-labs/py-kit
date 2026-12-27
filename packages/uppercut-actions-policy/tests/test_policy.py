"""The rules, each against a workflow that keeps every rule and the smallest change that breaks one."""

from __future__ import annotations

from textwrap import dedent
from typing import Final

import pytest

from uppercut_actions_policy import Finding, Visibility, check_workflow

GOOD: Final[str] = """\
name: Check
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
concurrency:
  group: check-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - run: npm test
"""
JOB: Final[str] = """\
on: push
permissions: {}
jobs:
  build:
    timeout-minutes: 5
    steps:
      - run: make
"""


def broken_rules(text: str, visibility: Visibility = "public") -> list[str]:
    return [finding.rule for finding in check_workflow(text, visibility)]


def with_runner(lines: str) -> str:
    """A small workflow whose only job has these lines."""
    return JOB.replace(
        "    timeout-minutes",
        "".join(f"    {line}\n" for line in dedent(lines).splitlines()) + "    timeout-minutes",
        1,
    )


def test_a_file_that_keeps_every_rule() -> None:
    assert check_workflow(GOOD, "public") == ()


@pytest.mark.parametrize(
    ("before", "after", "rule"),
    [
        ("ubuntu-latest", "ubuntu-latest-16-cores", "larger-runner"),
        ("ubuntu-latest", "macos-15-xlarge", "larger-runner"),
        ("ubuntu-latest", "macos-latest-large", "larger-runner"),
        ("ubuntu-latest", "[self-hosted, macOS]", "self-hosted-in-public"),
        ("ubuntu-latest", "build-box", "unknown-runner"),
        ("ubuntu-latest", "${{ inputs.runner }}", "unknown-runner"),
        ("@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", "@v7", "pinned-action"),
        ("@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", "", "pinned-action"),
        ("@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", "@3d3c42e", "pinned-action"),
        (" # v7.0.1", "", "pinned-action"),
        ("persist-credentials: false", "persist-credentials: true", "checkout-token"),
        ("persist-credentials: false", "fetch-depth: 0", "checkout-token"),
        ("contents: read", "contents: write", "permissions"),
        ("contents: read", "contents: read\n  packages: write", "permissions"),
        ("permissions:\n  contents: read\n", "", "permissions"),
        ("permissions:\n  contents: read\n", "permissions: write-all\n", "permissions"),
        ("    timeout-minutes: 15\n", "", "time-limit"),
        ("  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n", "", "cancel-old-runs"),
        ("    timeout", "    permissions: write-all\n    timeout", "permissions"),
        ("${{ github.event_name == 'pull_request' }}", "false", "cancel-old-runs"),
        ("  push:\n", "  pull_request_target:\n  push:\n", "pull-request-target"),
        ("  push:\n", "  schedule:\n    - cron: '0 6 * * *'\n  push:\n", "schedule"),
        ("npm test", "npm test -- ${{ secrets.API_KEY }}", "secret-in-check"),
        ("npm test", "echo '${{ toJSON(secrets) }}'", "secret-in-check"),
    ],
)
def test_each_rule_catches_its_change(before: str, after: str, rule: str) -> None:
    assert before in GOOD
    assert broken_rules(GOOD.replace(before, after, 1)) == [rule]


def test_the_same_file_breaks_the_policy_in_a_private_repository() -> None:
    assert broken_rules(GOOD, "private") == ["hosted-in-private"]


@pytest.mark.parametrize(
    "label", ["ubuntu-slim", "ubuntu-26.04-arm", "windows-11-vs2026-arm", "macos-26-intel", "xcode-27", "Ubuntu-18.04"]
)
def test_a_public_repository_may_use_standard_runners(label: str) -> None:
    assert broken_rules(with_runner(f"runs-on: {label}")) == []
    assert broken_rules(with_runner(f"runs-on: {label}"), "private") == ["hosted-in-private"]


def test_a_matrix_is_checked_value_by_value() -> None:
    runner: str = """\
        strategy:
          matrix:
            os: [ubuntu-latest, [self-hosted, macOS]]
            include:
              - os: macos-15-xlarge
        runs-on: ${{ matrix.os }}
    """
    assert broken_rules(with_runner(runner), "private") == ["hosted-in-private", "larger-runner"]
    assert sorted(broken_rules(with_runner(runner))) == ["larger-runner", "self-hosted-in-public"]


def test_a_matrix_of_mappings_and_one_that_is_computed() -> None:
    nested: str = """\
        strategy:
          matrix:
            target:
              - {os: windows-latest, arch: x64}
              - {os: ubuntu-latest, arch: x64}
        runs-on: ${{ matrix.target.os }}
    """
    assert broken_rules(with_runner(nested), "private") == ["hosted-in-private", "hosted-in-private"]
    computed: str = """\
        strategy:
          matrix: ${{ fromJSON(needs.plan.outputs.matrix) }}
        runs-on: ${{ matrix.os }}
    """
    assert broken_rules(with_runner(computed)) == ["unknown-runner"]


def test_a_block_list_and_a_group() -> None:
    assert broken_rules(with_runner("runs-on:\n  - self-hosted\n  - linux"), "private") == []
    assert broken_rules(with_runner("runs-on:\n  group: big-machines"), "private") == ["unknown-runner"]
    assert broken_rules(with_runner("runs-on:\n  group: ours\n  labels: [self-hosted, gpu]"), "private") == []


def test_one_self_hosted_job_does_not_hide_a_hosted_one() -> None:
    text: str = (
        with_runner("runs-on: [self-hosted, linux]") + "  site:\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n"
    )
    assert check_workflow(text, "private") == (
        Finding("hosted-in-private", 10, "ubuntu-latest is GitHub's, and this repository is private"),
    )


def test_words_in_comments_and_scripts_are_not_runners() -> None:
    text: str = with_runner("# was runs-on: macos-latest-xlarge\nruns-on: [self-hosted, linux]")
    text = text.replace(
        "- run: make", "- run: |\n          echo 'runs-on: ubuntu-latest'\n          echo uses: x/y@main"
    )
    assert broken_rules(text, "private") == []


def test_only_the_npm_upload_may_use_a_hosted_runner_in_private() -> None:
    upload: str = with_runner("runs-on: ubuntu-latest\npermissions:\n  id-token: write").replace(
        "make", "npm publish ./a.tgz"
    )
    assert broken_rules(upload, "private") == []
    assert broken_rules(upload.replace("      id-token: write", "      contents: read"), "private") == [
        "hosted-in-private"
    ]
    assert broken_rules(upload.replace("npm publish", "npm pack"), "private") == ["hosted-in-private"]


def test_a_job_that_never_runs_uses_no_runner() -> None:
    assert broken_rules(with_runner("if: ${{ false }}\nruns-on: ubuntu-latest"), "private") == []
    assert broken_rules(with_runner("if: github.ref == 'x'\nruns-on: ubuntu-latest"), "private") == [
        "hosted-in-private"
    ]


def test_called_workflows() -> None:
    text: str = "on: push\npermissions: {}\njobs:\n  shared:\n    uses: "
    assert broken_rules(text + "./.github/workflows/check.yml\n") == []
    pinned: str = text + "owner/repo/.github/workflows/x.yml@3d3c42e5aac5ba805825da76410c181273ba90b1 # v1\n"
    assert broken_rules(pinned) == ["unknown-runner"]


def test_an_action_from_a_container_needs_a_digest() -> None:
    step: str = with_runner("runs-on: ubuntu-latest") + "      - uses: docker://alpine"
    assert broken_rules(step + ":3.20\n") == ["pinned-action"]
    assert broken_rules(step + f"@sha256:{'a' * 64} # 3.20\n") == []


def test_job_permissions_and_groups_count_when_every_job_has_them() -> None:
    text: str = GOOD.replace("permissions:\n  contents: read\n", "")
    assert broken_rules(text.replace("    timeout", "    permissions:\n      pages: write\n    timeout")) == []
    group: str = GOOD[GOOD.index("concurrency:") : GOOD.index("jobs:")]
    own: str = "    concurrency:\n      group: x\n      cancel-in-progress: true\n    timeout"
    assert broken_rules(GOOD.replace(group, "").replace("    timeout", own)) == []


def test_the_token_of_the_run_is_not_a_secret_in_a_check() -> None:
    assert broken_rules(GOOD.replace("npm test", "gh pr view ${{ secrets.GITHUB_TOKEN }}")) == []
    assert broken_rules(GOOD.replace("npm test", "echo secrets.txt")) == []


def test_handing_every_secret_to_another_workflow_uses_them() -> None:
    called: str = GOOD + "  shared:\n    uses: ./.github/workflows/shared.yml\n    secrets: inherit\n"
    assert broken_rules(called) == ["secret-in-check"]
    assert broken_rules(called.replace("    secrets: inherit\n", "")) == []


def test_an_exception_needs_a_known_rule_and_a_reason() -> None:
    runner: str = "      - uses: actions/setup-node@v7"
    base: str = with_runner("runs-on: ubuntu-latest")
    assert broken_rules(f"{base}{runner}\n") == ["pinned-action"]
    assert (
        broken_rules(f"{base}{runner} # actions-policy: allow pinned-action, this repository tests the newest one\n")
        == []
    )
    assert broken_rules(f"{base}      # actions-policy: allow pinned-action, tests the newest one\n{runner}\n") == []
    assert broken_rules(f"{base}{runner} # actions-policy: allow pinned-action\n") == ["allow-reason", "pinned-action"]
    assert broken_rules(f"{base}{runner} # actions-policy: allow pins, why not\n") == ["allow-reason", "pinned-action"]
    assert broken_rules(f"{base}{runner} # actions-policy: allow schedule, not this rule\n") == ["pinned-action"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "jobs: [\n",
        "just words",
        "on: push\n",
        "on: push\njobs: {}\n",
        GOOD.replace("on:\n  pull_request:\n  push:\n    branches: [main]\n", ""),
        GOOD.replace("    timeout-minutes: 15\n", "    timeout-minutes: 15\n    timeout-minutes: 20\n"),
        "on: push\njobs: &jobs\n  again: *jobs\n",
        "on: push\npermissions: {}\njobs:\n  build: nothing\n",
        "a: 1\n--- \nb: 2\n",
        "on: \x07push\n",
    ],
)
def test_a_file_that_is_not_a_workflow_never_passes(text: str) -> None:
    assert "unreadable" in broken_rules(text)
