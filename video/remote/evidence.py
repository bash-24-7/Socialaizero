"""Preserve candidate identity while normalizing evidence for remote production."""
from __future__ import annotations

import hashlib

VERIFICATION_STATUSES = {
    "VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONTRADICTED",
    "MISLEADING", "OUTDATED",
}


class EvidenceGateError(ValueError):
    pass


def _sources(candidate, evidence):
    values = []
    for container in (evidence.get("sources"), candidate.get("research_sources"), candidate.get("sources")):
        for source in container or []:
            if isinstance(source, str):
                values.append(source)
            elif isinstance(source, dict) and isinstance(source.get("url"), str):
                values.append(source["url"])
    return list(dict.fromkeys(values))


def _status(candidate):
    explicit = candidate.get("verification_status")
    if explicit in VERIFICATION_STATUSES:
        return explicit
    verdict = candidate.get("evidence_verdict")
    if verdict == "VERIFIED_FOR_CONTENT":
        return "VERIFIED"
    if verdict == "CONTRADICTED":
        return "CONTRADICTED"
    return "UNVERIFIED"


def build_evidence_package(candidate):
    if not isinstance(candidate, dict):
        raise EvidenceGateError("candidate_invalid")
    candidate_id = candidate.get("candidate_id")
    text = candidate.get("text") or candidate.get("full_text")
    author = candidate.get("author_handle") or candidate.get("author")
    post_url = candidate.get("post_url")
    timestamp = candidate.get("published_at") or candidate.get("created_at") or candidate.get("captured_at")
    if not all(isinstance(value, str) and value.strip() for value in (candidate_id, text, author, post_url, timestamp)):
        raise EvidenceGateError("capture_incomplete")
    evidence = candidate.get("evidence_verification") if isinstance(candidate.get("evidence_verification"), dict) else {}
    facts = evidence.get("verified_facts") or candidate.get("verified_facts") or []
    sources = _sources(candidate, evidence)
    claims = []
    for index, fact in enumerate(facts):
        if isinstance(fact, str):
            statement, source_urls, fact_id = fact, sources, None
            company_reported, independent = False, False
        elif isinstance(fact, dict):
            statement = fact.get("statement") or fact.get("fact")
            source_urls = fact.get("source_urls") or sources
            fact_id = fact.get("claim_id")
            company_reported = bool(fact.get("company_reported"))
            independent = bool(fact.get("independently_verified"))
        else:
            raise EvidenceGateError("verified_claim_invalid")
        if not isinstance(statement, str) or not statement.strip():
            raise EvidenceGateError("verified_claim_empty")
        claim_id = fact_id or "claim-" + hashlib.sha256(f"{candidate_id}:{statement}".encode("utf-8")).hexdigest()[:16]
        claims.append({
            "claim_id": claim_id, "statement": statement,
            "source_urls": source_urls, "company_reported": company_reported,
            "independently_verified": independent,
        })
    limitations = evidence.get("limitations") or candidate.get("known_limitations") or []
    contradictions = evidence.get("contradictions") or candidate.get("contradictions") or []
    status = _status(candidate)
    if not claims and status in {"VERIFIED", "PARTIALLY_VERIFIED"}:
        status = "UNVERIFIED"
    if contradictions and status == "VERIFIED":
        status = "PARTIALLY_VERIFIED"
    return {
        "candidate_id": candidate_id,
        "raw_post": {"text": text, "author": author, "post_url": post_url, "publication_timestamp": timestamp},
        "verification_status": status, "verified_claims": claims,
        "evidence_urls": sources, "known_limitations": limitations,
        "contradictions": contradictions,
        "review_required": status not in {"VERIFIED", "PARTIALLY_VERIFIED"},
    }


def require_production_eligible(package):
    if package.get("review_required"):
        raise EvidenceGateError("REVIEW_REQUIRED:" + str(package.get("verification_status")))
    return package
