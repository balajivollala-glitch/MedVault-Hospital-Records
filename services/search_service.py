"""Keyword-based search service returning ranked snippets and matching reference images."""

from __future__ import annotations

import re
from typing import Any

from database.base import DocumentRepository


class KeywordSearchService:
    """Executes real keyword searches and resolves matching page/reference visual assets."""

    MAX_SNIPPETS_PER_DOC = 3
    SNIPPET_RADIUS = 90
    MAX_IMAGES_PER_RESULT = 6

    _ASSET_PRIORITY = {
        "reference_image": 0,
        "embedded_image": 1,
        "page_preview": 2,
    }

    def __init__(self, repository: DocumentRepository) -> None:
        self.repository = repository

    @staticmethod
    def parse_keywords(raw_query: str) -> list[str]:
        """Split a user search query into unique non-empty lowercase keywords."""
        tokens = re.findall(r"[^\s,]+", raw_query.strip().lower())
        seen: set[str] = set()
        unique_tokens: list[str] = []
        for token in tokens:
            if token not in seen:
                seen.add(token)
                unique_tokens.append(token)
        return unique_tokens

    def search(
        self, raw_query: str, mode: str = "all", visual_only: bool = False
    ) -> dict[str, Any]:
        """Search documents and return ranked results with snippets and matching images."""
        normalized_mode = "any" if str(mode).lower() == "any" else "all"
        keywords = self.parse_keywords(raw_query)

        if not keywords:
            return {
                "query": raw_query.strip(),
                "keywords": [],
                "mode": normalized_mode,
                "visual_only": visual_only,
                "total_matches": 0,
                "results": [],
            }

        candidates = self.repository.search_documents(
            keywords=keywords, mode=normalized_mode
        )

        ranked_results: list[dict[str, Any]] = []
        for doc in candidates:
            scored = self._score_and_format(doc, keywords, normalized_mode)
            if scored["match_count"] <= 0:
                continue
            if visual_only and not scored["images"]:
                continue
            ranked_results.append(scored)

        ranked_results.sort(
            key=lambda item: (item["relevance_score"], item["upload_timestamp"]),
            reverse=True,
        )

        return {
            "query": raw_query.strip(),
            "keywords": keywords,
            "mode": normalized_mode,
            "visual_only": visual_only,
            "total_matches": len(ranked_results),
            "results": ranked_results,
        }

    def _score_and_format(
        self, doc: dict[str, Any], keywords: list[str], mode: str
    ) -> dict[str, Any]:
        doc_id = doc["document_id"]
        filename = str(doc.get("filename", ""))
        text = str(doc.get("extracted_text", ""))
        filename_lower = filename.lower()
        text_lower = text.lower()

        matched_keywords: list[str] = []
        total_occurrences = 0
        relevance_score = 0

        for kw in keywords:
            name_hits = filename_lower.count(kw)
            text_hits = text_lower.count(kw)
            if name_hits > 0 or text_hits > 0:
                matched_keywords.append(kw)
                total_occurrences += name_hits + text_hits
                relevance_score += (name_hits * 5) + text_hits

        snippets = self._extract_snippets(text, matched_keywords)
        if not snippets and text:
            excerpt = text[:200].strip()
            snippets = [f"{excerpt}..." if len(text) > 200 else excerpt]

        # Resolve page-level matches and associated reference/page images.
        pages = self.repository.get_document_pages(doc_id)
        assets = self.repository.get_document_assets(doc_id)
        matched_pages = self._find_matched_pages(
            pages=pages,
            filename_lower=filename_lower,
            keywords=keywords,
            mode=mode,
        )
        matched_images = self._select_matching_images(
            doc_id=doc_id, assets=assets, matched_pages=matched_pages
        )

        return {
            "document_id": doc_id,
            "filename": filename,
            "file_type": doc["file_type"],
            "file_size": doc["file_size"],
            "page_count": doc["page_count"],
            "word_count": doc["word_count"],
            "status": doc["status"],
            "upload_timestamp": doc["upload_timestamp"],
            "matched_keywords": matched_keywords,
            "matched_pages": matched_pages,
            "match_count": total_occurrences,
            "relevance_score": relevance_score,
            "snippets": snippets,
            "images": matched_images,
        }

    @staticmethod
    def _find_matched_pages(
        pages: list[dict[str, Any]],
        filename_lower: str,
        keywords: list[str],
        mode: str,
    ) -> list[int]:
        matched: list[int] = []
        for page in pages:
            page_text_lower = str(page.get("page_text", "")).lower()
            combined = f"{filename_lower} {page_text_lower}"
            if mode == "any":
                is_match = any(kw in page_text_lower for kw in keywords) or any(
                    kw in filename_lower for kw in keywords
                )
            else:
                # For ALL mode, allow keywords split across filename + page text or within page text.
                is_match = all(kw in combined for kw in keywords)

            if is_match:
                matched.append(int(page["page_number"]))

        # If keywords spanned multiple pages in ALL mode, fallback to pages containing at least one keyword.
        if not matched and pages:
            for page in pages:
                page_text_lower = str(page.get("page_text", "")).lower()
                if any(kw in page_text_lower for kw in keywords):
                    matched.append(int(page["page_number"]))

        return sorted(set(matched))

    def _select_matching_images(
        self,
        doc_id: str,
        assets: list[dict[str, Any]],
        matched_pages: list[int],
    ) -> list[dict[str, Any]]:
        if not assets:
            return []

        page_filter = set(matched_pages)
        selected = [
            asset
            for asset in assets
            if not page_filter or int(asset.get("page_number", 1)) in page_filter
        ]
        if not selected:
            selected = list(assets)

        selected.sort(
            key=lambda a: (
                int(a.get("page_number", 1)),
                self._ASSET_PRIORITY.get(a.get("asset_type", ""), 9),
            )
        )

        return [
            {
                "asset_id": asset["asset_id"],
                "page_number": asset["page_number"],
                "asset_type": asset["asset_type"],
                "mime_type": asset["mime_type"],
                "width": asset["width"],
                "height": asset["height"],
                "caption": asset["caption"],
                "url": f"/documents/{doc_id}/assets/{asset['asset_id']}",
            }
            for asset in selected[: self.MAX_IMAGES_PER_RESULT]
        ]

    def _extract_snippets(self, text: str, keywords: list[str]) -> list[str]:
        if not text or not keywords:
            return []

        pattern = re.compile(
            "|".join(re.escape(kw) for kw in keywords), flags=re.IGNORECASE
        )
        snippets: list[str] = []
        occupied_ranges: list[tuple[int, int]] = []

        for match in pattern.finditer(text):
            start = max(0, match.start() - self.SNIPPET_RADIUS)
            end = min(len(text), match.end() + self.SNIPPET_RADIUS)

            if any(
                start < prev_end and end > prev_start
                for prev_start, prev_end in occupied_ranges
            ):
                continue

            occupied_ranges.append((start, end))
            raw_slice = text[start:end].replace("\n", " ")
            collapsed = re.sub(r"\s+", " ", raw_slice).strip()
            prefix = "..." if start > 0 else ""
            suffix = "..." if end < len(text) else ""
            snippets.append(f"{prefix}{collapsed}{suffix}")

            if len(snippets) >= self.MAX_SNIPPETS_PER_DOC:
                break

        return snippets
