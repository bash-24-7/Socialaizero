# FINAL TECH / AI NICHE ALIGNMENT REPORT — 2026-11-23/24

## 1. Baseline and scope

- Initial Git status: 75 entries, staged 0. Protected hashes matched the four expected values (§8).
- No generation cycle was launched; no device commands were issued during this task.
- Scope: topic-discovery niche alignment, freshness/provenance filtering, and regression coverage only. Existing X search/Latest, foreground, orientation, Show more, research, content, image, approval and publishing logic were left unchanged.

## 2. Root cause

Topic discovery inferred a niche and then scored candidates primarily by keyword count, source rank, freshness score and diversity. The freshness score was computed from **report/trend age**, not from whether the underlying evidence was fresh or even technology-related. The repaired evidence/binding prefilter still allowed a stored World News trend with no technology signal:

- `Climate crisis now a health emergency of ‘pandemic scale’, UN climate chief warns` → niche `World News`, zero technology/AI keywords.
- It was selected in the previous bounded cycle despite being outside the primary niche.

Root cause: **no primary-niche alignment or source-provenance/freshness gate before selection**.

## 3. Changes made

### `topic_discovery.py`
- Added `DEFAULT_PRIMARY_NICHES` = AI & Machine Learning, Technology News, Consumer Technology, Software Engineering, Cybersecurity. Configurable via `SOCIALAI_PRIMARY_NICHES` (comma-separated). This only selects which **existing** stored `CATEGORIES` niches may drive discovery; user-defined niche data and history/cooldown rules are untouched.
- Added `_primary_niches(config)` so env overrides are honored through the injected config mapping.
- Added `_Config.max_age_days` from `SOCIALAI_TOPIC_MAX_AGE_DAYS` (default 14).
- Added `_topic_alignment_eligible(candidate, inventory, config, now)`:
  - primary-niche candidates must have at least one technology/AI token hit (tokenized from the topic text, using stored primary-niche keywords **and** the project's existing `_NICHE_HINTS` tech vocabulary — not hardcoded company names);
  - non-primary niches (e.g. World News, Science & Discoveries) require **≥2 distinct** tech/AI token hits — unrelated general news is rejected;
  - date must be present, parseable, not in the future, and within `max_age_days`;
  - trend topics must carry a source URL for provenance.
- Applied the gate in the main candidate loop and to CATEGORIES fallback discovery candidates; rejected topics are recorded in `blocked_reasons`/`reasoning` and selection continues to the next candidate.
- Terminal status is `NO_ELIGIBLE_TOPIC` when any candidate was blocked by evidence/binding or niche/freshness gates; purely cooldown-blocked candidates keep the historical `COOLDOWN` status.

### `tests/test_topic_discovery.py`
- Added `TechAiNicheAlignmentTests` (6 tests): exact climate/World News topic rejected; generic election news rejected; NVIDIA/AI chips topic eligible; World News topic with substantial AI/chip/semiconductor connection eligible; stale tech topic (60 days) rejected; undated trend rejected.
- Updated non-niche-specific fixtures (rotation/cooldown/old-evidence tests) from a World News headline to technology headlines, because the niche policy intentionally changed. No safety assertion was weakened; the old-evidence test now asserts `NO_ELIGIBLE_TOPIC` with an explicit age reason.

### `output/audit_2026-11-23/full_automation_e2e.py`
- Fixed the synthetic trend fixture's `published` date to use the injected clock date instead of `date.today()`, preventing a false "topic date is in the future" rejection under the new gate.

## 4. TDD evidence

RED (new alignment tests before fix):
```
python -m unittest tests.test_topic_discovery.TechAiNicheAlignmentTests
Ran 6 tests ... FAILED (failures=4, errors=1)
```
GREEN after implementation:
```
python -m unittest tests.test_topic_discovery        → Ran 35 tests ... OK
python -m unittest discover -s tests                → Ran 798 tests ... OK
python -m compileall -q .                           → exit 0
git diff --check                                    → exit 0
```
Full E2E simulator re-run and artifact regenerated: exit 0, `ok=true`.

## 5. Examples

| Headline / topic | Result |
|---|---|
| "Climate crisis now a health emergency of 'pandemic scale', UN climate chief warns" | **Rejected** — non-primary World News niche, no technology signal. |
| "Election results announced in three countries" | **Rejected** — unrelated general news. |
| "NVIDIA unveils next-generation AI chips for data centers" | **Eligible** — AI/Technology primary niche, multiple tech hits. |
| "EU announces new AI chip export controls for semiconductors" | **Eligible** — World News source but substantial technology connection (3 tech hits). |
| "TSMC begins volume production of 2 nanometer chips" (10 days old) | Eligible for rotation/cooldown tests. |
| Same TSMC topic aged 60 days | **Rejected** — stale. |
| "Google Gemini update announced" with no publication/collection date | **Rejected** — undated. |

## 6. Query generation examples (unchanged behavior, retained from repairs)

- Headline "OpenAI announces a major new AI model" → query `OpenAI new AI model`.
- Headline "Google introduces new Gemini capabilities" → query `Google Gemini update`.
- Headline "NVIDIA unveils its next-generation AI chips" → query `NVIDIA AI chips`.

The repaired `automation_runner._bounded_query()` and `x_collection` 100-character validation remain in place and were not modified here.

## 7. ECC skills applied

Canonical ECC Universal Harness v2.2.3 skills read earlier in this session and applied: `tdd-workflow` (RED→GREEN), `verification-loop` (explicit acceptance evidence, no claimed success without tests), `python-testing` (focused hermetic fixtures), `security-review` (fail-closed gates), `automation-audit-ops` (configured vs verified). No agent usage is claimed for this task; the work was scoped narrowly enough for direct implementation.

## 8. Preservation and safety confirmation

- Protected hashes verified unchanged before and after:
  - `captured_posts.json` `c8106449…d0a95`
  - `latest_trends.json` `a426227b…72c9`
  - `publishing_records.json` `15727e6d…bf91`
  - `publishing_records.json.initialized` `802aabf5…936a`
- Publishing records: 27 FAILED / 0 PUBLISHED / 0 IN_PROGRESS / 0 UNCERTAIN; no `live_publish_reservation.json`; no scheduler state file.
- The three historical blocked candidates were not modified; no approval status was changed.
- No publishing, draft, Publish tap, publisher invocation, scheduler trigger, publishing-config change, device interaction, or one-time authorization consumption occurred.
- Git status entries 75 → 76 (the last addition is this report), staged 0; no reset, clean, stash, stage, commit, or push.

## 9. Remaining limitations

1. Tech-signal detection is lexical against the project's stored niche vocabulary and hints; novel technology terms absent from both may be rejected until the vocabulary is extended. The gate defaults to fail-closed.
2. `SOCIALAI_TOPIC_MAX_AGE_DAYS` default 14 is a heuristic freshness window for stored leads; final claim currency is still enforced later by `research/evidence_verifier.py` on actual source dates.
3. Trend topics are allowed as leads with URL provenance; they are not treated as verified evidence. Research must still supply two CURRENT independent full-page sources.
4. Non-primary topics with ≥2 tech tokens are allowed (e.g. AI policy/regulation); this is intentional to preserve substantial technology-industry coverage without opening general world news.
