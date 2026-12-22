"""Healthcare users, patients, document metadata and audit storage.

This module deliberately keeps the original document repository intact and
adds hospital domain tables beside it. SQLite is suitable for a single
application instance; the schema is intentionally relational so it can be
ported to PostgreSQL/RDS for multi-instance production deployment.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from werkzeug.security import check_password_hash, generate_password_hash

ROLES = {
    "admin",
    "doctor",
    "nurse",
    "receptionist",
    "lab_technician",
    "radiologist",
    "medical_records",
    "patient",
}

# Permission names are checked in routes. Patient access is additionally
# restricted to the patient record linked to the user account.
# Three separate modules (Admin / Doctor / Patient) plus supporting staff roles.
# A permission a role does not hold means: the menu/action is hidden in the UI
# AND the route is blocked server-side. Patient access is additionally
# restricted to the patient record linked to the user account.
ROLE_PERMISSIONS: dict[str, set[str]] = {
    # Admin module: full hospital administration.
    "admin": {"*"},
    # Doctor module: own panel, appointment inbox (accept/reject), total
    # appointments, patients (view only), clinical search/records, verify.
    # No audit trail, no analytics, no patient registration, no booking.
    "doctor": {"patients:view", "documents:view", "documents:upload", "documents:download", "documents:verify", "search", "appointments:doctor", "appointments:view"},
    # Supporting staff roles.
    "nurse": {"patients:view", "documents:view", "documents:upload", "search", "appointments:view"},
    "receptionist": {"patients:view", "patients:create", "patients:update", "documents:upload", "appointments:view", "appointments:book"},
    "lab_technician": {"patients:view", "documents:view", "documents:upload", "search"},
    "radiologist": {"patients:view", "documents:view", "documents:upload", "documents:download", "search"},
    "medical_records": {"patients:view", "patients:create", "patients:update", "documents:view", "documents:upload", "documents:download", "documents:verify", "documents:delete", "search", "audit:view", "analytics:view", "appointments:view"},
    # Patient module: own dashboard, own appointments + booking, own records
    # only. No registry, no other patients, no upload/verify/search/audit.
    "patient": {"documents:view", "documents:download", "appointments:patient", "appointments:book"},
}

# Module identity shown in each panel.
ROLE_MODULES = {
    "admin": "Admin Module",
    "doctor": "Doctor Module",
    "patient": "Patient Module",
    "nurse": "Nursing Module",
    "receptionist": "Reception Module",
    "lab_technician": "Laboratory Module",
    "radiologist": "Radiology Module",
    "medical_records": "Medical Records Module",
}

APPOINTMENT_STATUSES = ("pending", "accepted", "rejected")

DOCUMENT_CATEGORIES = [
    "Admission Form",
    "Discharge Summary",
    "Prescription",
    "Lab Report",
    "Radiology Report",
    "Medical Image",
    "Consent Form",
    "Insurance Document",
    "Referral Letter",
    "Clinical Note",
    "Other",
]

DEPARTMENTS = [
    "General Medicine",
    "Cardiology",
    "Orthopaedics",
    "Paediatrics",
    "Gynaecology",
    "Neurology",
    "Radiology",
    "Laboratory",
    "Emergency",
    "Surgery",
    "Administration",
    "Pulmonology",
    "Nephrology",
    "Ophthalmology",
    "ENT",
]


# Demonstration doctor roster per department, used for the Preferred
# Doctor dropdown in Book Appointment. Replace with the hospital's real
# roster before production use.
DOCTORS_BY_DEPARTMENT = {
    "General Medicine": ["Dr Suresh Kumar", "Dr Lakshmi Prasad", "Dr Imran Shaik"],
    "Cardiology": ["Dr Meera Rao", "Dr Vikram Reddy", "Dr Sana Khan"],
    "Orthopaedics": ["Dr Rohan Shah", "Dr Deepak Varma", "Dr Nisha Pillai"],
    "Paediatrics": ["Dr Priya Nair", "Dr Karthik Menon", "Dr Divya Sharma"],
    "Gynaecology": ["Dr Kavitha Reddy", "Dr Anitha Rao", "Dr Farah Ahmed"],
    "Neurology": ["Dr Arjun Menon", "Dr Ritu Malhotra", "Dr Joseph Mathew"],
    "Radiology": ["Dr Ananya Iyer", "Dr Harish Chandra", "Dr Sneha Kulkarni"],
    "Laboratory": ["Dr Manoj Gupta", "Dr Rekha Nair", "Dr Sameer Patel"],
    "Emergency": ["Dr Aditya Singh", "Dr Mary Thomas", "Dr Rahul Verma"],
    "Surgery": ["Dr Nikhil Desai", "Dr Shalini Gupta", "Dr George Abraham"],
    "Administration": ["Dr Ashok Mehta", "Dr Vandana Joshi"],
    "Pulmonology": ["Dr Kiran Bhatt", "Dr Ayesha Siddiqui", "Dr Thomas George"],
    "Nephrology": ["Dr Rajesh Khanna", "Dr Sunitha Reddy", "Dr Bilal Hussain"],
    "Ophthalmology": ["Dr Neha Agarwal", "Dr Prakash Rao", "Dr Irene D'Souza"],
    "ENT": ["Dr Varun Chopra", "Dr Meena Krishnan", "Dr Daniel Paul"],
}

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def has_permission(user: dict[str, Any] | None, permission: str) -> bool:
    if not user:
        return False
    permissions = ROLE_PERMISSIONS.get(str(user.get("role", "")), set())
    return "*" in permissions or permission in permissions


class HealthcareRepository:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db_file = Path(self.db_path)
        db_file.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_file), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL,
                    department TEXT NOT NULL DEFAULT '',
                    patient_id TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT
                );
                CREATE TABLE IF NOT EXISTS patients (
                    patient_id TEXT PRIMARY KEY,
                    mrn TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    date_of_birth TEXT NOT NULL DEFAULT '',
                    gender TEXT NOT NULL DEFAULT '',
                    blood_group TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    email TEXT NOT NULL DEFAULT '',
                    address TEXT NOT NULL DEFAULT '',
                    emergency_contact_name TEXT NOT NULL DEFAULT '',
                    emergency_contact_phone TEXT NOT NULL DEFAULT '',
                    allergies TEXT NOT NULL DEFAULT '',
                    chronic_conditions TEXT NOT NULL DEFAULT '',
                    primary_department TEXT NOT NULL DEFAULT 'General Medicine',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    audit_id TEXT PRIMARY KEY,
                    user_id TEXT,
                    username TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL DEFAULT '',
                    entity_id TEXT NOT NULL DEFAULT '',
                    patient_id TEXT NOT NULL DEFAULT '',
                    details TEXT NOT NULL DEFAULT '',
                    ip_address TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS appointments (
                    appointment_id TEXT PRIMARY KEY,
                    reference_code TEXT NOT NULL UNIQUE,
                    patient_name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    email TEXT NOT NULL DEFAULT '',
                    department TEXT NOT NULL,
                    doctor_name TEXT NOT NULL DEFAULT '',
                    preferred_date TEXT NOT NULL,
                    preferred_time TEXT NOT NULL,
                    visit_type TEXT NOT NULL DEFAULT 'Hospital Visit',
                    reason TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    patient_id TEXT NOT NULL DEFAULT '',
                    booked_by_user_id TEXT NOT NULL DEFAULT '',
                    booked_by_username TEXT NOT NULL DEFAULT '',
                    booked_by_role TEXT NOT NULL DEFAULT 'public',
                    decided_by_user_id TEXT NOT NULL DEFAULT '',
                    decided_by_name TEXT NOT NULL DEFAULT '',
                    decided_at TEXT NOT NULL DEFAULT '',
                    decision_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_appointments_date ON appointments(preferred_date, preferred_time);
                CREATE INDEX IF NOT EXISTS idx_patients_name ON patients(full_name);
                CREATE INDEX IF NOT EXISTS idx_patients_mrn ON patients(mrn);
                CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_patient ON audit_log(patient_id, created_at DESC);
                """
            )
            # Extend the original documents table in-place for existing installs.
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(documents)").fetchall()}
            additions = {
                "patient_id": "TEXT NOT NULL DEFAULT ''",
                "category": "TEXT NOT NULL DEFAULT 'Other'",
                "department": "TEXT NOT NULL DEFAULT 'General Medicine'",
                "encounter_type": "TEXT NOT NULL DEFAULT 'Outpatient'",
                "document_date": "TEXT NOT NULL DEFAULT ''",
                "sensitivity": "TEXT NOT NULL DEFAULT 'confidential'",
                "workflow_status": "TEXT NOT NULL DEFAULT 'pending_review'",
                "uploaded_by": "TEXT NOT NULL DEFAULT ''",
                "verified_by": "TEXT NOT NULL DEFAULT ''",
                "verified_at": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in additions.items():
                if name not in cols:
                    conn.execute(f"ALTER TABLE documents ADD COLUMN {name} {definition}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_patient ON documents(patient_id, upload_timestamp DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_category ON documents(category)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_department ON documents(department)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_workflow ON documents(workflow_status)")
            # Extend appointments in-place so an existing database (and the
            # user's uploads/.env beside it) survives this update untouched.
            appt_cols = {row["name"] for row in conn.execute("PRAGMA table_info(appointments)").fetchall()}
            appt_additions = {
                "patient_id": "TEXT NOT NULL DEFAULT ''",
                "booked_by_user_id": "TEXT NOT NULL DEFAULT ''",
                "booked_by_username": "TEXT NOT NULL DEFAULT ''",
                "booked_by_role": "TEXT NOT NULL DEFAULT 'public'",
                "decided_by_user_id": "TEXT NOT NULL DEFAULT ''",
                "decided_by_name": "TEXT NOT NULL DEFAULT ''",
                "decided_at": "TEXT NOT NULL DEFAULT ''",
                "decision_note": "TEXT NOT NULL DEFAULT ''",
            }
            for name, definition in appt_additions.items():
                if name not in appt_cols:
                    conn.execute(f"ALTER TABLE appointments ADD COLUMN {name} {definition}")
            # Old status name for a request awaiting the doctor.
            conn.execute("UPDATE appointments SET status='pending' WHERE status='requested'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_appointments_status ON appointments(status, preferred_date, preferred_time)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_appointments_patient ON appointments(patient_id, preferred_date)")

    # Users -------------------------------------------------------------
    def create_user(self, *, username: str, email: str, full_name: str, password: str, role: str, department: str = "", patient_id: str | None = None, must_change_password: bool = False) -> dict[str, Any]:
        if role not in ROLES:
            raise ValueError(f"Unsupported role: {role}")
        user_id = str(uuid.uuid4())
        with self._connection() as conn:
            conn.execute(
                """INSERT INTO users(user_id, username, email, full_name, password_hash, role, department, patient_id, must_change_password, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, username.strip().lower(), email.strip().lower(), full_name.strip(), generate_password_hash(password), role, department, patient_id, int(must_change_password), utc_now()),
            )
        return self.get_user(user_id) or {}

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT user_id, username, email, full_name, role, department, patient_id, is_active, must_change_password, created_at, last_login_at FROM users WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def authenticate(self, username_or_email: str, password: str) -> dict[str, Any] | None:
        identity = username_or_email.strip().lower()
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE (username=? OR email=?) AND is_active=1", (identity, identity)).fetchone()
            if not row or not check_password_hash(row["password_hash"], password):
                return None
            conn.execute("UPDATE users SET last_login_at=? WHERE user_id=?", (utc_now(), row["user_id"]))
        return self.get_user(row["user_id"])

    def user_count(self) -> int:
        with self._connection() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])

    # Patients ----------------------------------------------------------
    def create_patient(self, data: dict[str, Any], created_by: str = "") -> dict[str, Any]:
        patient_id = str(uuid.uuid4())
        now = utc_now()
        mrn = str(data.get("mrn") or "").strip().upper() or self._next_mrn()
        values = {
            "patient_id": patient_id,
            "mrn": mrn,
            "full_name": str(data.get("full_name", "")).strip(),
            "date_of_birth": str(data.get("date_of_birth", "")).strip(),
            "gender": str(data.get("gender", "")).strip(),
            "blood_group": str(data.get("blood_group", "")).strip().upper(),
            "phone": str(data.get("phone", "")).strip(),
            "email": str(data.get("email", "")).strip().lower(),
            "address": str(data.get("address", "")).strip(),
            "emergency_contact_name": str(data.get("emergency_contact_name", "")).strip(),
            "emergency_contact_phone": str(data.get("emergency_contact_phone", "")).strip(),
            "allergies": str(data.get("allergies", "")).strip(),
            "chronic_conditions": str(data.get("chronic_conditions", "")).strip(),
            "primary_department": str(data.get("primary_department", "General Medicine")).strip() or "General Medicine",
            "status": str(data.get("status", "active")).strip() or "active",
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
        }
        if not values["full_name"]:
            raise ValueError("Patient full name is required.")
        cols = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        with self._connection() as conn:
            conn.execute(f"INSERT INTO patients({cols}) VALUES ({placeholders})", tuple(values.values()))
        return self.get_patient(patient_id) or values

    def _next_mrn(self) -> str:
        with self._connection() as conn:
            count = int(conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]) + 1
        return f"MRN-{datetime.now(timezone.utc).year}-{count:06d}"

    def get_patient(self, patient_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM patients WHERE patient_id=?", (patient_id,)).fetchone()
        return dict(row) if row else None

    def list_patients(self, query: str = "", limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        pattern = f"%{query.strip()}%"
        with self._connection() as conn:
            rows = conn.execute(
                """SELECT p.*, COUNT(d.document_id) AS document_count
                   FROM patients p LEFT JOIN documents d ON d.patient_id=p.patient_id
                   WHERE (?='' OR p.full_name LIKE ? OR p.mrn LIKE ? OR p.phone LIKE ?)
                   GROUP BY p.patient_id ORDER BY p.updated_at DESC LIMIT ? OFFSET ?""",
                (query.strip(), pattern, pattern, pattern, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_patient(self, patient_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        allowed = ["full_name", "date_of_birth", "gender", "blood_group", "phone", "email", "address", "emergency_contact_name", "emergency_contact_phone", "allergies", "chronic_conditions", "primary_department", "status"]
        updates = {k: str(data[k]).strip() for k in allowed if k in data}
        if not updates:
            return self.get_patient(patient_id)
        updates["updated_at"] = utc_now()
        assignments = ", ".join(f"{k}=?" for k in updates)
        with self._connection() as conn:
            cursor = conn.execute(f"UPDATE patients SET {assignments} WHERE patient_id=?", (*updates.values(), patient_id))
            if cursor.rowcount == 0:
                return None
        return self.get_patient(patient_id)

    # Document metadata -------------------------------------------------
    def set_document_metadata(self, document_id: str, metadata: dict[str, Any]) -> None:
        allowed = ["patient_id", "category", "department", "encounter_type", "document_date", "sensitivity", "workflow_status", "uploaded_by"]
        updates = {k: str(metadata.get(k, "")).strip() for k in allowed if k in metadata}
        if not updates:
            return
        assignments = ", ".join(f"{k}=?" for k in updates)
        with self._connection() as conn:
            conn.execute(f"UPDATE documents SET {assignments} WHERE document_id=?", (*updates.values(), document_id))

    def document_metadata(self, document_id: str) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                """SELECT d.patient_id, d.category, d.department, d.encounter_type, d.document_date,
                          d.sensitivity, d.workflow_status, d.uploaded_by, d.verified_by, d.verified_at,
                          p.full_name AS patient_name, p.mrn AS patient_mrn
                   FROM documents d LEFT JOIN patients p ON p.patient_id=d.patient_id
                   WHERE d.document_id=?""",
                (document_id,),
            ).fetchone()
        return dict(row) if row else {}

    def enrich_documents(self, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**doc, **self.document_metadata(str(doc.get("document_id", "")))} for doc in documents]

    def verify_document(self, document_id: str, verified_by: str) -> bool:
        with self._connection() as conn:
            cursor = conn.execute(
                "UPDATE documents SET workflow_status='verified', verified_by=?, verified_at=? WHERE document_id=?",
                (verified_by, utc_now(), document_id),
            )
            return cursor.rowcount > 0

    def dashboard_stats(self) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        with self._connection() as conn:
            total_patients = int(conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0])
            pending = int(conn.execute("SELECT COUNT(*) FROM documents WHERE workflow_status='pending_review'").fetchone()[0])
            verified = int(conn.execute("SELECT COUNT(*) FROM documents WHERE workflow_status='verified'").fetchone()[0])
            today_docs = int(conn.execute("SELECT COUNT(*) FROM documents WHERE substr(upload_timestamp,1,10)=?", (today,)).fetchone()[0])
            categories = [dict(r) for r in conn.execute("SELECT category, COUNT(*) AS count FROM documents GROUP BY category ORDER BY count DESC").fetchall()]
            departments = [dict(r) for r in conn.execute("SELECT department, COUNT(*) AS count FROM documents GROUP BY department ORDER BY count DESC").fetchall()]
        return {
            "total_patients": total_patients,
            "pending_review": pending,
            "verified_documents": verified,
            "documents_today": today_docs,
            "by_category": categories,
            "by_department": departments,
        }

    # Audit -------------------------------------------------------------
    def audit(self, *, user: dict[str, Any] | None, action: str, entity_type: str = "", entity_id: str = "", patient_id: str = "", details: str = "", ip_address: str = "") -> None:
        with self._connection() as conn:
            conn.execute(
                """INSERT INTO audit_log(audit_id, user_id, username, role, action, entity_type, entity_id, patient_id, details, ip_address, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), (user or {}).get("user_id"), (user or {}).get("username", ""), (user or {}).get("role", ""), action, entity_type, entity_id, patient_id, details[:1000], ip_address, utc_now()),
            )

    def list_audit(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        return [dict(row) for row in rows]

    def seed_demo_data(self) -> None:
        """Create synthetic demo users/patients only when explicitly enabled."""
        if self.user_count() > 0:
            return
        patients = [
            self.create_patient({"mrn": "MRN-DEMO-0001", "full_name": "Asha Demo Patient", "date_of_birth": "1990-04-12", "gender": "Female", "blood_group": "B+", "phone": "+91 90000 00001", "allergies": "Penicillin", "chronic_conditions": "Hypertension", "primary_department": "Cardiology"}, created_by="seed"),
            self.create_patient({"mrn": "MRN-DEMO-0002", "full_name": "Ravi Demo Patient", "date_of_birth": "1985-09-03", "gender": "Male", "blood_group": "O+", "phone": "+91 90000 00002", "allergies": "None known", "chronic_conditions": "Type 2 Diabetes", "primary_department": "General Medicine"}, created_by="seed"),
        ]
        demo_users = [
            ("admin", "admin@hospital.local", "Hospital Administrator", "Admin@12345", "admin", "Administration", None),
            ("doctor", "doctor@hospital.local", "Dr Meera Rao", "Doctor@12345", "doctor", "Cardiology", None),
            ("nurse", "nurse@hospital.local", "Nurse Priya Nair", "Nurse@12345", "nurse", "General Medicine", None),
            ("reception", "reception@hospital.local", "Reception Desk", "Reception@12345", "receptionist", "Administration", None),
            ("records", "records@hospital.local", "Medical Records Officer", "Records@12345", "medical_records", "Administration", None),
            ("patient", "patient@hospital.local", "Asha Demo Patient", "Patient@12345", "patient", "", patients[0]["patient_id"]),
        ]
        for username, email, name, password, role, dept, patient_id in demo_users:
            self.create_user(username=username, email=email, full_name=name, password=password, role=role, department=dept, patient_id=patient_id, must_change_password=True)


    # Appointments ------------------------------------------------------
    # Workflow: Patient module, Admin module, reception or the public page
    # books -> status 'pending' -> the request goes to the Doctor module
    # first -> doctor Accepts or Rejects -> patient and admin see the result.
    def create_appointment(self, data: dict[str, Any], booked_by: dict[str, Any] | None = None, patient_id: str = "") -> dict[str, Any]:
        appointment_id = str(uuid.uuid4())
        reference = "APT-" + appointment_id[:8].upper()
        department = str(data.get("department", "General Medicine")).strip()
        if department not in DEPARTMENTS:
            department = "General Medicine"
        booked_by = booked_by or {}
        values = {
            "appointment_id": appointment_id,
            "reference_code": reference,
            "patient_name": str(data.get("patient_name", "")).strip(),
            "phone": str(data.get("phone", "")).strip(),
            "email": str(data.get("email", "")).strip().lower(),
            "department": department,
            "doctor_name": str(data.get("doctor_name", "")).strip(),
            "preferred_date": str(data.get("preferred_date", "")).strip(),
            "preferred_time": str(data.get("preferred_time", "")).strip(),
            "visit_type": str(data.get("visit_type", "Hospital Visit")).strip() or "Hospital Visit",
            "reason": str(data.get("reason", "")).strip()[:500],
            "status": "pending",
            "patient_id": str(patient_id or data.get("patient_id", "")).strip(),
            "booked_by_user_id": str(booked_by.get("user_id", "")),
            "booked_by_username": str(booked_by.get("username", "")),
            "booked_by_role": str(booked_by.get("role", "public")),
            "decided_by_user_id": "",
            "decided_by_name": "",
            "decided_at": "",
            "decision_note": "",
            "created_at": utc_now(),
        }
        if not values["patient_name"] or not values["phone"] or not values["preferred_date"] or not values["preferred_time"]:
            raise ValueError("Name, phone, preferred date and time are required.")
        cols = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        with self._connection() as conn:
            conn.execute(f"INSERT INTO appointments({cols}) VALUES ({placeholders})", tuple(values.values()))
        return values

    def get_appointment(self, appointment_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM appointments WHERE appointment_id=?", (appointment_id,)).fetchone()
        return dict(row) if row else None

    def list_appointments(self, limit: int = 200, status: str = "", patient_id: str = "") -> list[dict[str, Any]]:
        """Pending requests first (doctor inbox), then accepted, then rejected."""
        clauses, params = [], []
        if status in APPOINTMENT_STATUSES:
            clauses.append("status=?"); params.append(status)
        if patient_id:
            clauses.append("patient_id=?"); params.append(patient_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connection() as conn:
            rows = conn.execute(
                f"""SELECT * FROM appointments {where}
                    ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'accepted' THEN 1 ELSE 2 END,
                             preferred_date, preferred_time, created_at
                    LIMIT ?""",
                (*params, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def decide_appointment(self, appointment_id: str, decision: str, decided_by: dict[str, Any], note: str = "") -> dict[str, Any]:
        """Doctor accepts or rejects a pending request. Raises ValueError if
        the request does not exist or was already decided."""
        if decision not in {"accepted", "rejected"}:
            raise ValueError("Decision must be accepted or rejected.")
        with self._connection() as conn:
            cursor = conn.execute(
                """UPDATE appointments
                   SET status=?, decided_by_user_id=?, decided_by_name=?, decided_at=?, decision_note=?
                   WHERE appointment_id=? AND status='pending'""",
                (decision, str(decided_by.get("user_id", "")), str(decided_by.get("full_name", "")), utc_now(), note.strip()[:500], appointment_id),
            )
            if cursor.rowcount == 0:
                existing = conn.execute("SELECT status FROM appointments WHERE appointment_id=?", (appointment_id,)).fetchone()
                if not existing:
                    raise ValueError("Appointment request not found.")
                raise ValueError(f"This request was already {existing['status']}.")
        return self.get_appointment(appointment_id) or {}

    def appointment_stats(self, patient_id: str = "") -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        where = "WHERE patient_id=?" if patient_id else ""
        params = (patient_id,) if patient_id else ()
        with self._connection() as conn:
            counts = {row["status"]: int(row["c"]) for row in conn.execute(
                f"SELECT status, COUNT(*) AS c FROM appointments {where} GROUP BY status", params).fetchall()}
            today_accepted = int(conn.execute(
                f"SELECT COUNT(*) FROM appointments {where + (' AND' if where else 'WHERE')} status='accepted' AND preferred_date=?",
                (*params, today)).fetchone()[0])
        return {
            "total": sum(counts.values()),
            "pending": counts.get("pending", 0),
            "accepted": counts.get("accepted", 0),
            "rejected": counts.get("rejected", 0),
            "today_accepted": today_accepted,
        }
