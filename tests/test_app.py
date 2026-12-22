"""Automated tests for document upload, visual extraction, reference image search, and corporate UI."""

from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

import fitz  # PyMuPDF

from app import create_app


class DocumentPlatformTestCase(unittest.TestCase):
    """Integration tests using an isolated temporary SQLite DB and uploads folder."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        base_path = Path(self.temp_dir.name)
        self.upload_dir = base_path / "uploads"
        self.db_path = base_path / "test_documents.db"

        self.app = create_app(
            config_name="testing",
            config_overrides={
                "UPLOAD_FOLDER": str(self.upload_dir),
                "SQLITE_DB_PATH": str(self.db_path),
                "SEED_DEMO_DATA": True,
                "SECRET_KEY": "test-secret-key-for-healthcare-tests",
            },
        )
        self.client = self.app.test_client()
        self.login("admin", "Admin@12345")

    def login(self, username: str, password: str):
        self.client.get("/login")
        with self.client.session_transaction() as sess:
            token = sess.get("csrf_token", "")
        return self.client.post("/login", data={"username": username, "password": password, "csrf_token": token})

    def csrf_headers(self):
        with self.client.session_transaction() as sess:
            return {"X-CSRF-Token": sess.get("csrf_token", "")}

    def post_upload(self, data, **_kwargs):
        return self.client.post("/api/documents/upload", data=data, content_type="multipart/form-data", headers=self.csrf_headers())

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @staticmethod
    def _build_png_bytes(width: int = 80, height: int = 80) -> bytes:
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, width, height), False)
        pix.set_rect(pix.irect, (30, 80, 200))
        return pix.tobytes("png")

    @classmethod
    def _build_pdf_with_embedded_image(cls) -> bytes:
        doc = fitz.open()
        page1 = doc.new_page()
        page1.insert_text((72, 72), "Executive summary and financial overview.")

        page2 = doc.new_page()
        page2.insert_text((72, 72), "AWS VPC architecture reference diagram.")
        png_bytes = cls._build_png_bytes(96, 96)
        page2.insert_image(fitz.Rect(72, 110, 220, 258), stream=png_bytes)

        pdf_bytes = doc.tobytes()
        doc.close()
        return pdf_bytes

    def test_all_module_pages_health_and_config(self) -> None:
        self.assertEqual(self.app.config["MAX_CONTENT_LENGTH"], 10 * 1024 * 1024)
        self.assertEqual(
            self.app.config["ALLOWED_EXTENSIONS"],
            {"pdf", "txt", "png", "jpg", "jpeg", "webp"},
        )

        expected_pages = [
            ("/dashboard", b"Hospital Dashboard"),
            ("/upload", b"Upload Medical Record"),
            ("/search", b"Clinical Search"),
            ("/documents", b"Medical Records"),
            ("/statistics", b"Hospital Reports &amp; Analytics"),
        ]
        for path, marker in expected_pages:
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, f"Expected 200 for {path}")
            self.assertIn(marker, res.data, f"Missing expected content on {path}")

        health_res = self.client.get("/health")
        self.assertEqual(health_res.status_code, 200)
        payload = health_res.get_json()
        self.assertEqual(payload["status"], "healthy")
        self.assertEqual(payload, {"status": "healthy"})

    def test_empty_stats_and_no_fake_search_results(self) -> None:
        stats = self.client.get("/api/stats").get_json()
        self.assertEqual(stats["total_documents"], 0)
        self.assertEqual(stats["total_visual_assets"], 0)

        search_data = self.client.get("/api/search?q=serverless").get_json()
        self.assertEqual(search_data["total_matches"], 0)
        self.assertEqual(search_data["results"], [])

    def test_rejects_unsupported_empty_oversized_and_spoofed_files(self) -> None:
        bad_ext_res = self.post_upload(
            data={"file": (io.BytesIO(b"hello"), "notes.docx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_ext_res.status_code, 400)

        empty_res = self.post_upload(
            data={"file": (io.BytesIO(b""), "empty.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(empty_res.status_code, 400)

        fake_pdf_res = self.post_upload(
            data={"file": (io.BytesIO(b"Not really a PDF"), "spoofed.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_pdf_res.status_code, 400)

        fake_txt_res = self.post_upload(
            data={"file": (io.BytesIO(b"\x89PNG\r\n\x1a\n\x00\x00\x00"), "spoofed.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_txt_res.status_code, 400)

        fake_png_res = self.post_upload(
            data={"file": (io.BytesIO(b"plain text disguised as png"), "fake.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fake_png_res.status_code, 400)

        corrupt_pdf_res = self.post_upload(
            data={"file": (io.BytesIO(b"%PDF-1.4\ncorrupted-bytes-here"), "broken.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(corrupt_pdf_res.status_code, 422)

        oversized = b"A" * (10 * 1024 * 1024 + 1)
        oversized_res = self.post_upload(
            data={"file": (io.BytesIO(oversized), "huge.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(oversized_res.status_code, 413)

        self.assertEqual(self.client.get("/api/documents").get_json()["count"], 0)
        self.assertEqual(list(self.upload_dir.glob("*")), [])

    def test_txt_upload_normalization_sqlite_schema_and_collision_safety(self) -> None:
        raw_content = (
            "  AWS   Lambda\t\tenables   serverless\u00a0computing.\r\n"
            "\r\n\r\n\r\n"
            "Amazon   S3   stores   documents.  \r\n"
        ).encode("utf-8")
        res1 = self.post_upload(
            data={"file": (io.BytesIO(raw_content), "notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res1.status_code, 201)
        doc1 = res1.get_json()["document"]

        res2 = self.post_upload(
            data={"file": (io.BytesIO(b"Second notes version."), "notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res2.status_code, 201)
        doc2 = res2.get_json()["document"]

        self.assertNotEqual(doc1["document_id"], doc2["document_id"])
        self.assertNotEqual(doc1["storage_key"], doc2["storage_key"])

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT document_id, filename, storage_key, extracted_text,
                   upload_timestamp, file_size, file_type
            FROM documents
            WHERE document_id = ?
            """,
            (doc1["document_id"],),
        ).fetchone()
        conn.close()

        self.assertIsNotNone(row)
        self.assertEqual(
            row["extracted_text"],
            "AWS Lambda enables serverless computing.\n\nAmazon S3 stores documents.",
        )

    def test_path_traversal_filename_rejected(self) -> None:
        res = self.post_upload(
            data={"file": (io.BytesIO(b"safe text"), "../../outside.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("path traversal", res.get_json()["error"].lower())

    def test_pdf_search_returns_matching_page_snapshot_and_embedded_images(self) -> None:
        pdf_bytes = self._build_pdf_with_embedded_image()
        upload_res = self.post_upload(
            data={"file": (io.BytesIO(pdf_bytes), "cloud_blueprint.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_res.status_code, 201)
        doc = upload_res.get_json()["document"]
        self.assertEqual(doc["page_count"], 2)
        # 2 page previews + 1 embedded image on page 2 = 3 assets
        self.assertEqual(doc["asset_count"], 3)

        # Search text that appears only on page 2
        search_res = self.client.get("/api/search?q=architecture+diagram&visual_only=true")
        self.assertEqual(search_res.status_code, 200)
        payload = search_res.get_json()
        self.assertEqual(payload["total_matches"], 1)

        result = payload["results"][0]
        self.assertEqual(result["matched_pages"], [2])
        asset_types = {img["asset_type"] for img in result["images"]}
        self.assertIn("embedded_image", asset_types)
        self.assertIn("page_preview", asset_types)

        # Serve the returned reference image URL directly
        img_res = self.client.get(result["images"][0]["url"])
        self.assertEqual(img_res.status_code, 200)
        self.assertTrue(img_res.mimetype.startswith("image/"))

    def test_reference_image_upload_search_and_cleanup(self) -> None:
        png_bytes = self._build_png_bytes(120, 90)
        upload_res = self.post_upload(
            data={
                "file": (io.BytesIO(png_bytes), "network_topology.png"),
                "reference_text": "Corporate Kubernetes cluster ingress diagram",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_res.status_code, 201)
        doc = upload_res.get_json()["document"]
        self.assertEqual(doc["file_type"], "png")
        self.assertEqual(doc["asset_count"], 1)

        search_res = self.client.get("/api/search?q=Kubernetes+ingress").get_json()
        self.assertEqual(search_res["total_matches"], 1)
        images = search_res["results"][0]["images"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["asset_type"], "reference_image")

        img_res = self.client.get(images[0]["url"])
        self.assertEqual(img_res.status_code, 200)
        self.assertEqual(img_res.data, png_bytes)

        # Deleting the document removes both DB entries and file on disk
        del_res = self.client.delete(f"/api/documents/{doc['document_id']}", headers=self.csrf_headers())
        self.assertEqual(del_res.status_code, 200)
        self.assertFalse((self.upload_dir / doc["storage_key"]).exists())


if __name__ == "__main__":
    unittest.main()
