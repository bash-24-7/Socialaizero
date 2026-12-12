#!/data/data/com.termux/files/usr/bin/bash
# Idempotent Termux:Boot entry point for the SocialAI Zero supervisor.
# It waits for the AutoX accessibility transport before starting one supervisor
# and intentionally relies on the supervisor's startup grace/no-catch-up rules.
# It never executes missed triggers and never publishes directly.
#
# Fail-safe default: production requires BOTH a valid, expiring authorization
# record in the operator's private home AND an explicit boot-intent marker or
# flag. Neither the marker nor the environment flag can authorize production by
# itself. The default remains an isolated probe-only, dry-run, one-shot check.
set -u

: "${PREFIX:=/data/data/com.termux/files/usr}"
export PATH="$PREFIX/bin:${PATH:-/system/bin}"
: "${HOME:?HOME must be set}"

# Boot authorization selects the production supervisor only. It never grants
# live-publication authority, and an ambient flag must not leak into either
# production or probe launches.
unset SOCIALAI_LIVE_PUBLISHING_AUTHORIZED

PROJECT="${SOCIALAI_ZERO_DIR:-$HOME/SocialAI-Zero}"
BOOT_AUTHORIZATION="$HOME/.config/socialai-zero/boot-authorization.json"
BOOT_INTENT_MARKER="$PROJECT/output/analysis/ENABLE_PRODUCTION_SUPERVISOR_BOOT"
cd "$PROJECT" || exit 1

if ! command -v python >/dev/null 2>&1; then
    echo "BOOT_BLOCKED_PYTHON_UNAVAILABLE" >&2
    exit 4
fi

mkdir -p output/analysis

BOOT_LOG="output/analysis/termux_boot.log"
BOOT_META="output/analysis/termux_boot_metadata.json"
BOOT_ID="$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unknown)"
NOW="$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)"
printf '%s BOOT_HANDOFF_STARTED boot_id=%s project=%s\n' \
    "$NOW" "$BOOT_ID" "$PROJECT" >> "$BOOT_LOG"

python - "$BOOT_META" "$BOOT_ID" "$NOW" "BOOT_HANDOFF_STARTED" "TERMUX_BOOT_INVOCATION" <<'PY'
import json, sys
from pathlib import Path
path, boot_id, now, status, reason = sys.argv[1:6]
p = Path(path)
prev = {}
try:
    prev = json.loads(p.read_text(encoding='utf-8'))
except Exception:
    prev = {}
if not isinstance(prev, dict):
    prev = {}
reason_value = reason
if prev.get('boot_id') == boot_id and prev.get('reason'):
    reason_value = prev.get('reason')
payload = {
    'schema_version': 2,
    'status': status,
    'reason': reason_value,
    'boot_id': boot_id,
    'recorded_at': now,
    'previous_boot_id': prev.get('boot_id'),
    'previous_status': prev.get('status'),
    'idempotent_reentry': prev.get('boot_id') == boot_id,
}
p.parent.mkdir(parents=True, exist_ok=True)
tmp = p.with_suffix('.json.tmp')
tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
tmp.replace(p)
PY

# Evaluate both independent production prerequisites without logging the
# authorization document or any optional nonce. The validator checks the file
# type, owner, exact mode, schema, scope, operator acknowledgement, and
# timezone-aware validity window. Any error fails closed to probe-only.
BOOT_INTENT_PRESENT=0
if [ "${SOCIALAI_BOOT_PRODUCTION:-0}" = "1" ] || [ -f "$BOOT_INTENT_MARKER" ]; then
    BOOT_INTENT_PRESENT=1
fi

BOOT_DECISION_OUTPUT="$(python - "$BOOT_AUTHORIZATION" "$BOOT_INTENT_PRESENT" <<'PY'
import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

MODEL_VERSION = 1
MODEL_SPEC = {
    "authorization_model": "expiring_authorization_record_and_explicit_boot_intent",
    "authorization_record_schema_version": 1,
    "boot_intent_required": True,
    "combination": "all_required",
    "live_publishing_authorized": False,
    "model_version": MODEL_VERSION,
}
MODEL_FINGERPRINT = hashlib.sha256(
    json.dumps(
        MODEL_SPEC, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
).hexdigest()
ALLOWED_KEYS = {
    "schema_version", "scope", "operator_acknowledged", "issued_at",
    "expires_at", "authorization_id", "nonce",
}
SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
MAX_AUTHORIZATION_BYTES = 64 * 1024


def emit(reason, authorization_id=None, authorization_valid=False):
    decision = (
        "production"
        if authorization_valid and intent_present
        else "probe_only"
    )
    values = (
        decision,
        reason,
        authorization_id if authorization_id is not None else "-",
        str(MODEL_VERSION),
        MODEL_FINGERPRINT,
        "1" if intent_present else "0",
    )
    # Fixed reason codes and validated identifiers cannot contain the delimiter.
    sys.stdout.write("|".join(values) + "\n")


authorization_path = Path(sys.argv[1])
intent_present = sys.argv[2] == "1"
reason = "BOOT_AUTHORIZATION_INVALID"
authorization_id = None
authorization_valid = False

try:
    path_stat = authorization_path.lstat()
except FileNotFoundError:
    emit("BOOT_AUTHORIZATION_MISSING")
    raise SystemExit(0)
except OSError:
    emit("BOOT_AUTHORIZATION_UNREADABLE")
    raise SystemExit(0)

if not stat.S_ISREG(path_stat.st_mode):
    emit("BOOT_AUTHORIZATION_NOT_REGULAR_FILE")
    raise SystemExit(0)
if path_stat.st_uid != os.getuid():
    emit("BOOT_AUTHORIZATION_WRONG_OWNER")
    raise SystemExit(0)
if stat.S_IMODE(path_stat.st_mode) != 0o600:
    emit("BOOT_AUTHORIZATION_WRONG_MODE")
    raise SystemExit(0)

flags = os.O_RDONLY
if hasattr(os, "O_NOFOLLOW"):
    flags |= os.O_NOFOLLOW
try:
    descriptor = os.open(str(authorization_path), flags)
except OSError:
    emit("BOOT_AUTHORIZATION_UNREADABLE")
    raise SystemExit(0)

try:
    with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
        opened_stat = os.fstat(stream.fileno())
        if (
            opened_stat.st_dev != path_stat.st_dev
            or opened_stat.st_ino != path_stat.st_ino
            or not stat.S_ISREG(opened_stat.st_mode)
        ):
            emit("BOOT_AUTHORIZATION_CHANGED_DURING_VALIDATION")
            raise SystemExit(0)
        if opened_stat.st_uid != os.getuid():
            emit("BOOT_AUTHORIZATION_WRONG_OWNER")
            raise SystemExit(0)
        if stat.S_IMODE(opened_stat.st_mode) != 0o600:
            emit("BOOT_AUTHORIZATION_WRONG_MODE")
            raise SystemExit(0)
        raw = stream.read(MAX_AUTHORIZATION_BYTES + 1)
except (OSError, UnicodeError):
    emit("BOOT_AUTHORIZATION_UNREADABLE")
    raise SystemExit(0)

if len(raw) > MAX_AUTHORIZATION_BYTES:
    emit("BOOT_AUTHORIZATION_MALFORMED")
    raise SystemExit(0)
try:
    record = json.loads(raw)
except (TypeError, ValueError):
    emit("BOOT_AUTHORIZATION_MALFORMED")
    raise SystemExit(0)
if not isinstance(record, dict):
    emit("BOOT_AUTHORIZATION_MALFORMED")
    raise SystemExit(0)
if set(record) - ALLOWED_KEYS:
    emit("BOOT_AUTHORIZATION_SCHEMA_INVALID")
    raise SystemExit(0)
if record.get("schema_version") != 1 or isinstance(record.get("schema_version"), bool):
    emit("BOOT_AUTHORIZATION_SCHEMA_INVALID")
    raise SystemExit(0)
if record.get("scope") != "production":
    emit("BOOT_AUTHORIZATION_WRONG_SCOPE")
    raise SystemExit(0)
if record.get("operator_acknowledged") is not True:
    emit("BOOT_AUTHORIZATION_NOT_ACKNOWLEDGED")
    raise SystemExit(0)


def parse_timestamp(value):
    if not isinstance(value, str) or not value:
        raise ValueError
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError
    return parsed.astimezone(timezone.utc)


try:
    issued_at = parse_timestamp(record.get("issued_at"))
    expires_at = parse_timestamp(record.get("expires_at"))
except (TypeError, ValueError, OverflowError):
    emit("BOOT_AUTHORIZATION_INVALID_TIMESTAMP")
    raise SystemExit(0)

now = datetime.now(timezone.utc)
if issued_at > now:
    emit("BOOT_AUTHORIZATION_NOT_YET_VALID")
    raise SystemExit(0)
if expires_at <= issued_at:
    emit("BOOT_AUTHORIZATION_INVALID_TIMESTAMP")
    raise SystemExit(0)
if expires_at <= now:
    emit("BOOT_AUTHORIZATION_EXPIRED")
    raise SystemExit(0)

if "authorization_id" in record:
    authorization_id_value = record["authorization_id"]
    if (
        not isinstance(authorization_id_value, str)
        or not SAFE_IDENTIFIER.fullmatch(authorization_id_value)
    ):
        emit("BOOT_AUTHORIZATION_SCHEMA_INVALID")
        raise SystemExit(0)
if "nonce" in record:
    nonce_value = record["nonce"]
    if not isinstance(nonce_value, str) or not 1 <= len(nonce_value) <= 512:
        emit("BOOT_AUTHORIZATION_SCHEMA_INVALID")
        raise SystemExit(0)

authorization_id = record.get("authorization_id")
authorization_valid = True
if not intent_present:
    reason = "BOOT_INTENT_MISSING"
else:
    reason = "BOOT_AUTHORIZATION_VALID"
emit(reason, authorization_id, authorization_valid)
PY
)"

BOOT_DECISION="probe_only"
BOOT_REASON="BOOT_AUTHORIZATION_INVALID"
BOOT_AUTH_ID="-"
BOOT_MODEL_VERSION="1"
BOOT_MODEL_FINGERPRINT="unknown"
BOOT_INTENT_RECORDED="0"
if [ -n "$BOOT_DECISION_OUTPUT" ]; then
    IFS='|' read -r \
        BOOT_DECISION BOOT_REASON BOOT_AUTH_ID BOOT_MODEL_VERSION \
        BOOT_MODEL_FINGERPRINT BOOT_INTENT_RECORDED \
        <<< "$BOOT_DECISION_OUTPUT"
fi

python - "$BOOT_META" "$BOOT_ID" "$NOW" "$BOOT_DECISION" "$BOOT_REASON" \
    "$BOOT_AUTH_ID" "$BOOT_MODEL_VERSION" "$BOOT_MODEL_FINGERPRINT" \
    "$BOOT_INTENT_RECORDED" <<'PY'
import json
import sys
from pathlib import Path

(
    path, boot_id, recorded_at, decision, reason, authorization_id,
    model_version, model_fingerprint, intent_present,
) = sys.argv[1:10]
target = Path(path)
try:
    previous = json.loads(target.read_text(encoding="utf-8"))
except Exception:
    previous = {}
if not isinstance(previous, dict):
    previous = {}
safe_authorization_id = None if authorization_id == "-" else authorization_id
event = {
    "event_type": "BOOT_DECISION",
    "decision": decision,
    "reason": reason,
    "authorization_id": safe_authorization_id,
    "authorization_model_version": int(model_version),
    "authorization_model_fingerprint": model_fingerprint,
    "boot_intent_present": intent_present == "1",
    "recorded_at": recorded_at,
    "boot_id": boot_id,
}
previous.update({
    "decision": decision,
    "authorization_id": safe_authorization_id,
    "authorization_model_version": int(model_version),
    "authorization_model_fingerprint": model_fingerprint,
    "audit_event": event,
})
temporary = target.with_suffix(".json.tmp")
temporary.write_text(
    json.dumps(previous, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
temporary.replace(target)
PY

printf '%s BOOT_DECISION decision=%s reason=%s authorization_id=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)" \
    "$BOOT_DECISION" "$BOOT_REASON" "$BOOT_AUTH_ID" >> "$BOOT_LOG"

# The lock is held for the lifetime of the supervisor process below. A second
# boot invocation therefore exits before doing any device work.
exec 9>output/analysis/termux_boot.lock
if ! flock -n 9; then
    python - "$BOOT_META" "$BOOT_ID" "$NOW" "BOOT_ALREADY_ACTIVE" "IDEMPOTENT_LOCK_HELD" <<'PY'
import json, sys
from pathlib import Path
path, boot_id, now, status, reason = sys.argv[1:6]
p=Path(path)
try:
    prev=json.loads(p.read_text(encoding='utf-8'))
except Exception:
    prev={}
if not isinstance(prev, dict):
    prev={}
prev.update({'status':status,'reason':reason,'boot_id':boot_id,'recorded_at':now,'idempotent_reentry':True})
tmp=p.with_suffix('.json.tmp')
tmp.write_text(json.dumps(prev,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
tmp.replace(p)
PY
    echo "BOOT_ALREADY_ACTIVE"
    exit 2
fi

WAIT_ATTEMPTS="${SOCIALAI_BOOT_WAIT_ATTEMPTS:-20}"
WAIT_DELAY="${SOCIALAI_BOOT_WAIT_DELAY_SECONDS:-15}"
WAIT_OUTPUT="output/analysis/termux_boot_wait.json"
BLOCKER="output/analysis/termux_boot_blocker.json"

if ! python -m android.boot_wait \
        --attempts "$WAIT_ATTEMPTS" --delay "$WAIT_DELAY" \
        > "$WAIT_OUTPUT" 2>&1; then
    # Report the real blocker (Shizuku vs AutoX vs device) instead of
    # hardcoding AUTOX_UNAVAILABLE.
    ERROR_CODE="$(python - "$WAIT_OUTPUT" <<'PY'
import json, sys
try:
    data = json.loads(open(sys.argv[1], encoding='utf-8').read())
except Exception:
    data = {}
code = data.get('error_code') if isinstance(data, dict) else None
print(code or 'DEPENDENCY_UNAVAILABLE')
PY
)"
    python - "$BOOT_META" "$BOOT_ID" "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)" "BOOT_BLOCKED" "$ERROR_CODE" <<'PY'
import json, sys
from pathlib import Path
path, boot_id, now, status, reason = sys.argv[1:6]
p=Path(path)
try:
    prev=json.loads(p.read_text(encoding='utf-8'))
except Exception:
    prev={}
if not isinstance(prev, dict):
    prev={}
prev.update({'status':status,'reason':reason,'boot_id':boot_id,'recorded_at':now})
tmp=p.with_suffix('.json.tmp')
tmp.write_text(json.dumps(prev,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
tmp.replace(p)
PY
    python - "$BLOCKER" "$ERROR_CODE" <<'PY'
import json, sys
from pathlib import Path
error_code = sys.argv[2]
detail = (
    'Shizuku service is not running after reboot. Start the Shizuku app, '
    'enable wireless debugging / authorize Termux (com.termux) in Shizuku '
    'settings, then reboot or re-run the boot script. Supervisor not started.'
)
if error_code == 'SHIZUKU_UNAUTHORIZED':
    detail = (
        'Termux is not authorized to use the running Shizuku service. '
        'Grant Termux authorization in the Shizuku app, then reboot or '
        're-run the boot script. Supervisor not started.'
    )
Path(sys.argv[1]).write_text(
    json.dumps({
        'status': 'BOOT_BLOCKED',
        'error_code': error_code,
        'detail': detail,
    }, ensure_ascii=False) + '\n',
    encoding='utf-8',
)
PY
    printf '%s BOOT_BLOCKED error_code=%s shizuku_not_available supervisor_not_started\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)" \
        "$ERROR_CODE" >> "$BOOT_LOG"
    echo "BOOT_BLOCKED_$ERROR_CODE"
    exit 3
fi

rm -f "$BLOCKER" || true

python - "$BOOT_META" "$BOOT_ID" "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown)" "SUPERVISOR_STARTING" "AUTOX_READY" <<'PY'
import json, sys
from pathlib import Path
path, boot_id, now, status, reason = sys.argv[1:6]
p=Path(path)
try:
    prev=json.loads(p.read_text(encoding='utf-8'))
except Exception:
    prev={}
if not isinstance(prev, dict):
    prev={}
prev.update({'status':status,'reason':reason,'boot_id':boot_id,'recorded_at':now})
tmp=p.with_suffix('.json.tmp')
tmp.write_text(json.dumps(prev,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
tmp.replace(p)
PY

exec >>output/analysis/termux_boot.log 2>&1
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo unknown) SUPERVISOR_LAUNCH_REQUESTED decision=$BOOT_DECISION"

if [ "$BOOT_DECISION" = "production" ]; then
    # The decision is already bound to a valid authorization record and an
    # explicit intent. Boot authorization does not enable live publishing.
    exec bash "$PROJECT/termux_supervisor_launch.sh" \
        --startup-grace 300 --poll-interval 60
fi

# Default (safe): probe-only, dry-run, isolated state. No production scheduling.
SAFE_STATE="$PROJECT/output/analysis/boot_probe_supervisor_state.json"
SAFE_HEARTBEAT="$PROJECT/output/analysis/boot_probe_supervisor_heartbeat.json"
SAFE_REPORT="$PROJECT/output/analysis/boot_probe_supervisor_report.json"
SAFE_LOCK="$PROJECT/output/analysis/boot_probe_supervisor.lock"
exec bash "$PROJECT/termux_supervisor_launch.sh" \
    --probe-only --dry-run --once \
    --startup-grace 300 --poll-interval 60 \
    --state-path "$SAFE_STATE" \
    --heartbeat-path "$SAFE_HEARTBEAT" \
    --report-path "$SAFE_REPORT" \
    --lock-path "$SAFE_LOCK"
