# SPDX-License-Identifier: GPL-3.0-or-later
"""The rollback target a failed deploy prints must survive the script's re-exec.

tools/deploy.sh fast-forwards to the approved SHA and re-execs the updated
copy of itself so the rest of the deploy runs the reviewed script rather than the
one that was on disk when the operator typed the command. That re-exec is also
the moment the pre-deploy SHA can be lost: the second process starts over from
the top, and `git rev-parse HEAD` now answers with the commit that was just
checked out. A smoke failure would then tell the operator to restore the very commit
that is breaking production, which docs/RUNBOOK.md promises it will not do.

The prologue is exercised here for real -- the copy under test is the shipped
file, truncated after the re-exec block and told to print what it decided --
with a stub `git` whose `merge` actually moves HEAD, because that is the only
case in which the two processes disagree.
"""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "tools" / "deploy.sh"
BEFORE_SHA = "1111111111111111111111111111111111111111"
AFTER_SHA = "2222222222222222222222222222222222222222"


def _prologue(tmp_path: Path) -> Path:
    """The shipped script cut off after the re-exec, reporting its decision."""
    source = DEPLOY.read_text()
    marker = 'deploy_short="'
    assert marker in source, "deploy.sh prologue no longer ends where this test cuts it"
    tools = tmp_path / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    script = tools / "deploy.sh"
    body = source[: source.index(marker)]
    script.write_text(f'{body}echo "ROLLBACK_TARGET=$deploy_head_before"\necho "DEPLOYED=$deploy_head_after"\n')
    return script


def _stub_git(tmp_path: Path) -> Path:
    """A `git` whose fetch resolves upstream and whose merge moves HEAD."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    head = tmp_path / "head"
    head.write_text(BEFORE_SHA)
    stub = bin_dir / "git"
    stub.write_text(
        # Match the subcommand, never the whole argument string: the repository
        # path is in there too, and a tmp directory named after this test would
        # otherwise make every `rev-parse` look like a `merge`.
        "#!/bin/sh\n"
        f'head_file="{head}"\n'
        '[ "$1" = "-C" ] && shift 2\n'
        'case "$1" in\n'
        '  fetch) exit 0 ;;\n'
        '  merge) printf %s "$3" > "$head_file" ;;\n'
        '  branch) printf "%s\\n" "${DEPLOY_TEST_BRANCH:-main}" ;;\n'
        '  status)\n'
        '    if [ "${DEPLOY_TEST_STATUS_FAIL:-0}" = "1" ]; then exit 128; fi\n'
        '    if [ "${DEPLOY_TEST_DIRTY:-0}" = "1" ]; then printf "%s\\n" " M tracked"; fi\n'
        '    exit 0 ;;\n'
        f'  rev-parse) if [ "$2" = FETCH_HEAD ]; then printf "%s\\n" "{AFTER_SHA}"; else cat "$head_file"; fi ;;\n'
        "esac\n"
    )
    stub.chmod(0o755)
    return bin_dir


def _run(tmp_path: Path) -> dict[str, str]:
    script = _prologue(tmp_path)
    env = {"PATH": f"{_stub_git(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), "TOOLHUB_DEPLOY_EXPECTED_SHA": AFTER_SHA}
    result = subprocess.run(["sh", str(script)], capture_output=True, text=True, env=env, timeout=60, check=True)
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line and line[0].isupper())


def test_a_fast_forward_that_moves_head_still_reports_the_pre_deploy_commit(tmp_path: Path) -> None:
    reported = _run(tmp_path)

    assert reported["DEPLOYED"] == AFTER_SHA
    assert reported["ROLLBACK_TARGET"] == BEFORE_SHA, "the re-exec lost the pre-deploy SHA"


def test_the_second_process_is_the_one_that_could_lose_it(tmp_path: Path) -> None:
    """Guard the guard: if the re-exec stopped happening, the test above would
    pass for the wrong reason -- a single process never had the SHA to lose."""
    script = _prologue(tmp_path)
    env = {"PATH": f"{_stub_git(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), "TOOLHUB_DEPLOY_EXPECTED_SHA": AFTER_SHA}
    result = subprocess.run(["sh", str(script)], capture_output=True, text=True, env=env, timeout=60, check=True)

    assert "Restarting deploy with the updated script" in result.stdout
    assert result.stdout.count("Updating ") == 2


def _run_with_expected_sha(
    tmp_path: Path, expected_sha: str, **extra_env: str
) -> subprocess.CompletedProcess[str]:
    """Exercise the shipped deploy prologue with an exact revision guard."""
    script = _prologue(tmp_path)
    env = {"PATH": f"{_stub_git(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path), "TOOLHUB_DEPLOY_EXPECTED_SHA": expected_sha}
    env.update(extra_env)
    return subprocess.run(["sh", str(script)], capture_output=True, text=True, env=env, timeout=60, check=False)


def test_missing_expected_sha_fails_closed_before_fetch(tmp_path: Path) -> None:
    script = _prologue(tmp_path)
    env = {"PATH": f"{_stub_git(tmp_path)}:/usr/bin:/bin", "HOME": str(tmp_path)}

    result = subprocess.run(["sh", str(script)], capture_output=True, text=True, env=env, timeout=60, check=False)

    assert result.returncode == 1
    assert "TOOLHUB_DEPLOY_EXPECTED_SHA is required" in result.stderr
    assert (tmp_path / "head").read_text() == BEFORE_SHA, "missing SHA moved the checkout"
    assert "Restarting deploy with the updated script" not in result.stdout


def test_expected_sha_mismatch_aborts_before_reexecuting_the_new_revision(tmp_path: Path) -> None:
    result = _run_with_expected_sha(tmp_path, BEFORE_SHA)

    assert result.returncode == 1
    assert "Refusing deploy: expected" in result.stderr
    assert "Restarting deploy with the updated script" not in result.stdout


def test_remote_advance_does_not_change_the_deployment_checkout(tmp_path: Path) -> None:
    upstream = tmp_path / "upstream"
    checkout = tmp_path / "checkout"
    script = _prologue(upstream)

    def git(repo: Path, *args: str) -> str:
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True, timeout=30).strip()

    git(upstream, "init", "-b", "main")
    git(upstream, "config", "user.name", "Deployment test")
    git(upstream, "config", "user.email", "test@example.invalid")
    git(upstream, "add", "tools/deploy.sh")
    git(upstream, "commit", "-m", "Approved release")
    approved = git(upstream, "rev-parse", "HEAD")
    git(tmp_path, "clone", str(upstream), str(checkout))
    script.write_text(script.read_text() + "# A newer, unapproved release\n")
    git(upstream, "commit", "-am", "Advance main after approval")

    result = subprocess.run(
        ["sh", str(checkout / "tools" / "deploy.sh")],
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TOOLHUB_DEPLOY_EXPECTED_SHA": approved},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 1, result.stderr
    assert "Refusing deploy: expected" in result.stderr
    assert git(checkout, "rev-parse", "HEAD") == approved
    assert (checkout / "tools" / "deploy.sh").read_text() != script.read_text()


def test_expected_sha_must_be_a_full_lowercase_git_sha_before_fetch(tmp_path: Path) -> None:
    result = _run_with_expected_sha(tmp_path, "not-a-sha")

    assert result.returncode == 1
    assert "must be a 40-character lowercase Git SHA" in result.stderr
    assert "Restarting deploy with the updated script" not in result.stdout
    assert (tmp_path / "head").read_text() == BEFORE_SHA, "invalid approval SHA moved the checkout"


def test_expected_sha_survives_the_script_reexec(tmp_path: Path) -> None:
    result = _run_with_expected_sha(tmp_path, AFTER_SHA)

    assert result.returncode == 0, result.stderr
    assert "Restarting deploy with the updated script" in result.stdout
    assert f"DEPLOYED={AFTER_SHA}" in result.stdout
    assert f"ROLLBACK_TARGET={BEFORE_SHA}" in result.stdout


def test_expected_sha_requires_main_branch_before_fetch(tmp_path: Path) -> None:
    result = _run_with_expected_sha(tmp_path, AFTER_SHA, DEPLOY_TEST_BRANCH="release")

    assert result.returncode == 1
    assert "expected Toolforge checkout on main" in result.stderr
    assert (tmp_path / "head").read_text() == BEFORE_SHA, "non-main checkout moved the checkout"


def test_expected_sha_requires_clean_checkout_before_fetch(tmp_path: Path) -> None:
    result = _run_with_expected_sha(tmp_path, AFTER_SHA, DEPLOY_TEST_DIRTY="1")

    assert result.returncode == 1
    assert "checkout is dirty" in result.stderr
    assert (tmp_path / "head").read_text() == BEFORE_SHA, "dirty checkout moved the checkout"


def test_git_status_failure_fails_closed_before_fetch(tmp_path: Path) -> None:
    result = _run_with_expected_sha(tmp_path, AFTER_SHA, DEPLOY_TEST_STATUS_FAIL="1")

    assert result.returncode != 0
    assert "could not verify Toolforge checkout status" in result.stderr
    assert (tmp_path / "head").read_text() == BEFORE_SHA, "status failure moved the checkout"


def test_migration_job_requests_one_gib_of_memory(tmp_path: Path) -> None:
    source = DEPLOY.read_text()
    function_start = source.index("run_with_tool_env() {")
    function_end = source.index("\n}\n\nif [ -x \"$VENV_PY\" ]; then", function_start) + 2
    function = source[function_start:function_end]
    migration_call = next(
        line.strip()
        for line in source.splitlines()
        if line.strip().startswith("run_with_tool_env migrate ")
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    toolforge_args = tmp_path / "toolforge-args"
    toolforge = bin_dir / "toolforge"
    toolforge.write_text(
        "#!/bin/sh\n"
        "printf \"%s\\n\" \"$@\" >> \"$TOOLFORGE_ARGS\"\n"
    )
    toolforge.chmod(0o755)
    fake_python = bin_dir / "python"
    fake_python.write_text("#!/bin/sh\nexit 0\n")
    fake_python.chmod(0o755)

    wrapper = tmp_path / "run-migration.sh"
    wrapper.write_text("#!/bin/sh\n" + function + "\n" + migration_call + "\n")
    wrapper.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TOOLFORGE_ARGS": str(toolforge_args),
        "VENV_PY": str(fake_python),
        "REPO_DIR": str(tmp_path),
        "deployment_diagnostics": str(tmp_path / "deployment-diagnostics.jsonl"),
        "deploy_id": "test-deploy",
    }

    result = subprocess.run(
        ["sh", str(wrapper)], capture_output=True, text=True, env=env, timeout=30, check=False
    )

    assert result.returncode == 0, result.stderr
    args = toolforge_args.read_text().splitlines()
    memory_index = args.index("--mem")
    assert args[memory_index + 1] == "1Gi"
    assert args[-1] == "migrate-deploy"
    command = args[args.index("--command") + 1]
    assert "migrate.py --require-configured-db" in command


def test_failed_deploy_guidance_treats_predeploy_sha_as_reference_only() -> None:
    source = DEPLOY.read_text()
    marker = "report_emergency_recovery_guidance() {"
    assert marker in source, "post-restart failures need one shared recovery instruction"
    start = source.index(marker)
    end = source.index("\n}", start) + 2
    guidance = source[start:end]
    result = subprocess.run(
        ["sh", "-c", f"deploy_head_before={BEFORE_SHA}\n{guidance}\nreport_emergency_recovery_guidance"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    assert result.returncode == 0
    assert "recovery reference only" in result.stderr
    assert f"Pre-deploy SHA (recovery reference only): {BEFORE_SHA}" in result.stderr
    assert "Do not restore it directly" in result.stderr
    assert "Stop and escalate to the responsible operator" in result.stderr
    assert "this helper does not define an emergency restoration procedure" in result.stderr
    assert "Restore $deploy_head_before" not in source
    assert source.count("report_emergency_recovery_guidance") == 3, "both post-restart failure paths must use it"
