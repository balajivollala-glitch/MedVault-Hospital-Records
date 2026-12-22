"""Text extraction, visual asset extraction, content validation, and normalization service."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractedPage:
    """Extracted text for a single document page."""

    page_number: int
    page_text: str


@dataclass(frozen=True)
class ExtractedAsset:
    """Visual asset extracted from a PDF page or uploaded directly as a reference image."""

    page_number: int
    asset_type: str  # 'page_preview' | 'embedded_image' | 'reference_image'
    content: bytes
    extension: str
    mime_type: str
    width: int
    height: int
    caption: str = ""


@dataclass(frozen=True)
class ExtractionResult:
    """Normalized output produced by document and reference image extraction."""

    text: str
    page_count: int
    word_count: int
    char_count: int
    status: str
    pages: list[ExtractedPage] = field(default_factory=list)
    assets: list[ExtractedAsset] = field(default_factory=list)


class InvalidDocumentContentError(Exception):
    """Raised when file bytes do not match the declared file format."""


class TextExtractionError(Exception):
    """Raised when a document is corrupted, encrypted, or cannot be extracted."""


class TextExtractionService:
    """Validates file content, extracts text and visual assets via PyMuPDF, and normalizes whitespace."""

    IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
    MIN_EMBEDDED_IMAGE_PX = 48
    MAX_PDF_PAGES = 200
    MAX_VISUAL_ASSETS = 300
    MAX_IMAGE_PIXELS = 40_000_000
    MAX_EXTRACTED_CHARS = 2_000_000

    _BINARY_SIGNATURES: tuple[tuple[bytes, str], ...] = (
        (b"%PDF-", "PDF document"),
        (b"MZ", "Windows executable"),
        (b"\x89PNG\r\n\x1a\n", "PNG image"),
        (b"\xff\xd8\xff", "JPEG image"),
        (b"PK\x03\x04", "ZIP/Office archive"),
        (b"GIF87a", "GIF image"),
        (b"GIF89a", "GIF image"),
        (b"\x7fELF", "ELF binary"),
    )

    @staticmethod
    def normalize_whitespace(text: str) -> str:
        """Clean extracted text by normalizing line endings, spaces, and blank lines."""
        if not text:
            return ""

        normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
        cleaned_lines = [
            re.sub(r"[ \t\f\v]+", " ", line).strip()
            for line in normalized.split("\n")
        ]
        joined = "\n".join(cleaned_lines)
        joined = re.sub(r"\n{3,}", "\n\n", joined)
        return joined.strip()

    def extract(
        self,
        file_bytes: bytes,
        file_type: str,
        reference_text: str = "",
        filename: str = "",
    ) -> ExtractionResult:
        """Validate content and extract normalized text plus visual assets."""
        ext = file_type.strip().lower().lstrip(".")

        if ext == "pdf":
            return self._extract_pdf(file_bytes)
        if ext == "txt":
            return self._extract_txt(file_bytes)
        if ext in self.IMAGE_EXTENSIONS:
            return self._extract_reference_image(
                file_bytes, ext=ext, reference_text=reference_text, filename=filename
            )

        raise InvalidDocumentContentError(f"Unsupported file type: .{ext}")

    def _extract_pdf(self, file_bytes: bytes) -> ExtractionResult:
        header_window = file_bytes[:1024].lstrip()
        if not header_window.startswith(b"%PDF-"):
            logger.warning("Rejected upload: .pdf file missing %%PDF- signature.")
            raise InvalidDocumentContentError(
                "File content does not match a valid PDF document."
            )

        try:
            import fitz  # PyMuPDF
        except ImportError as exc:
            raise TextExtractionError(
                "PyMuPDF (fitz) is not installed. Run 'pip install PyMuPDF'."
            ) from exc

        pages: list[ExtractedPage] = []
        assets: list[ExtractedAsset] = []
        seen_xrefs: set[int] = set()

        try:
            with fitz.open(stream=file_bytes, filetype="pdf") as pdf_doc:
                if pdf_doc.is_encrypted and not pdf_doc.authenticate(""):
                    logger.warning("Rejected upload: password-protected PDF.")
                    raise TextExtractionError(
                        "This PDF is password-protected and cannot be extracted."
                    )

                page_count = len(pdf_doc)
                if page_count > self.MAX_PDF_PAGES:
                    raise TextExtractionError(f"PDF has {page_count} pages; the limit is {self.MAX_PDF_PAGES} pages.")
                if page_count <= 0:
                    raise TextExtractionError("PDF contains no readable pages.")

                for idx, page in enumerate(pdf_doc, start=1):
                    page_content = page.get_text("text") or ""
                    cleaned_page = self.normalize_whitespace(page_content)
                    pages.append(ExtractedPage(page_number=idx, page_text=cleaned_page))

                    # Render a crisp page snapshot so matching pages always have a visual preview.
                    try:
                        pix = page.get_pixmap(dpi=110, alpha=False)
                        preview_bytes = pix.tobytes("png")
                        assets.append(
                            ExtractedAsset(
                                page_number=idx,
                                asset_type="page_preview",
                                content=preview_bytes,
                                extension="png",
                                mime_type="image/png",
                                width=int(pix.width),
                                height=int(pix.height),
                                caption=f"Page {idx} Snapshot",
                            )
                        )
                    except Exception as exc:
                        logger.warning("Could not render preview for PDF page %d: %s", idx, exc)

                    if len(assets) >= self.MAX_VISUAL_ASSETS:
                        continue
                    # Extract embedded raster figures/reference images from each page.
                    for img_info in page.get_images(full=True):
                        xref = int(img_info[0])
                        if xref in seen_xrefs:
                            continue
                        seen_xrefs.add(xref)
                        try:
                            extracted_img = pdf_doc.extract_image(xref)
                            img_bytes = extracted_img.get("image")
                            img_ext = str(extracted_img.get("ext", "png")).lower()
                            width = int(extracted_img.get("width", 0))
                            height = int(extracted_img.get("height", 0))
                            if (
                                not img_bytes
                                or width < self.MIN_EMBEDDED_IMAGE_PX
                                or height < self.MIN_EMBEDDED_IMAGE_PX
                                or width * height > self.MAX_IMAGE_PIXELS
                                or img_ext not in {"png", "jpg", "jpeg", "webp"}
                            ):
                                continue

                            mime_type = (
                                "image/jpeg"
                                if img_ext in {"jpg", "jpeg"}
                                else f"image/{img_ext}"
                            )
                            assets.append(
                                ExtractedAsset(
                                    page_number=idx,
                                    asset_type="embedded_image",
                                    content=img_bytes,
                                    extension="jpg" if img_ext == "jpeg" else img_ext,
                                    mime_type=mime_type,
                                    width=width,
                                    height=height,
                                    caption=f"Page {idx} Embedded Reference Image ({width}x{height})",
                                )
                            )
                        except Exception as exc:
                            logger.warning(
                                "Skipping unreadable embedded image xref=%d on page %d: %s",
                                xref,
                                idx,
                                exc,
                            )
        except (InvalidDocumentContentError, TextExtractionError):
            raise
        except Exception as exc:
            logger.warning("Rejected corrupted PDF upload: %s", exc)
            raise TextExtractionError(
                f"Corrupted or unreadable PDF file: {exc}"
            ) from exc

        combined_text = self.normalize_whitespace(
            "\n\n".join(p.page_text for p in pages if p.page_text)
        )
        logger.info(
            "Extracted PDF via PyMuPDF: pages=%d chars=%d visual_assets=%d",
            page_count,
            len(combined_text),
            len(assets),
        )
        return self._build_result(
            combined_text, page_count=page_count, pages=pages, assets=assets
        )

    def _extract_txt(self, file_bytes: bytes) -> ExtractionResult:
        if b"\x00" in file_bytes:
            logger.warning("Rejected .txt upload containing NUL binary bytes.")
            raise InvalidDocumentContentError(
                "File appears to be binary content rather than plain text (.txt)."
            )

        leading = file_bytes[:32].lstrip()
        for signature, label in self._BINARY_SIGNATURES:
            if leading.startswith(signature):
                logger.warning("Rejected .txt upload matching %s signature.", label)
                raise InvalidDocumentContentError(
                    f"File content appears to be a {label}, not a plain text (.txt) file."
                )

        decoded: str | None = None
        for encoding in ("utf-8-sig", "utf-8", "cp1252"):
            try:
                decoded = file_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if decoded is None:
            logger.warning("Rejected .txt upload: failed UTF-8/CP1252 text decoding.")
            raise InvalidDocumentContentError(
                "Unable to decode file as valid UTF-8 or Windows-1252 plain text."
            )

        control_chars = sum(
            1
            for ch in decoded
            if (ord(ch) < 32 and ch not in "\n\r\t\f\v") or ord(ch) == 127
        )
        if control_chars > 0:
            logger.warning(
                "Rejected .txt upload containing %d binary control characters.",
                control_chars,
            )
            raise InvalidDocumentContentError(
                "File contains non-text control characters and cannot be indexed as .txt."
            )

        cleaned_text = self.normalize_whitespace(decoded)
        page_count = 1 if cleaned_text else 0
        pages = (
            [ExtractedPage(page_number=1, page_text=cleaned_text)]
            if cleaned_text
            else []
        )
        logger.info("Extracted TXT text: chars=%d", len(cleaned_text))
        return self._build_result(cleaned_text, page_count=page_count, pages=pages)

    def _extract_reference_image(
        self,
        file_bytes: bytes,
        ext: str,
        reference_text: str,
        filename: str,
    ) -> ExtractionResult:
        """Validate standalone reference image bytes and index reference caption/metadata."""
        if not self._matches_image_signature(file_bytes, ext):
            raise InvalidDocumentContentError(
                f"File content does not match a valid .{ext.upper()} image."
            )

        try:
            import fitz

            with fitz.open(stream=file_bytes, filetype=ext) as img_doc:
                pix = img_doc[0].get_pixmap()
                width = int(pix.width)
                height = int(pix.height)
                if width * height > self.MAX_IMAGE_PIXELS:
                    raise TextExtractionError("Image dimensions exceed the safe processing limit.")
        except Exception as exc:
            logger.warning("Rejected corrupted reference image '%s': %s", filename, exc)
            raise TextExtractionError(
                f"Corrupted or unreadable image file: {exc}"
            ) from exc

        cleaned_ref = self.normalize_whitespace(reference_text)
        readable_stem = self.normalize_whitespace(
            re.sub(r"[_\-]+", " ", filename.rsplit(".", 1)[0]) if "." in filename else filename
        )
        indexed_text = cleaned_ref or readable_stem
        mime_type = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"

        pages = [ExtractedPage(page_number=1, page_text=indexed_text)] if indexed_text else []
        assets = [
            ExtractedAsset(
                page_number=1,
                asset_type="reference_image",
                content=file_bytes,
                extension="jpg" if ext == "jpeg" else ext,
                mime_type=mime_type,
                width=width,
                height=height,
                caption=cleaned_ref or f"Reference Image ({width}x{height})",
            )
        ]
        logger.info(
            "Validated reference image '%s' (%dx%d), ref_chars=%d",
            filename,
            width,
            height,
            len(indexed_text),
        )
        return self._build_result(
            indexed_text, page_count=1, pages=pages, assets=assets
        )

    @staticmethod
    def _matches_image_signature(file_bytes: bytes, ext: str) -> bool:
        if ext == "png":
            return file_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        if ext in {"jpg", "jpeg"}:
            return file_bytes.startswith(b"\xff\xd8\xff")
        if ext == "webp":
            return file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP"
        return False

    @staticmethod
    def _build_result(
        text: str,
        page_count: int,
        pages: list[ExtractedPage] | None = None,
        assets: list[ExtractedAsset] | None = None,
    ) -> ExtractionResult:
        if len(text) > TextExtractionService.MAX_EXTRACTED_CHARS:
            text = text[: TextExtractionService.MAX_EXTRACTED_CHARS]
        words = text.split() if text else []
        word_count = len(words)
        char_count = len(text)
        status = "indexed" if (word_count > 0 or (assets and len(assets) > 0)) else "no_text_detected"
        return ExtractionResult(
            text=text,
            page_count=page_count,
            word_count=word_count,
            char_count=char_count,
            status=status,
            pages=pages or [],
            assets=assets or [],
        )
