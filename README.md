# MedVault — Hospital Medical Records Platform

Industry-grade healthcare edition of the Document Search Platform for hospitals and clinics.

## Highlights
- Three separate modules — **Admin, Doctor, Patient** — each with its own panel, menus and permissions, plus Nurse, Receptionist, Lab Technician, Radiologist and Medical Records staff roles
- Appointment workflow: Patient/Admin booking → **Pending Doctor Review** → doctor **Accepts or Rejects** → patient and admin see the decision
- Patient registry with MRN, demographics, blood group, allergies, chronic conditions and department
- Medical document upload linked to patient, category, department, encounter and document date
- Prescriptions, lab reports, radiology, discharge summaries, consent, insurance and clinical notes
- PDF/TXT/image extraction, page previews, embedded visuals and clinical keyword search
- Pending-review → verified workflow
- Patient-only access to own records
- Complete audit trail for login, view, upload, download, search, verify and delete
- Admin dashboard and analytics; doctor appointment inbox and total appointments list; patient dashboard with my appointments and my records
- Public About, Features, FAQ, Contact and Privacy & Security pages
- Dark/light themes, collapsible sidebar, Ctrl+K search, upload progress and responsive UI
- CSRF protection, security headers, login throttling, upload/PDF processing limits


## Modules and access matrix

Each role signs in to its own module panel. Anything a role has no access to
is **not shown in its menus** and is **blocked server-side (403)** if the URL
is guessed.

| Area | Admin Module | Doctor Module | Patient Module |
|---|---|---|---|
| Own dashboard | ✅ Admin Dashboard | ✅ Doctor Dashboard | ✅ Patient Dashboard |
| Patients registry | ✅ Register + view | 👁 View only | ❌ Hidden |
| Book appointment | ✅ For any patient | ❌ Hidden | ✅ For self (prefilled) |
| Appointment requests inbox | 👁 All + status | ✅ Accept / Reject | ❌ Hidden |
| Total appointments list | ✅ All appointments | ✅ Total appointments | 👁 My appointments only |
| Upload medical record | ✅ | ✅ | ❌ Hidden |
| Clinical search | ✅ | ✅ | ❌ Hidden |
| Medical records | ✅ All + verify | ✅ All + verify | 👁 My records only |
| Reports & analytics | ✅ | ❌ Hidden | ❌ Hidden |
| Audit trail | ✅ | ❌ Hidden | ❌ Hidden |

Supporting staff keep scoped access: Nurse (patients/records/appointments
view), Receptionist (patient registration, booking, appointments view),
Lab Technician / Radiologist (category-scoped uploads and search),
Medical Records (records, verify/delete, analytics, audit).

## Appointment workflow

1. **Book** — from the Patient Module, Admin Module (for a registered or
   walk-in patient), reception, or the public Book Appointment page. The
   request is saved as **Pending Doctor Review** with a reference code
   (e.g. `APT-1A2B3C4D`) and who booked it.
2. **Doctor decides** — the request appears first in the Doctor Module
   inbox. The doctor clicks **Accept** or **Reject** (optional note/reason).
3. **Everyone sees the result** — the patient sees Accepted/Rejected with
   the doctor's note under *My Appointments*; admin sees it under
   *All Appointments*; the doctor sees it in *Total Appointments*.
   Booking, acceptance and rejection are audit-logged.

Demo rule: this build has one demo doctor account, so the Doctor Module
shows **all** pending/total appointment requests (preferred doctor and
department are shown on each request). Multi-doctor routing by doctor or
department can be added when real doctor accounts are created.

### Try the demo flow (synthetic data only)
1. Sign in as `patient` → **My Appointments → Book Appointment** → send request.
2. Sign out, sign in as `doctor` → **Appointment Requests** → **Accept** (or Reject with a reason).
3. Sign in as `patient` again → status now shows the doctor's decision.
4. Or sign in as `admin` → **All Appointments → Book Appointment for a Patient**,
   then repeat step 2 as the doctor.

## Quick start on Windows
Double-click `START-MEDVAULT.bat` in the project folder
(`C:\AWS Project\medvault-hospital-records`). It finds the nested project
folder, creates the virtual environment, installs packages, starts MedVault
on port **5001** and opens http://127.0.0.1:5001/login — keep its window open
while using the app, and press **Ctrl+F5** in the browser after an update.

Updating replaces code and templates only: your existing database, uploads
and `.env` stay untouched, and old appointment requests are migrated
in-place to the new pending/accepted/rejected workflow.

### Demo accounts (synthetic data only)
| Role | Username | Password |
|---|---|---|
| Admin | admin | Admin@12345 |
| Doctor | doctor | Doctor@12345 |
| Nurse | nurse | Nurse@12345 |
| Receptionist | reception | Reception@12345 |
| Medical Records | records | Records@12345 |
| Patient | patient | Patient@12345 |

Never enable demo seeding or use demo passwords with real patient data.

## Tests
```powershell
pytest -q
```

## Production deployment path
1. Put the app behind HTTPS (ALB/Nginx) and set `FLASK_ENV=production`, strong `SECRET_KEY`, `SESSION_COOKIE_SECURE=true`, `SEED_DEMO_DATA=false`.
2. Run with Gunicorn on Linux/EC2/ECS or Waitress on Windows; never expose the Flask development server.
3. Store files in private S3 (`STORAGE_BACKEND=s3`) with an IAM role, encryption, versioning and lifecycle rules.
4. For multiple app instances, migrate relational tables to PostgreSQL/RDS; SQLite/WAL is for single-instance deployment.
5. Add managed backups, monitoring/alerts, WAF/rate limiting, antivirus scanning, OCR queue and formal privacy/compliance review.

## Compliance note
MedVault includes technical safeguards, but software alone does not guarantee HIPAA, DPDP, NABH or other compliance. Hospital policies, consent, training, retention, encryption, backups and security assessment are also required.
