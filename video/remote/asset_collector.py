"""Relevant, rights-checked visual collection with original-animation fallback."""
from __future__ import annotations

import os
from pathlib import Path

import requests

from research.safe_fetch import safe_get
from video.remote.asset_ledger import AssetRightsError, AssetRightsLedger


class AssetCollectionError(RuntimeError):
    pass


class AssetCollector:
    def __init__(self, work_dir, candidate_id, *, environ=None, session=None, fetcher=safe_get):
        self.work_dir = Path(work_dir)
        self.asset_dir = self.work_dir / "assets"
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self.environ = dict(os.environ if environ is None else environ)
        self.session = session or requests.Session()
        self.session.trust_env = False
        self.fetcher = fetcher
        self.ledger = AssetRightsLedger(candidate_id)
        self.unresolved = []

    def _pexels(self, plan):
        key = self.environ.get("PEXELS_API_KEY")
        if not key:
            raise AssetCollectionError("PEXELS_API_KEY_missing")
        query = plan["search_instructions"].strip()
        if not query:
            raise AssetCollectionError("asset_search_query_empty")
        response = self.session.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": key},
            params={"query": query, "orientation": "portrait", "size": "medium", "per_page": 10},
            timeout=(8, 30), allow_redirects=False,
        )
        if response.status_code != 200:
            raise AssetCollectionError(f"pexels_http_{response.status_code}")
        videos = response.json().get("videos", [])
        for video in videos:
            if float(video.get("duration") or 0) < 3:
                continue
            files = [item for item in video.get("video_files", [])
                     if item.get("file_type") == "video/mp4" and item.get("height", 0) >= 720]
            if not files:
                continue
            chosen = min(files, key=lambda item: item["height"])
            response = self.fetcher(
                chosen["link"], max_body_bytes=60 * 1024 * 1024,
                allowed_content_types={"video/mp4"}, max_attempts=2,
            )
            data = response.content
            if len(data) < 16 or data[4:8] != b"ftyp":
                raise AssetCollectionError("downloaded_mp4_magic_invalid")
            path = self.asset_dir / f"{plan['asset_id']}.mp4"
            path.write_bytes(data)
            creator = str(video.get("user", {}).get("name") or "Pexels contributor")
            source = str(video.get("url") or chosen["link"])
            entry = self.ledger.register(
                plan["asset_id"], source, creator, "Pexels-License",
                "Follow current Pexels attribution and usage terms; record provider source URL.",
                str(path), "Licensed stock footage for editorial social video",
                data, "video/mp4", verified=True,
            )
            return {"path": str(path), "media_type": "video/mp4", "ledger": entry}
        raise AssetCollectionError("no_relevant_portrait_pexels_asset")

    def original_animation(self, plan):
        """Create an original explanatory SVG, never documentary product proof."""
        asset_id = plan["asset_id"]
        if not asset_id.replace("-", "").replace("_", "").isalnum():
            raise AssetCollectionError("asset_id_invalid")
        label = plan.get("usage", "Original explanatory illustration")
        processor = any(word in (asset_id + " " + label).lower() for word in ("chip", "device", "processor", "gpu"))
        if processor:
            shapes = (
                '<rect x="300" y="480" width="480" height="360" rx="36" fill="#0F1520" stroke="#00F5D4" stroke-width="14"/>'
                '<rect x="410" y="590" width="260" height="140" fill="#06080D" stroke="#00F5D4" stroke-width="8"/>'
                '<path d="M260 540H300 M260 660H300 M260 780H300 M780 540H820 M780 660H820 M780 780H820 M420 420V480 M540 420V480 M660 420V480 M420 840V900 M540 840V900 M660 840V900" stroke="#00F5D4" stroke-width="16"/>'
            )
        else:
            shapes = (
                '<circle cx="350" cy="620" r="110" fill="#0F1520" stroke="#00F5D4" stroke-width="12"/>'
                '<circle cx="730" cy="620" r="110" fill="#0F1520" stroke="#00F5D4" stroke-width="12"/>'
                '<circle cx="540" cy="900" r="110" fill="#0F1520" stroke="#00F5D4" stroke-width="12"/>'
                '<path d="M450 670L540 820 M630 820L720 670 M460 620H620" stroke="#00F5D4" stroke-width="14"/>'
            )
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1920">'
            '<rect width="1080" height="1920" fill="#06080D"/>' + shapes + '</svg>'
        ).encode("utf-8")
        path = self.asset_dir / f"{asset_id}.svg"
        path.write_bytes(svg)
        entry = self.ledger.register(
            asset_id, f"generated://{self.ledger.candidate_id}/{asset_id}", "SocialAI Zero",
            "Original-Generated", "No third-party attribution; disclose as original illustration.",
            str(path), "Original explanatory imagery, not documentary evidence",
            svg, "image/svg+xml", verified=True,
        )
        return {"path": str(path), "media_type": "image/svg+xml", "ledger": entry}

    def collect(self, production_manifest):
        collected = {}
        for plan in production_manifest.get("assets", []):
            kind = plan["kind"]
            try:
                if kind == "stock_footage":
                    result = self._pexels(plan)
                elif kind in {"original_animation", "original_image"}:
                    result = self.original_animation(plan)
                else:
                    raise AssetCollectionError("rights_verified_provider_required")
                collected[plan["asset_id"]] = result
            except (AssetCollectionError, AssetRightsError, requests.RequestException, ValueError) as error:
                self.unresolved.append({"asset_id": plan["asset_id"], "reason": str(error)[:200]})
        return {"assets": collected, "unresolved": list(self.unresolved), "ledger": self.ledger.to_dict()}

    def apply_original_fallbacks(self, production_manifest):
        """Use disclosed original diagrams instead of unrelated documentary footage."""
        if not self.unresolved:
            return production_manifest
        unresolved = {item["asset_id"] for item in self.unresolved}
        for plan in production_manifest.get("assets", []):
            if plan["asset_id"] in unresolved:
                self.original_animation(plan)
        for scene in production_manifest["video"]["scenes"]:
            if unresolved.intersection(scene.get("asset_ids", [])) or (
                scene.get("visual_type") in {"diagram", "collage"} and not scene.get("required_real_footage")
            ):
                scene["visual_type"] = "diagram"
                scene["required_real_footage"] = []
            if scene.get("visual_type") == "diagram" and not scene.get("required_real_footage"):
                scene["generated_imagery_disclosure"] = "Original explanatory animation; not actual footage"
        self.unresolved = []
        return production_manifest

