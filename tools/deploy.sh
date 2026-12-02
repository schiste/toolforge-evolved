#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Toolforge update helper for the Python webservice (Flask app in proxy/).
# Every invocation requires an exact SHA; tools/release.py also gates CI and approval.
# Direct invocation alone is not a supported release path.
set -eu

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"

expected_deploy_sha="${TOOLHUB_DEPLOY_EXPECTED_SHA:-}"
if [ -z "$expected_deploy_sha" ]; then
	echo "Refusing deploy: TOOLHUB_DEPLOY_EXPECTED_SHA is required; use tools/release.py." >&2
	exit 1
fi
case "$expected_deploy_sha" in
	*[!0123456789abcdef]*)
		echo "Refusing deploy: TOOLHUB_DEPLOY_EXPECTED_SHA must be a 40-character lowercase Git SHA." >&2
		exit 1
		;;
esac
if [ "${#expected_deploy_sha}" -ne 40 ]; then
	echo "Refusing deploy: TOOLHUB_DEPLOY_EXPECTED_SHA must be a 40-character lowercase Git SHA." >&2
	exit 1
fi

deploy_branch="$(git -C "$REPO_DIR" branch --show-current)"
if [ "$deploy_branch" != "main" ]; then
	echo "Refusing deploy: expected Toolforge checkout on main, found '$deploy_branch'." >&2
	exit 1
fi
if ! deploy_status="$(git -C "$REPO_DIR" status --porcelain)"; then
	echo "Refusing deploy: could not verify Toolforge checkout status." >&2
	exit 1
fi
if [ -n "$deploy_status" ]; then
	echo "Refusing deploy: Toolforge checkout is dirty." >&2
	exit 1
fi

echo "Updating $REPO_DIR ..."
# Carry the original checkout across re-exec for emergency recovery.
deploy_head_before="${TOOLHUB_DEPLOY_HEAD_BEFORE:-$(git -C "$REPO_DIR" rev-parse HEAD)}"
git -C "$REPO_DIR" fetch --no-tags origin refs/heads/main
deploy_remote_head="$(git -C "$REPO_DIR" rev-parse FETCH_HEAD)"
if [ "$deploy_remote_head" != "$expected_deploy_sha" ]; then
	echo "Refusing deploy: expected $expected_deploy_sha but remote main resolved to $deploy_remote_head; the Toolforge checkout was left untouched." >&2
	exit 1
fi
# Merge the checked commit by ID so an unrelated fetch cannot change the target.
git -C "$REPO_DIR" merge --ff-only "$expected_deploy_sha"
deploy_head_after="$(git -C "$REPO_DIR" rev-parse HEAD)"
if [ "$deploy_head_after" != "$expected_deploy_sha" ]; then
	echo "Refusing deploy: expected $expected_deploy_sha but Toolforge main resolved to $deploy_head_after; no migration, build, or restart was run." >&2
	exit 1
fi
deploy_id="$deploy_head_after"
if [ "$deploy_head_before" != "$deploy_head_after" ] && [ "${TOOLHUB_DEPLOY_REEXECUTED:-0}" != "1" ]; then
	echo "Restarting deploy with the updated script ..."
	exec env TOOLHUB_DEPLOY_REEXECUTED=1 TOOLHUB_DEPLOY_HEAD_BEFORE="$deploy_head_before" sh "$REPO_DIR/tools/deploy.sh"
fi

deploy_short="$(printf '%s' "$deploy_id" | cut -c1-12)"
deploy_run_id="$(date -u +%Y%m%dT%H%M%SZ)-$deploy_short"
deployment_log_dir="$HOME/deployment-logs"
mkdir -p "$deployment_log_dir"

# The python webservice runs ~/www/python/src/app.py (symlinked to proxy/).
mkdir -p "$HOME/www/python"
ln -sfn "$REPO_DIR/proxy" "$HOME/www/python/src"
# uWSGI reads this path; symlinking keeps the deployed settings identical to the
# reviewed file rather than something edited in place on the server.
ln -sfn "$REPO_DIR/proxy/uwsgi.ini" "$HOME/www/python/uwsgi.ini"

# Build the production dist/ (best-effort). app.py serves dist/ when present and
# falls back to public_html/ otherwise, so any failure here just means the raw
# source is served (still gzipped at the edge) — never a broken deploy. Toolforge
# has no Node, so we minify CSS with pure-Python rcssmin in the webservice venv.
VENV_PY="$HOME/www/python/venv/bin/python"
# Building dist/ is best-effort: without the venv the raw source is still served,
# which is a supported deployment. The post-deploy smoke check is not optional in
# that path -- it is what decides whether to roll back -- so resolve an interpreter
# for it here. post_deploy_smoke.py imports only the standard library, so the
# system python3 runs it fine. Fail now, before the restart, rather than letting a
# missing command report every raw-source deploy as a smoke failure.
TOOL_PY="$VENV_PY"
if [ ! -x "$TOOL_PY" ]; then
	TOOL_PY="$(command -v python3 || true)"
fi
if [ -z "$TOOL_PY" ]; then
	echo "No Python interpreter available to run the post-deploy smoke check; aborting before restart." >&2
	exit 1
fi
deployment_diagnostics="$HOME/deployment-diagnostics.jsonl"
deploy_started="$(date +%s.%N)"
failure_phase="bootstrap"
release_stage=""
cleanup_release_stage() {
	exit_status=$?
	trap - EXIT
	if [ -n "$release_stage" ]; then
		rm -f "$release_stage"
	fi
	if [ "$exit_status" -ne 0 ] && [ -x "$VENV_PY" ]; then
		deploy_finished="$(date +%s.%N)"
		"$VENV_PY" "$REPO_DIR/tools/deployment_diagnostics.py" --output "$deployment_diagnostics" --deployment "$deploy_id" --stage deploy --status failed --started "$deploy_started" --finished "$deploy_finished" --failure-phase "$failure_phase" || true
	fi
	exit "$exit_status"
}
trap cleanup_release_stage EXIT

# Run a Python script with the tool's environment (TOOLHUB_DB_URL, OAuth
# secrets, ...). One-off Jobs provide a bounded lifecycle and durable logs;
# interactive webservice shells can lose their attach stream while the pod
# continues, leaving a deploy unable to determine the real exit status.
run_with_tool_env() {
	_step="$1"
	_command="$2"
	_mem="${3:-}"
	_out="$HOME/${_step}-deploy.out"
	_err="$HOME/${_step}-deploy.err"
	_started="$(date +%s.%N)"
	rm -f "$_out" "$_err"
	# `exec` for the same reason every command in jobs.yaml carries it: the jobs
	# framework wraps this string in a shell that owns PID 1, and Kubernetes
	# signals only PID 1. Without it a step that runs past --wait is killed
	# outright instead of being asked to stop, and a migration is the worst
	# possible thing to cut off mid-statement. Callers pass a script path and
	# flags only, so there is nothing here that still needs a shell.
	set -- --wait 900 --image python3.13 --filelog \
		-o "$_out" -e "$_err" \
		--command "exec $VENV_PY $_command" \
		"${_step}-deploy"
	if [ -n "$_mem" ]; then
		set -- --mem "$_mem" "$@"
	fi
	if toolforge jobs run "$@"; then
		cat "$_out" 2>/dev/null || true
		cat "$_err" 2>/dev/null >&2 || true
		_finished="$(date +%s.%N)"
		"$VENV_PY" "$REPO_DIR/tools/deployment_diagnostics.py" --output "$deployment_diagnostics" --deployment "$deploy_id" --stage "$_step" --status completed --started "$_started" --finished "$_finished" --metrics-file "$_out" || true
		return 0
	fi
	cat "$_out" 2>/dev/null || true
	cat "$_err" 2>/dev/null >&2 || true
	_finished="$(date +%s.%N)"
	"$VENV_PY" "$REPO_DIR/tools/deployment_diagnostics.py" --output "$deployment_diagnostics" --deployment "$deploy_id" --stage "$_step" --status failed --started "$_started" --finished "$_finished" --metrics-file "$_err" --failure-phase "$_step" || true
	return 1
}

if [ -x "$VENV_PY" ]; then
	# Keep the venv in sync with requirements BEFORE restarting: a pull that adds
	# a dependency (e.g. SQLAlchemy) would otherwise restart into ImportError.
	# Under `set -eu` a failed install aborts the deploy while the old process
	# keeps serving — loud failure, no broken restart.
	echo "Syncing Python dependencies ..."
	"$VENV_PY" -m pip install -q -r "$REPO_DIR/proxy/requirements.txt"
	# Row-level migrations, once, BEFORE the restart. Schema setup inside the
	# webservice is DDL-only on purpose: a migration proportional to table size
	# would otherwise run in every worker on every restart, blocking them from
	# serving. Under `set -eu` a failure aborts the deploy while the old process
	# keeps serving.
	#
	# Run inside a webservice shell, not here: Toolforge injects the tool's
	# environment (TOOLHUB_DB_URL and friends) into webservice and job pods
	# only. A DB step run directly from this script reads no TOOLHUB_DB_URL,
	# falls back to the repo-local SQLite file, and reports success having
	# touched nothing real. --require-configured-db makes that fail loudly.
	echo "Running data migrations ..."
	failure_phase="migrate"
	# Give the populated production migration headroom above Toolforge's 512Mi default.
	run_with_tool_env migrate "$REPO_DIR/proxy/migrate.py --require-configured-db" 1Gi
	echo "Publishing the reviewed Toolhub Discovery skill ..."
	failure_phase="skill-publish"
	skill_digest="db5bd6e87da7f17391066f4074ce21ce1f19f278579b19dca4b9ada5ba040e68"
	run_with_tool_env skill-publish "$REPO_DIR/proxy/publish_skill.py --repo-dir $REPO_DIR --root skills/toolhub-discovery --source https://github.com/schiste/toolhub-evolved --revision $expected_deploy_sha --approve-digest $skill_digest --reviewer toolhub-evolved-release --require-configured-db"
	echo "Building production dist/ ..."
	failure_phase="build"
	_build_started="$(date +%s.%N)"
	"$VENV_PY" -m pip install -q rcssmin==1.2.2 >/dev/null 2>&1 || true
	release_stage="$(mktemp /tmp/toolhub-evolved-deployment.XXXXXX)"
	"$VENV_PY" "$REPO_DIR/tools/record_deployment.py" --prepare --public-output "$release_stage"
	"$VENV_PY" "$REPO_DIR/tools/build_dist.py" --deployment-manifest "$release_stage"
	"$VENV_PY" -c "from pathlib import Path; import sys; path = (Path('$REPO_DIR') / 'dist/data/deployments.json').resolve(); print(f'  release manifest: {path}'); sys.exit('release manifest missing after dist build') if not path.is_file() or path.stat().st_size == 0 else None"
	_build_finished="$(date +%s.%N)"
	"$VENV_PY" "$REPO_DIR/tools/deployment_diagnostics.py" --output "$deployment_diagnostics" --deployment "$deploy_id" --stage build --status completed --started "$_build_started" --finished "$_build_finished" || true
	# Same reason as the migration above: without the tool environment this
	# warmed a repo-local SQLite file and reported "warmed=13" while the
	# configured shared cache stayed cold.
	echo "Prewarming shared API cache ..."
	run_with_tool_env cache-prewarm "$REPO_DIR/proxy/cache_invalidation.py" || echo "  prewarm skipped"
else
	echo "Webservice venv not found; serving raw source (dist/ not built)."
fi

echo "Restarting webservice ..."
failure_phase="restart"
restart_started="$(date +%s.%N)"
restart_status=0
set +e
if webservice status >/dev/null 2>&1; then
	webservice restart
	restart_status=$?
else
	webservice python3.13 start
	restart_status=$?
fi
set -e
if [ "$restart_status" -ne 0 ]; then
	echo "Restart command returned $restart_status; checking actual service health before failing ..." >&2
fi

TOOL_NAME="$(whoami | sed 's/^tools\.//')"
BASE_URL="https://$TOOL_NAME.toolforge.org"

# A path the build did not produce is not a 404: app.py answers any unknown
# path with index.html and a 200 so client-side routes resolve on a cold URL.
# `curl -f` therefore succeeds against a JS URL that does not exist, which is
# how the probes below kept passing after bundling moved every one of them. The
# content type is what actually distinguishes the asset from the SPA shell.
probe_js() {
	case "$(curl -fsS -o /dev/null -w '%{content_type}' "$1")" in
	*javascript*) return 0 ;;
	*) return 1 ;;
	esac
}

# The entry bundle, a chunk shared between several routes, and two routes only a
# dynamic import reaches — the same spread the per-module probes covered before
# the build started concatenating them. Which shared chunks exist depends on how
# the routes divide the code between them (tools/bundle_modules.py groups shared
# modules by the routes that want them), so the shared name is read out of the
# build instead of being spelled here and left to rot when the split shifts.
probe_urls="$BASE_URL/bundle/app.js"
for candidate in "$REPO_DIR"/dist/bundle/shared-*.js "$REPO_DIR"/dist/bundle/common.js; do
	if [ -f "$candidate" ]; then
		probe_urls="$probe_urls $BASE_URL/bundle/$(basename "$candidate")"
		break
	fi
done
probe_urls="$probe_urls $BASE_URL/bundle/route-views-statistics.js"
probe_urls="$probe_urls $BASE_URL/bundle/route-views-experiments.js"

echo "Waiting for webservice to serve the app ..."
attempt=1
ready=0
while [ "$attempt" -le 30 ]; do
	if curl -fsS -o /dev/null "$BASE_URL/"; then
		ready=1
		for url in $probe_urls; do
			probe_js "$url" || {
				ready=0
				break
			}
		done
		[ "$ready" -eq 1 ] && break
	fi
	sleep 2
	attempt=$((attempt + 1))
done

report_emergency_recovery_guidance() {
	echo "Pre-deploy SHA (recovery reference only): $deploy_head_before" >&2
	echo "Do not restore it directly. Stop and escalate to the responsible operator; this helper does not define an emergency restoration procedure." >&2
}

if [ "$ready" -ne 1 ]; then
	echo "Webservice did not become healthy after restart; current status:" >&2
	webservice status >&2 || true
	echo "Rollback criterion met: the app shell or a required bundle is unavailable." >&2
	report_emergency_recovery_guidance
	exit 1
fi

echo "Verifying production API contracts ..."
failure_phase="smoke"
if ! "$TOOL_PY" "$REPO_DIR/tools/post_deploy_smoke.py" --base-url "$BASE_URL"; then
	echo "Rollback criterion met: a production API or MCP skill smoke check failed." >&2
	echo "Deployment diagnostics: $deployment_diagnostics" >&2
	report_emergency_recovery_guidance
	exit 1
fi
restart_finished="$(date +%s.%N)"
restart_result="completed"
if [ "$restart_status" -ne 0 ]; then
	restart_result="recovered"
fi
if [ -x "$VENV_PY" ]; then
	"$VENV_PY" "$REPO_DIR/tools/deployment_diagnostics.py" --output "$deployment_diagnostics" --deployment "$deploy_id" --stage restart --status "$restart_result" --started "$restart_started" --finished "$restart_finished" || true
fi

echo "Prewarming derived Evolved endpoints ..."
failure_phase="prewarm"
# The landing page is one composed payload; warm it so the first visitor after a
# deploy reads a cached row instead of paying for the composition.
if ! curl -fsS --max-time 60 -o /dev/null "$BASE_URL/v1/home/"; then
	echo "  home prewarm skipped" >&2
fi
if ! curl -fsS --max-time 30 -o /dev/null "$BASE_URL/v1/graph/"; then
	echo "  graph prewarm skipped" >&2
fi
if ! curl -fsS --max-time 30 -o /dev/null "$BASE_URL/v1/tools/summaries/?names=toolforge-toolhub-evolved"; then
	echo "  tool summary prewarm skipped" >&2
fi
# Coverage walks every projection's provenance, so a cold build is far heavier
# than the composed payloads above and does not fit in a visitor's request. The
# refresh job keeps it warm afterwards; this covers the window where nothing has
# been stored yet, which is every deploy that introduces or resets the snapshot
# key -- the first ship of /data-layer served an error page for exactly that
# reason. Skipping stays non-fatal: a slow prewarm must not fail a release.
if ! curl -fsS --max-time 180 -o /dev/null "$BASE_URL/v1/coverage/"; then
	echo "  coverage prewarm skipped" >&2
fi

if [ -n "$release_stage" ]; then
	failure_phase="promote"
	echo "Recording successful deployment ..."
	"$VENV_PY" "$REPO_DIR/tools/record_deployment.py" --promote "$release_stage"
fi

echo "Loading scheduled jobs ..."
failure_phase="jobs"
toolforge jobs load "$REPO_DIR/jobs.yaml"
for retired_job in account-sync toolforge-account-sync catalog-snapshot; do
	if toolforge jobs show "$retired_job" >/dev/null 2>&1; then
		echo "Retiring superseded schedule $retired_job ..."
		toolforge jobs delete "$retired_job"
	fi
done

# `jobs load` recreates a job only when its *definition* changes, so a
# continuous job whose code changed keeps running the modules it imported at
# pod start: repository-analysis served pre-fix code for 20 minutes after the
# deploy that shipped its fix, while every scheduled job picked the same commit
# up on its next tick, because each tick gets a fresh pod. Restart them here.
#
# Unconditional, for two reasons. The head comparison at the top of this script
# cannot answer "did this job's code change" -- the re-exec leaves before equal
# to after in the process that reaches this point -- and a worker imports far
# more than the files its command names. More importantly, a deploy that died
# after the pull is exactly when a worker is stale, and that is the run whose
# second attempt a conditional restart would skip.
#
# A bounce is cheap for these workers by design; jobs.yaml says as much for the
# scanner, which stamps its attempt before cloning so an interrupted tool sorts
# to the back rather than being reselected first on every restart.
#
# A failed restart warns instead of aborting: the webservice is already live and
# the release already promoted, so exiting here reports a failure it cannot
# undo. Nothing retries a missed restart, so the warning carries the command
# that finishes the job.
echo "Restarting continuous jobs ..."
for continuous_job in $(sh "$REPO_DIR/tools/continuous_jobs.sh" "$REPO_DIR/jobs.yaml"); do
	if toolforge jobs restart "$continuous_job" >/dev/null 2>&1; then
		echo "  restarted $continuous_job"
	else
		echo "  could not restart $continuous_job; it is still running pre-deploy code. Run: toolforge jobs restart $continuous_job" >&2
	fi
done

if [ -x "$VENV_PY" ]; then
	echo "Queuing last-good projection refresh ..."
	projection_out="$deployment_log_dir/projection-refresh-$deploy_run_id.out"
	projection_err="$deployment_log_dir/projection-refresh-$deploy_run_id.err"
	# `exec` so the refresh itself is PID 1 and receives the stop signal; see
	# run_with_tool_env above for why the wrapper shell would otherwise eat it.
	if toolforge jobs run --image python3.13 --filelog \
		-o "$projection_out" -e "$projection_err" \
		--command "exec $VENV_PY $REPO_DIR/proxy/projection_refresh.py" \
		projection-refresh-deploy; then
		ln -sfn "$projection_out" "$HOME/projection-refresh-deploy.out"
		ln -sfn "$projection_err" "$HOME/projection-refresh-deploy.err"
		echo "  projection logs: $projection_out and $projection_err"
	else
		echo "  projection refresh could not be queued; the scheduled job will retry" >&2
	fi
fi

if [ -x "$VENV_PY" ]; then
	deploy_finished="$(date +%s.%N)"
	"$VENV_PY" "$REPO_DIR/tools/deployment_diagnostics.py" --output "$deployment_diagnostics" --deployment "$deploy_id" --stage deploy --status completed --started "$deploy_started" --finished "$deploy_finished" || true
fi
echo "Done. $BASE_URL/"
