"""Durable, opaque, single-use capabilities for live MBS publication.

A capability is issued by the production orchestrator only after its static
preflight and quota reservation have succeeded.  The capability binds one
publication attempt to all of the following immutable facts:

* candidate id, the canonical candidate-claim digest, and the canonical
  publication-relevant revision digest of the *target* candidate;
* the exact generated-content and selected-caption SHA-256 digests;
* the evidence/research revision digest;
* the exact exported attachment identity;
* the canonical authorized destination identities;
* the current canonical automation-policy fingerprint;
* policy-timezone logical day; and
* canonical authorized Meta Business Suite identity fingerprint.

The whole candidate-store digest is diagnostic only.  It is never part of the
strict binding, so an unrelated change to another candidate cannot invalidate
an issued capability, while any publication-relevant mutation of the target
candidate does.

The durable state contains only those digests and binding metadata.  It never
contains the caption, research/evidence bodies, policy contents, or capability
material.

The raw capability is returned only to the issuer's immediate caller.  The
 durable state stores a SHA-256 digest, never the raw value.  Consumption and
 replay checks compare digests with :func:`hmac.compare_digest`.  Capability
material is never written to logs or included in error messages.

The state is private, atomically replaced and guarded by the shared
cross-process records lock.  A capability can be consumed exactly once; the
same consumed capability may only be re-verified for the already-running
attempt (for example, once more on the final review screen).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import candidate_store
from ai.content_writer import BASE_DIR
from publishing import records_store

DEFAULT_RECORDS_FILE = BASE_DIR / "output" / "publishing" / "publishing_records.json"
DEFAULT_STATE_FILENAME = "publication_capabilities.json"

TOKEN_PREFIX = "sai_pubcap_v1_"
STATE_SCHEMA_VERSION = 3

# Schema version of the canonical publication-relevant candidate revision.
# The revision covers the target candidate only; unrelated candidates in the
# same store are never part of it.
PUBLICATION_REVISION_SCHEMA_VERSION = 1

# Generation-provenance fields that bind the stored content bytes to the
# claim/research/evidence revision that produced them.
GENERATION_PROVENANCE_FIELDS = (
    "content_generation_status",
    "generated_content_path",
    "generated_content_sha256",
    "generated_content_candidate_claim_sha256",
    "generated_content_research_report_sha256",
    "generated_content_evidence_sha256",
    "content_generated_at",
    "content_approval_status",
)
STATUS_ISSUED = "ISSUED"
STATUS_CONSUMED = "CONSUMED"
STATUS_EXPIRED = "EXPIRED"

# The live flow includes AutoX picker work and bounded content refreshes.  A
# 15-minute capability is short-lived, but long enough for one legitimate
# reservation-protected attempt.  The hard maximum prevents an accidental
# week-long authorization.
DEFAULT_TTL_SECONDS = 15 * 60
MAX_TTL_SECONDS = 30 * 60
MAX_STATE_RECORDS = 128

ERROR_CAPABILITY_INVALID = "PUBLICATION_CAPABILITY_INVALID"
ERROR_CAPABILITY_REQUIRED = "PUBLICATION_CAPABILITY_REQUIRED"
ERROR_CAPABILITY_EXPIRED = "PUBLICATION_CAPABILITY_EXPIRED"
ERROR_CAPABILITY_REPLAYED = "PUBLICATION_CAPABILITY_REPLAYED"
ERROR_CAPABILITY_MISMATCH = "PUBLICATION_CAPABILITY_MISMATCH"
ERROR_CAPABILITY_NOT_CONSUMED = "PUBLICATION_CAPABILITY_NOT_CONSUMED"
ERROR_CAPABILITY_ALREADY_ISSUED = "PUBLICATION_CAPABILITY_ALREADY_ISSUED"
ERROR_CAPABILITY_UNAVAILABLE = "PUBLICATION_CAPABILITY_UNAVAILABLE"
ERROR_CAPABILITY_INVALID_BINDING = "PUBLICATION_CAPABILITY_INVALID_BINDING"


class PublicationCapabilityError(RuntimeError):
    """A capability request was rejected without exposing capability material."""

    def __init__(self, error_code):
        self.error_code = str(error_code)
        # Deliberately do not include the token or its digest in the message.
        super().__init__(self.error_code)


def state_path_for(records_file=None):
    """Return the capability-state path associated with a records file."""
    records_file = Path(records_file or DEFAULT_RECORDS_FILE)
    return records_file.with_name(DEFAULT_STATE_FILENAME)


def _resolve_state_path(state_path=None, records_file=None):
    if state_path is not None:
        return Path(state_path)
    return state_path_for(records_file)


def _as_utc(value):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, bool):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError) as error:
            raise PublicationCapabilityError(
                ERROR_CAPABILITY_INVALID_BINDING
            ) from error
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        default=str,
    )


def _token_digest(token):
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def _normalize_sha256(value, *, label):
    digest = str(value or "").strip().lower()
    if len(digest) != 64 or any(
        character not in "0123456789abcdef" for character in digest
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    return digest


def _canonical_digest(value):
    """Return a stable digest without retaining the source value."""
    return hashlib.sha256(
        _canonical_json(value).encode("utf-8")
    ).hexdigest()


def current_policy_binding(now=None):
    """Return the current canonical policy identity and logical day.

    The policy is always re-read from the canonical on-disk location.  A
    caller-provided fingerprint is never treated as the source of truth.
    ``now`` is a clock seam used by the issuer/verifier so the logical day is
    derived from the same policy timezone at every lifecycle checkpoint.
    """
    try:
        import automation_policy
        import logical_day

        policy = automation_policy.load_policy()
        fingerprint = automation_policy.policy_fingerprint(policy)
        destinations = policy.get("destinations")
        if not isinstance(destinations, list):
            raise ValueError("Policy destinations are unavailable.")
        timezone_name = policy["scheduler"]["timezone"]
        day = logical_day.logical_day(now, timezone_name)
    except Exception as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    return {
        "policy_fingerprint": str(fingerprint).lower(),
        "logical_day": str(day),
        "authorized_destinations": list(destinations),
    }


def _reject_nonstandard_json_constant(value):
    raise ValueError(f"Non-standard JSON constant: {value}")


def _file_sha256(path):
    try:
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            return None
        file_stat = path.stat()
        if not stat.S_ISREG(file_stat.st_mode):
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, TypeError, ValueError):
        return None


def candidate_evidence_research_digest(candidate):
    """Return the digest of the candidate's claim/evidence/research revision.

    The research report may be identified by the locked candidate field
    ``research_report_sha256``.  When that field is present it is included
    together with the exact current report-file digest (when available), so
    either a candidate-store mutation or an artifact mutation changes the
    binding.  The canonical candidate-claim digest is verified and included
    as well, so publication cannot detach the evidence from the captured
    author/text identity.  Evidence is represented only by a digest of its
    canonical structured revision.  No source body is returned or persisted.
    """
    return _canonical_digest(_evidence_research_revision(candidate))


def _evidence_research_revision(candidate):
    """Return the canonical claim/evidence/research revision of a candidate.

    The returned mapping contains digests and canonical revision markers
    only; no research or evidence body is retained.
    """
    if not isinstance(candidate, dict):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)

    try:
        claim_digest = candidate_store.candidate_claim_sha256(candidate)
    except (TypeError, ValueError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_INVALID_BINDING
        ) from error
    recorded_claim_digest = candidate.get("candidate_claim_sha256")
    if recorded_claim_digest != claim_digest:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    report_raw = candidate.get("research_report")
    if not isinstance(report_raw, str) or not report_raw.strip():
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    report_path = Path(report_raw).expanduser()
    if not report_path.is_absolute():
        report_path = Path(BASE_DIR) / report_path
    report_file_sha256 = _file_sha256(report_path)
    if report_file_sha256 is None:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)

    declared_report_sha256 = candidate.get("research_report_sha256")
    try:
        declared_report_sha256 = _normalize_sha256(
            declared_report_sha256, label="research_report_sha256"
        )
    except PublicationCapabilityError:
        raise
    if report_file_sha256 != declared_report_sha256:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    try:
        report_document = json.loads(
            report_path.read_text(encoding="utf-8"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except (OSError, UnicodeError, ValueError, TypeError) as error:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING) from error
    if not isinstance(report_document, dict):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    if (
        report_document.get("candidate_id") != candidate.get("candidate_id")
        or report_document.get("candidate_claim_sha256") != claim_digest
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    stored_evidence = candidate.get("evidence_verification")
    if not isinstance(stored_evidence, dict) or not stored_evidence:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    if stored_evidence.get("candidate_claim_sha256") != claim_digest:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)
    if stored_evidence.get("research_report_sha256") != declared_report_sha256:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)
    if (
        candidate.get("research_candidate_id") is not None
        and candidate.get("research_candidate_id")
        != candidate.get("candidate_id")
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    evidence_revision = {
        "candidate_claim_sha256": claim_digest,
        "evidence_verification_status": candidate.get(
            "evidence_verification_status"
        ),
        "evidence_verdict": candidate.get("evidence_verdict"),
        "evidence_verification_sha256": _canonical_digest(stored_evidence),
    }
    research_revision = {
        "candidate_claim_sha256": claim_digest,
        "research_status": candidate.get("research_status"),
        "research_candidate_id": candidate.get("research_candidate_id"),
        "research_sources_count": candidate.get("research_sources_count"),
        "research_report_sha256": declared_report_sha256,
        "research_report_file_sha256": report_file_sha256,
    }
    return {
        "schema_version": 2,
        "candidate_claim_sha256": claim_digest,
        "research": research_revision,
        "evidence": evidence_revision,
    }


def _resolved_content_path(candidate):
    """Return the generated-content path of one candidate (read-only)."""
    raw = candidate.get("generated_content_path")
    if not raw:
        content_paths = candidate.get("content_paths")
        if isinstance(content_paths, dict):
            raw = content_paths.get("full_content")
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = Path(BASE_DIR) / path
    return path


def candidate_publication_revision_digest(candidate, *, content_sha256=None):
    """Return the canonical publication-relevant revision of one candidate.

    The revision binds exactly what a publication attempt depends on for the
    *target* candidate:

    * the canonical candidate-claim digest;
    * the current research report and evidence-verification binding;
    * the exact generated-content bytes; and
    * the generation provenance that ties those bytes to the claim, the
      research revision and the evidence revision.

    Only the target candidate is represented, so an unrelated change to
    another candidate in the same store never changes this digest, while any
    publication-relevant mutation of the target candidate does.

    ``content_sha256`` may be supplied by a caller that has already hashed
    the exact content file; otherwise the digest is computed from the
    candidate's generated-content path.
    """
    if not isinstance(candidate, dict):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)

    revision = _evidence_research_revision(candidate)

    if content_sha256 is None:
        content_path = _resolved_content_path(candidate)
        content_sha256 = _file_sha256(content_path) if content_path else None
    if not content_sha256:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    content_sha256 = _normalize_sha256(content_sha256, label="content_sha256")

    generation = {
        field: candidate.get(field)
        for field in GENERATION_PROVENANCE_FIELDS
    }
    return _canonical_digest({
        "schema_version": PUBLICATION_REVISION_SCHEMA_VERSION,
        "candidate_id": str(candidate.get("candidate_id") or ""),
        "candidate_claim_sha256": revision["candidate_claim_sha256"],
        "evidence_research_sha256": _canonical_digest(revision),
        "research": revision["research"],
        "evidence": revision["evidence"],
        "content_sha256": content_sha256,
        "generation": generation,
    })


def _opaque_digest_equal(stored_digest, supplied_digest):
    """Compare opaque-token digests in constant time."""
    stored = str(stored_digest or "").encode("utf-8")
    supplied = str(supplied_digest or "").encode("utf-8")
    return hmac.compare_digest(stored, supplied)


def _normalize_attachment(identity, *, allow_content_mismatch=False):
    """Return one JSON-stable, currently observed attachment identity.

    At issuance the declared filename/hash/dimensions must equal the bytes on
    disk.  During consumption and verification they are retained separately so
    a changed file or a request for different bytes is reported as a binding
    mismatch instead of being silently accepted.
    """
    try:
        from publishing.meta_business_suite_attachment import (
            observe_attachment_identity,
        )
    except Exception as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    observed = observe_attachment_identity(identity)
    if not isinstance(observed, dict):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    declared_matches = (
        observed["filename"] == observed["declared_filename"]
        and observed["sha256"] == observed["declared_sha256"]
        and list(observed["dimensions"]) == observed["declared_dimensions"]
    )
    if not allow_content_mismatch and not declared_matches:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    return {
        "filename": str(observed["filename"]),
        "sha256": str(observed["sha256"]).lower(),
        "dimensions": [int(value) for value in observed["dimensions"]],
        "export_path": str(observed["export_path"]),
        "declared_filename": str(observed["declared_filename"]),
        "declared_sha256": str(observed["declared_sha256"]).lower(),
        "declared_dimensions": [
            int(value) for value in observed["declared_dimensions"]
        ],
    }


def _normalize_binding(
    *, candidate_id, candidate_claim_sha256, candidate_store_sha256,
    caption_sha256, content_sha256, evidence_research_sha256,
    authorized_destinations, policy_fingerprint, logical_day,
    attachment_identity, expected_mbs_fingerprint,
    candidate_revision_sha256=None,
    allow_attachment_mismatch=False, binding_now=None,
):
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)

    canonical_policy = current_policy_binding(binding_now)
    supplied_policy_fingerprint = str(
        policy_fingerprint or ""
    ).strip().lower()
    if len(supplied_policy_fingerprint) != 64 or any(
        character not in "0123456789abcdef"
        for character in supplied_policy_fingerprint
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    if supplied_policy_fingerprint != canonical_policy["policy_fingerprint"]:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    try:
        day = date.fromisoformat(str(logical_day))
    except (TypeError, ValueError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_INVALID_BINDING
        ) from error
    if day.isoformat() != canonical_policy["logical_day"]:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    if not isinstance(authorized_destinations, (list, tuple)):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    supplied_destinations = [
        str(destination).strip() for destination in authorized_destinations
    ]
    if (
        not supplied_destinations
        or any(not destination for destination in supplied_destinations)
        or supplied_destinations
        != canonical_policy["authorized_destinations"]
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    try:
        from publishing import mbs_identity
        canonical_mbs = mbs_identity.expected_fingerprint()
        canonical_destinations = [
            mbs_identity.EXPECTED_FACEBOOK_PAGE_NAME,
            mbs_identity.EXPECTED_INSTAGRAM_BUSINESS_NAME,
        ]
    except Exception as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    if canonical_policy["authorized_destinations"] != canonical_destinations:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)
    expected = str(expected_mbs_fingerprint or "").strip()
    if not expected or expected != canonical_mbs:
        raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)

    store_digest = _normalize_sha256(
        candidate_store_sha256, label="candidate_store_sha256"
    )
    # The canonical publication-relevant revision of the target candidate is
    # the strict, candidate-scoped binding.  The historical
    # ``candidate_store_sha256`` slot carries it so existing issuers keep
    # working; when a caller does not supply the revision explicitly the
    # slot value is used as the revision.
    revision_digest = _normalize_sha256(
        candidate_revision_sha256 or store_digest,
        label="candidate_revision_sha256",
    )

    return {
        "candidate_id": candidate_id.strip(),
        "candidate_claim_sha256": _normalize_sha256(
            candidate_claim_sha256, label="candidate_claim_sha256"
        ),
        "candidate_store_sha256": store_digest,
        "candidate_revision_sha256": revision_digest,
        "caption_sha256": _normalize_sha256(
            caption_sha256, label="caption_sha256"
        ),
        "content_sha256": _normalize_sha256(
            content_sha256, label="content_sha256"
        ),
        "evidence_research_sha256": _normalize_sha256(
            evidence_research_sha256, label="evidence_research_sha256"
        ),
        "authorized_destinations": list(supplied_destinations),
        "policy_fingerprint": canonical_policy["policy_fingerprint"],
        "logical_day": day.isoformat(),
        "attachment_identity": _normalize_attachment(
            attachment_identity,
            allow_content_mismatch=allow_attachment_mismatch,
        ),
        "expected_mbs_fingerprint": canonical_mbs,
    }


def _empty_state():
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "capabilities": {},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _canonical_state_path(path):
    """Resolve the parent while refusing to follow a final symlink."""
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    raw = Path(os.path.abspath(os.fspath(raw)))
    try:
        parent = raw.parent.resolve(strict=False)
    except (OSError, RuntimeError):
        parent = raw.parent
    return parent / raw.name


def _read_state_unlocked(path):
    path = _canonical_state_path(path)
    try:
        target_stat = path.lstat()
    except FileNotFoundError:
        return _empty_state()
    except OSError as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(
        target_stat.st_mode
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_UNAVAILABLE)
    if stat.S_IMODE(target_stat.st_mode) & 0o077:
        raise PublicationCapabilityError(ERROR_CAPABILITY_UNAVAILABLE)

    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = None
    try:
        descriptor = os.open(path, flags)
        opened_stat = os.fstat(descriptor)
        if not stat.S_ISREG(opened_stat.st_mode):
            raise PublicationCapabilityError(ERROR_CAPABILITY_UNAVAILABLE)
        if stat.S_IMODE(opened_stat.st_mode) & 0o077:
            raise PublicationCapabilityError(ERROR_CAPABILITY_UNAVAILABLE)
        with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
            descriptor = None
            raw = stream.read()
    except PublicationCapabilityError:
        raise
    except (OSError, UnicodeError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    finally:
        if descriptor is not None:
            os.close(descriptor)

    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != STATE_SCHEMA_VERSION
        or not isinstance(data.get("capabilities"), dict)
    ):
        raise PublicationCapabilityError(ERROR_CAPABILITY_UNAVAILABLE)
    return data


def _write_state_unlocked(path, state):
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        records_store.atomic_durable_write_json(
            _canonical_state_path(path), state
        )
    except OSError as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error


def _expire_records(records, now):
    changed = False
    for record in records.values():
        if not isinstance(record, dict):
            continue
        if record.get("status") not in {STATUS_ISSUED, STATUS_CONSUMED}:
            continue
        try:
            expires_at = _as_utc(record.get("expires_at"))
        except PublicationCapabilityError:
            record["status"] = STATUS_EXPIRED
            record["expired_at"] = now.isoformat()
            changed = True
            continue
        if expires_at <= now:
            record["status"] = STATUS_EXPIRED
            record["expired_at"] = now.isoformat()
            changed = True
    return changed


def _prune_records(records):
    if len(records) <= MAX_STATE_RECORDS:
        return
    ordered = sorted(
        records.items(),
        key=lambda item: str((item[1] or {}).get("issued_at") or ""),
    )
    for capability_id, _record in ordered[:len(records) - MAX_STATE_RECORDS]:
        records.pop(capability_id, None)


def _find_record(records, token):
    digest = _token_digest(token)
    # Do not use a normal dictionary lookup on the raw capability.  Every
    # stored digest is compared in constant time.
    for capability_id, record in records.items():
        if not isinstance(record, dict):
            continue
        if _opaque_digest_equal(record.get("token_digest"), digest):
            return capability_id, record
    # Compare once with a dummy digest so unknown tokens do not take a
    # visibly different comparison path.
    _opaque_digest_equal("0" * 64, digest)
    return None, None


def _binding_matches(record, binding):
    stored = record.get("binding")
    if not isinstance(stored, dict):
        return False
    if "candidate_revision_sha256" not in stored:
        # A capability issued before the candidate-scoped revision binding
        # existed carries its revision in the historical
        # ``candidate_store_sha256`` slot.  Such a capability still has to
        # match the current binding exactly; it is never weakened.
        stored = dict(stored)
        stored["candidate_revision_sha256"] = stored.get(
            "candidate_store_sha256"
        )
    return stored == binding


def _validate_token(token):
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID)
    if len(token) < len(TOKEN_PREFIX) + 32:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID)


def issue_capability(
    *, candidate_id, candidate_claim_sha256, candidate_store_sha256,
    caption_sha256, content_sha256, evidence_research_sha256,
    authorized_destinations, policy_fingerprint, logical_day,
    attachment_identity, expected_mbs_fingerprint,
    candidate_revision_sha256=None,
    state_path=None, records_file=None, now=None,
    ttl_seconds=DEFAULT_TTL_SECONDS,
):
    """Issue one opaque capability and return its raw value exactly once.

    Every immutable binding is mandatory.  The returned mapping contains the
    raw ``capability`` value.  Callers must pass it directly to the publisher
    and must never persist or log it.
    """
    issued_at = _as_utc(now).astimezone(timezone.utc)
    binding = _normalize_binding(
        candidate_id=candidate_id,
        candidate_claim_sha256=candidate_claim_sha256,
        candidate_store_sha256=candidate_store_sha256,
        caption_sha256=caption_sha256,
        content_sha256=content_sha256,
        evidence_research_sha256=evidence_research_sha256,
        authorized_destinations=authorized_destinations,
        policy_fingerprint=policy_fingerprint,
        logical_day=logical_day,
        attachment_identity=attachment_identity,
        expected_mbs_fingerprint=expected_mbs_fingerprint,
        candidate_revision_sha256=candidate_revision_sha256,
        binding_now=issued_at,
    )
    try:
        ttl = int(ttl_seconds)
    except (TypeError, ValueError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_INVALID_BINDING
        ) from error
    if ttl <= 0 or ttl > MAX_TTL_SECONDS:
        raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID_BINDING)
    expires_at = issued_at + timedelta(seconds=ttl)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    capability_id = secrets.token_hex(16)
    path = _resolve_state_path(state_path, records_file)

    try:
        with records_store.records_lock(path):
            state = _read_state_unlocked(path)
            records = state["capabilities"]
            _expire_records(records, issued_at)
            for existing in records.values():
                if not isinstance(existing, dict):
                    continue
                if (
                    existing.get("status") == STATUS_ISSUED
                    and existing.get("binding", {}).get("candidate_id")
                    == binding["candidate_id"]
                ):
                    raise PublicationCapabilityError(
                        ERROR_CAPABILITY_ALREADY_ISSUED
                    )
            records[capability_id] = {
                "token_digest": _token_digest(token),
                "binding": binding,
                "status": STATUS_ISSUED,
                "issued_at": issued_at.isoformat(),
                "expires_at": expires_at.isoformat(),
                "consumed_at": None,
            }
            _prune_records(records)
            _write_state_unlocked(path, state)
    except PublicationCapabilityError:
        raise
    except (OSError, TimeoutError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error

    return {
        "capability": token,
        "capability_id": capability_id,
        "status": STATUS_ISSUED,
        "issued_at": issued_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "logical_day": binding["logical_day"],
    }


def consume_capability(
    capability, *, candidate_id, candidate_claim_sha256,
    candidate_store_sha256, caption_sha256, content_sha256,
    evidence_research_sha256, authorized_destinations, policy_fingerprint,
    logical_day, attachment_identity, expected_mbs_fingerprint,
    candidate_revision_sha256=None,
    state_path=None, records_file=None, now=None,
):
    """Atomically consume one capability after verifying every binding."""
    _validate_token(capability)
    consumed_at = _as_utc(now).astimezone(timezone.utc)
    binding = _normalize_binding(
        candidate_id=candidate_id,
        candidate_claim_sha256=candidate_claim_sha256,
        candidate_store_sha256=candidate_store_sha256,
        caption_sha256=caption_sha256,
        content_sha256=content_sha256,
        evidence_research_sha256=evidence_research_sha256,
        authorized_destinations=authorized_destinations,
        policy_fingerprint=policy_fingerprint,
        logical_day=logical_day,
        attachment_identity=attachment_identity,
        expected_mbs_fingerprint=expected_mbs_fingerprint,
        candidate_revision_sha256=candidate_revision_sha256,
        allow_attachment_mismatch=True,
        binding_now=consumed_at,
    )
    path = _resolve_state_path(state_path, records_file)

    try:
        with records_store.records_lock(path):
            state = _read_state_unlocked(path)
            records = state["capabilities"]
            _expire_records(records, consumed_at)
            capability_id, record = _find_record(records, capability)
            if record is None:
                raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID)
            if record.get("status") == STATUS_CONSUMED:
                raise PublicationCapabilityError(ERROR_CAPABILITY_REPLAYED)
            if record.get("status") == STATUS_EXPIRED:
                raise PublicationCapabilityError(ERROR_CAPABILITY_EXPIRED)
            if not _binding_matches(record, binding):
                raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)
            record["status"] = STATUS_CONSUMED
            record["consumed_at"] = consumed_at.isoformat()
            _write_state_unlocked(path, state)
    except PublicationCapabilityError:
        raise
    except (OSError, TimeoutError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error

    return {
        "capability_id": capability_id,
        "status": STATUS_CONSUMED,
        "consumed_at": consumed_at.isoformat(),
        "expires_at": record.get("expires_at"),
        "binding": binding,
    }


def verify_consumed_capability(
    capability, *, candidate_id, candidate_claim_sha256,
    candidate_store_sha256, caption_sha256, content_sha256,
    evidence_research_sha256, authorized_destinations, policy_fingerprint,
    logical_day, attachment_identity, expected_mbs_fingerprint,
    candidate_revision_sha256=None,
    state_path=None, records_file=None, now=None,
):
    """Re-verify the already-consumed capability for the same live attempt."""
    _validate_token(capability)
    checked_at = _as_utc(now).astimezone(timezone.utc)
    binding = _normalize_binding(
        candidate_id=candidate_id,
        candidate_claim_sha256=candidate_claim_sha256,
        candidate_store_sha256=candidate_store_sha256,
        caption_sha256=caption_sha256,
        content_sha256=content_sha256,
        evidence_research_sha256=evidence_research_sha256,
        authorized_destinations=authorized_destinations,
        policy_fingerprint=policy_fingerprint,
        logical_day=logical_day,
        attachment_identity=attachment_identity,
        expected_mbs_fingerprint=expected_mbs_fingerprint,
        candidate_revision_sha256=candidate_revision_sha256,
        allow_attachment_mismatch=True,
        binding_now=checked_at,
    )
    path = _resolve_state_path(state_path, records_file)

    try:
        with records_store.records_lock(path):
            state = _read_state_unlocked(path)
            records = state["capabilities"]
            _expire_records(records, checked_at)
            _capability_id, record = _find_record(records, capability)
            if record is None:
                raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID)
            if record.get("status") == STATUS_EXPIRED:
                raise PublicationCapabilityError(ERROR_CAPABILITY_EXPIRED)
            if record.get("status") != STATUS_CONSUMED:
                raise PublicationCapabilityError(
                    ERROR_CAPABILITY_NOT_CONSUMED
                )
            if not _binding_matches(record, binding):
                raise PublicationCapabilityError(ERROR_CAPABILITY_MISMATCH)
            if _as_utc(record.get("expires_at")) <= checked_at:
                record["status"] = STATUS_EXPIRED
                record["expired_at"] = checked_at.isoformat()
                _write_state_unlocked(path, state)
                raise PublicationCapabilityError(ERROR_CAPABILITY_EXPIRED)
    except PublicationCapabilityError:
        raise
    except (OSError, TimeoutError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error

    return {
        "capability_id": record.get("capability_id") or _capability_id,
        "status": STATUS_CONSUMED,
        "verified_at": checked_at.isoformat(),
        "expires_at": record.get("expires_at"),
        "binding": binding,
    }


def capability_bound_candidate(
    capability, *, state_path=None, records_file=None, now=None,
):
    """Return the candidate identity bound to an issued capability.

    The result is non-secret lifecycle metadata: the bound candidate id and
    the canonical publication-relevant revision digest of that candidate.
    It is used by the publisher to detect a publication-relevant mutation of
    the target candidate before any device work.
    """
    _validate_token(capability)
    checked_at = _as_utc(now).astimezone(timezone.utc)
    path = _resolve_state_path(state_path, records_file)
    try:
        with records_store.records_lock(path):
            state = _read_state_unlocked(path)
            _expire_records(state["capabilities"], checked_at)
            capability_id, record = _find_record(
                state["capabilities"], capability
            )
            if record is None:
                raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID)
            binding = record.get("binding")
            if not isinstance(binding, dict):
                raise PublicationCapabilityError(
                    ERROR_CAPABILITY_INVALID_BINDING
                )
            revision = binding.get("candidate_revision_sha256") or (
                binding.get("candidate_store_sha256")
            )
            return {
                "capability_id": capability_id,
                "status": record.get("status"),
                "candidate_id": binding.get("candidate_id"),
                "candidate_revision_sha256": _normalize_sha256(
                    revision, label="candidate_revision_sha256"
                ),
            }
    except PublicationCapabilityError:
        raise
    except (OSError, TimeoutError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error


def capability_state_status(
    capability, *, state_path=None, records_file=None, now=None,
):
    """Return non-secret lifecycle metadata for diagnostics and tests."""
    _validate_token(capability)
    checked_at = _as_utc(now).astimezone(timezone.utc)
    path = _resolve_state_path(state_path, records_file)
    try:
        with records_store.records_lock(path):
            state = _read_state_unlocked(path)
            _expire_records(state["capabilities"], checked_at)
            capability_id, record = _find_record(
                state["capabilities"], capability
            )
            if record is None:
                raise PublicationCapabilityError(ERROR_CAPABILITY_INVALID)
            if record.get("status") == STATUS_EXPIRED:
                record["expired_at"] = checked_at.isoformat()
            _write_state_unlocked(path, state)
    except PublicationCapabilityError:
        raise
    except (OSError, TimeoutError) as error:
        raise PublicationCapabilityError(
            ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    return {
        "capability_id": capability_id,
        "status": record.get("status"),
        "issued_at": record.get("issued_at"),
        "expires_at": record.get("expires_at"),
        "consumed_at": record.get("consumed_at"),
        "expired_at": record.get("expired_at"),
    }
