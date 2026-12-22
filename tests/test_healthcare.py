"""Healthcare auth, patient, workflow and audit tests."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from app import create_app


class HealthcareTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name)
        self.app = create_app(
            config_name="testing",
            config_overrides={
                "UPLOAD_FOLDER": str(base / "uploads"),
                "SQLITE_DB_PATH": str(base / "test.db"),
                "SEED_DEMO_DATA": True,
                "SECRET_KEY": "test-secret-key-for-healthcare-tests",
            },
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self, username, password):
        self.client.get("/login")
        with self.client.session_transaction() as sess:
            token = sess.get("csrf_token", "")
        return self.client.post("/login", data={"username": username, "password": password, "csrf_token": token})

    def headers(self):
        with self.client.session_transaction() as sess:
            return {"X-CSRF-Token": sess.get("csrf_token", "")}

    def test_public_pages_and_auth_required(self):
        for path in ["/", "/departments", "/doctors", "/health-packages", "/patient-stories", "/book-appointment", "/about", "/features", "/faq", "/contact", "/privacy-security", "/login"]:
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/api/documents").status_code, 401)
        self.assertEqual(self.client.get("/patients").status_code, 302)

    def test_patient_registration_upload_verify_and_audit(self):
        self.assertEqual(self.login("reception", "Reception@12345").status_code, 302)
        created = self.client.post(
            "/api/patients",
            json={"full_name": "Test Patient", "blood_group": "A+", "primary_department": "Cardiology", "allergies": "Dust"},
            headers=self.headers(),
        )
        self.assertEqual(created.status_code, 201)
        patient = created.get_json()["patient"]
        self.assertTrue(patient["mrn"].startswith("MRN-"))

        upload = self.client.post(
            "/api/documents/upload",
            data={
                "file": (io.BytesIO(b"ECG report shows normal sinus rhythm."), "ecg.txt"),
                "patient_id": patient["patient_id"],
                "category": "Lab Report",
                "department": "Cardiology",
            },
            content_type="multipart/form-data",
            headers=self.headers(),
        )
        self.assertEqual(upload.status_code, 201)
        doc = upload.get_json()["document"]
        self.assertEqual(doc["patient_id"], patient["patient_id"])
        self.assertEqual(doc["workflow_status"], "pending_review")

        # Reception cannot verify; doctor can.
        denied = self.client.post(f"/api/documents/{doc['document_id']}/verify", headers=self.headers())
        self.assertEqual(denied.status_code, 403)
        self.client.post("/logout", data={"csrf_token": self.headers()["X-CSRF-Token"]})
        self.login("doctor", "Doctor@12345")
        verified = self.client.post(f"/api/documents/{doc['document_id']}/verify", headers=self.headers())
        self.assertEqual(verified.status_code, 200)

        search = self.client.get("/api/search?q=ECG&category=Lab%20Report")
        self.assertEqual(search.get_json()["total_matches"], 1)

        self.client.post("/logout", data={"csrf_token": self.headers()["X-CSRF-Token"]})
        self.login("records", "Records@12345")
        audit = self.client.get("/api/audit").get_json()["audit_log"]
        actions = {entry["action"] for entry in audit}
        self.assertTrue({"patient.create", "document.upload", "document.verify", "document.search"}.issubset(actions))

    def test_patient_only_sees_own_documents(self):
        self.login("admin", "Admin@12345")
        patients = self.client.get("/api/patients").get_json()["patients"]
        demo_patient = next(p for p in patients if p["mrn"] == "MRN-DEMO-0001")
        other_patient = next(p for p in patients if p["mrn"] == "MRN-DEMO-0002")
        for patient, text in [(demo_patient, b"Asha confidential report"), (other_patient, b"Ravi confidential report")]:
            res = self.client.post(
                "/api/documents/upload",
                data={"file": (io.BytesIO(text), "report.txt"), "patient_id": patient["patient_id"], "category": "Lab Report", "department": "Laboratory"},
                content_type="multipart/form-data",
                headers=self.headers(),
            )
            self.assertEqual(res.status_code, 201)
        self.client.post("/logout", data={"csrf_token": self.headers()["X-CSRF-Token"]})
        self.login("patient", "Patient@12345")
        docs = self.client.get("/api/documents").get_json()["documents"]
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["patient_id"], demo_patient["patient_id"])
        self.assertEqual(self.client.get("/api/search?q=Ravi").get_json()["total_matches"], 0)


if __name__ == "__main__":
    unittest.main()
