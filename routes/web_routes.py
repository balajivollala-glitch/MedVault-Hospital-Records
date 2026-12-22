"""Web routes serving dedicated module pages, health endpoint, and file downloads."""

from __future__ import annotations

import io
from typing import Any

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, send_file, url_for

from routes.auth import audit, can_access_patient, current_user, dashboard_url_for, login_required, permission_required, role_required, validate_csrf
from services.document_service import DocumentNotFoundError, DocumentService

web_bp = Blueprint("web", __name__)


def _get_document_service() -> DocumentService:
    return current_app.extensions["document_service"]


def _common_template_context() -> dict[str, Any]:
    """Shared layout context for sidebar badges and environment metadata."""
    service = _get_document_service()
    max_bytes = int(current_app.config.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024))
    allowed = sorted(current_app.config.get("ALLOWED_EXTENSIONS", {"pdf", "txt"}))
    stats = service.get_statistics()
    healthcare_stats = current_app.extensions["healthcare_repository"].dashboard_stats()
    return {
        **healthcare_stats,
        "app_name": current_app.config.get("APP_NAME", "DocuSearch Platform"),
        "storage_backend": current_app.config.get("STORAGE_BACKEND", "local"),
        "database_backend": current_app.config.get("DATABASE_BACKEND", "sqlite"),
        "max_upload_mb": round(max_bytes / (1024 * 1024)),
        "allowed_extensions": allowed,
        "total_documents_count": stats.get("total_documents", 0),
    }


@web_bp.get("/dashboard")
@login_required
def overview():
    """Send each role to its own module panel. Admin and supporting staff
    share the operations overview; Doctor and Patient have separate panels."""
    role = (current_user() or {}).get("role")
    if role in {"doctor", "patient"}:
        return redirect(dashboard_url_for(current_user()))
    return render_template("overview.html", appointment_stats=_repo().appointment_stats(), **_common_template_context())


@web_bp.get("/admin")
@role_required("admin")
def admin_dashboard():
    """Admin module panel."""
    return render_template("overview.html", appointment_stats=_repo().appointment_stats(), **_common_template_context())


def _repo():
    return current_app.extensions["healthcare_repository"]


@web_bp.get("/doctor")
@role_required("doctor")
def doctor_dashboard():
    """Doctor module panel: pending requests first, today's accepted visits."""
    repo = _repo()
    return render_template(
        "doctor_dashboard.html",
        appointment_stats=repo.appointment_stats(),
        pending_appointments=repo.list_appointments(status="pending", limit=10),
        recent_appointments=repo.list_appointments(limit=10),
        **_common_template_context(),
    )


@web_bp.get("/patient")
@role_required("patient")
def patient_dashboard():
    """Patient module panel: my appointments and my records only."""
    user = current_user() or {}
    repo = _repo()
    patient_id = str(user.get("patient_id") or "")
    my_appointments = repo.list_appointments(patient_id=patient_id) if patient_id else []
    documents = repo.enrich_documents(_get_document_service().list_documents(limit=500, offset=0))
    my_records = [d for d in documents if d.get("patient_id") == patient_id]
    return render_template(
        "patient_dashboard.html",
        appointment_stats=repo.appointment_stats(patient_id=patient_id),
        my_appointments=my_appointments[:5],
        my_records_count=len(my_records),
        patient_record=repo.get_patient(patient_id) if patient_id else None,
        **_common_template_context(),
    )


@web_bp.get("/upload")
@permission_required("documents:upload")
def upload_page():
    """Render the dedicated Document Upload & Extraction page."""
    return render_template("upload.html", **_common_template_context())


@web_bp.get("/search")
@permission_required("search")
def search_page():
    """Render the dedicated Keyword Search page."""
    initial_query = request.args.get("q", default="", type=str).strip()
    initial_mode = request.args.get("mode", default="all", type=str).strip().lower()
    if initial_mode not in {"all", "any"}:
        initial_mode = "all"
    return render_template(
        "search.html",
        initial_query=initial_query,
        initial_mode=initial_mode,
        **_common_template_context(),
    )


@web_bp.get("/documents")
@permission_required("documents:view")
def documents_page():
    """Render the dedicated Document Library page."""
    return render_template("documents.html", **_common_template_context())


@web_bp.get("/statistics")
@permission_required("analytics:view")
def statistics_page():
    """Render the dedicated Statistics & Cloud Readiness page."""
    return render_template("statistics.html", **_common_template_context())


@web_bp.get("/health")
def health_check():
    """Health check endpoint for local monitoring and AWS EC2 load balancers."""
    return (
        jsonify(
{"status": "healthy"}
        ),
        200,
    )


@web_bp.get("/documents/<doc_id>/download")
@permission_required("documents:download")
def download_document(doc_id: str):
    """Download the original uploaded file for a document."""
    service = _get_document_service()
    metadata = current_app.extensions["healthcare_repository"].document_metadata(doc_id)
    if current_user().get("role") == "patient" and not can_access_patient(metadata.get("patient_id", "")):
        return jsonify({"error": "Document not found."}), 404
    try:
        doc, file_bytes = service.get_document_file(doc_id)
    except DocumentNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    audit("document.download", entity_type="document", entity_id=doc_id, patient_id=metadata.get("patient_id", ""), details=doc.get("filename", ""))
    return send_file(
        io.BytesIO(file_bytes),
        mimetype=doc.get("mime_type") or "application/octet-stream",
        as_attachment=True,
        download_name=doc["filename"],
    )


@web_bp.get("/documents/<doc_id>/assets/<asset_id>")
@permission_required("documents:view")
def serve_document_asset(doc_id: str, asset_id: str):
    """Serve an extracted PDF page snapshot, embedded figure, or reference image."""
    metadata = current_app.extensions["healthcare_repository"].document_metadata(doc_id)
    if current_user().get("role") == "patient" and not can_access_patient(metadata.get("patient_id", "")):
        return jsonify({"error": "Visual asset not found."}), 404
    service = _get_document_service()
    try:
        asset, img_bytes = service.get_asset_file(doc_id, asset_id)
    except DocumentNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404

    return send_file(
        io.BytesIO(img_bytes),
        mimetype=asset.get("mime_type") or "image/png",
        as_attachment=False,
    )


@web_bp.get("/patients")
@permission_required("patients:view")
def patients_page():
    """Patient registry and registration page."""
    return render_template("patients.html", **_common_template_context())


@web_bp.get("/audit")
@permission_required("audit:view")
def audit_page():
    """Medical-records audit trail page."""
    return render_template("audit.html", **_common_template_context())


@web_bp.get("/about")
def about_page():
    return render_template("about.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/features")
def features_page():
    return render_template("features.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/faq")
def faq_page():
    return render_template("faq.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/contact")
def contact_page():
    return render_template("contact.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/privacy-security")
def privacy_security_page():
    return render_template("privacy_security.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/")
def home_page():
    return render_template("home.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/departments")
def departments_page():
    return render_template("departments.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/doctors")
def doctors_page():
    return render_template("doctors.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/health-packages")
def health_packages_page():
    return render_template("health_packages.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.get("/patient-stories")
def patient_stories_page():
    return render_template("patient_stories.html", app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


def _book_appointment(form: dict[str, Any], patient_id: str = "") -> dict[str, Any]:
    """Create a pending request that goes to the Doctor module first.
    Used by the public page, Patient module, Admin module and reception."""
    user = current_user()
    data = dict(form)
    if patient_id:
        patient = _repo().get_patient(patient_id)
        if patient:
            data.setdefault("patient_name", patient["full_name"])
            if not str(data.get("patient_name", "")).strip():
                data["patient_name"] = patient["full_name"]
            if not str(data.get("phone", "")).strip():
                data["phone"] = patient.get("phone", "")
            if not str(data.get("email", "")).strip():
                data["email"] = patient.get("email", "")
            if not str(data.get("department", "")).strip():
                data["department"] = patient.get("primary_department", "General Medicine")
    appointment = _repo().create_appointment(data, booked_by=user, patient_id=patient_id)
    audit(
        "appointment.book",
        entity_type="appointment",
        entity_id=appointment["appointment_id"],
        patient_id=patient_id,
        details=f"{appointment['reference_code']} · {appointment['department']} · booked by {(user or {}).get('role', 'public')} · pending doctor review",
    )
    return appointment



def _selected_booking_fields() -> dict[str, str]:
    """Department/doctor clicked on Departments, Home or Doctors pages,
    validated so the booking form auto-populates only real values."""
    from database.healthcare_db import DEPARTMENTS, DOCTORS_BY_DEPARTMENT

    department = request.args.get("department", "", type=str).strip()
    department = department if department in DEPARTMENTS else ""
    doctor = request.args.get("doctor_name", "", type=str).strip()[:120]
    # Only keep a preferred doctor who belongs to the selected department.
    if doctor not in DOCTORS_BY_DEPARTMENT.get(department, []):
        doctor = ""
    return {"selected_department": department, "selected_doctor": doctor}

@web_bp.route("/book-appointment", methods=["GET", "POST"])
def book_appointment_page():
    """Public booking. Signed-in patients/admins are sent to their own
    module booking; roles that cannot book (doctor, clinical staff) are
    blocked here too, not just hidden in the menu."""
    user = current_user()
    role = (user or {}).get("role", "")
    if role == "patient":
        return redirect(url_for("web.patient_appointments", **{k: v for k, v in request.args.items() if k in {"department", "doctor_name"}}) + "#book")
    if role == "admin":
        return redirect(url_for("web.admin_appointments", **{k: v for k, v in request.args.items() if k in {"department", "doctor_name"}}) + "#book")
    if role and role != "receptionist":
        return render_template("forbidden.html"), 403
    confirmation = None
    error = ""
    if request.method == "POST":
        if not validate_csrf():
            error = "Your session expired. Please submit again."
        else:
            try:
                confirmation = _book_appointment(request.form.to_dict())
            except ValueError as exc:
                error = str(exc)
    return render_template("book_appointment.html", confirmation=confirmation, error=error, **_selected_booking_fields(), app_name=current_app.config.get("APP_NAME"), hospital_name=current_app.config.get("HOSPITAL_NAME"), total_documents_count=0, storage_backend="local", database_backend="sqlite", max_upload_mb=10, allowed_extensions=[])


@web_bp.route("/patient/appointments", methods=["GET", "POST"])
@role_required("patient")
def patient_appointments():
    """Patient module: book a new appointment and track its status.
    Only the signed-in patient's own appointments are ever listed."""
    user = current_user() or {}
    patient_id = str(user.get("patient_id") or "")
    confirmation = None
    error = ""
    if request.method == "POST":
        if not validate_csrf():
            error = "Your session expired. Please submit again."
        else:
            try:
                confirmation = _book_appointment(request.form.to_dict(), patient_id=patient_id)
            except ValueError as exc:
                error = str(exc)
    return render_template(
        "patient_appointments.html",
        confirmation=confirmation,
        error=error,
        appointments=_repo().list_appointments(patient_id=patient_id) if patient_id else [],
        appointment_stats=_repo().appointment_stats(patient_id=patient_id),
        patient_record=_repo().get_patient(patient_id) if patient_id else None,
        **_selected_booking_fields(),
        **_common_template_context(),
    )


@web_bp.route("/admin/appointments", methods=["GET", "POST"])
@role_required("admin")
def admin_appointments():
    """Admin module: every appointment plus booking on behalf of a patient.
    Admin bookings also go to the doctor as pending requests; only the
    doctor accepts or rejects."""
    confirmation = None
    error = ""
    if request.method == "POST":
        if not validate_csrf():
            error = "Your session expired. Please submit again."
        else:
            try:
                confirmation = _book_appointment(
                    request.form.to_dict(),
                    patient_id=request.form.get("patient_id", "", type=str).strip(),
                )
            except ValueError as exc:
                error = str(exc)
    status = request.args.get("status", "", type=str).strip().lower()
    return render_template(
        "admin_appointments.html",
        confirmation=confirmation,
        error=error,
        appointments=_repo().list_appointments(status=status),
        appointment_stats=_repo().appointment_stats(),
        patients=_repo().list_patients(limit=500),
        active_status=status,
        **_selected_booking_fields(),
        **_common_template_context(),
    )


@web_bp.get("/doctor/appointments")
@role_required("doctor")
def doctor_appointments():
    """Doctor module: appointment requests inbox (pending first) and the
    total appointments list, filterable by status."""
    status = request.args.get("status", "", type=str).strip().lower()
    return render_template(
        "doctor_appointments.html",
        appointments=_repo().list_appointments(status=status),
        appointment_stats=_repo().appointment_stats(),
        active_status=status,
        decision_error=request.args.get("error", "", type=str)[:200],
        **_common_template_context(),
    )


@web_bp.post("/doctor/appointments/<appointment_id>/accept")
@role_required("doctor")
def doctor_accept_appointment(appointment_id: str):
    return _doctor_decide(appointment_id, "accepted")


@web_bp.post("/doctor/appointments/<appointment_id>/reject")
@role_required("doctor")
def doctor_reject_appointment(appointment_id: str):
    return _doctor_decide(appointment_id, "rejected")


def _doctor_decide(appointment_id: str, decision: str):
    if not validate_csrf():
        return jsonify({"error": "Invalid CSRF token."}), 400
    user = current_user() or {}
    try:
        appointment = _repo().decide_appointment(
            appointment_id, decision, user, note=request.form.get("decision_note", "", type=str)
        )
    except ValueError as exc:
        return redirect(url_for("web.doctor_appointments", error=str(exc)))
    audit(
        f"appointment.{decision}",
        entity_type="appointment",
        entity_id=appointment_id,
        patient_id=appointment.get("patient_id", ""),
        details=f"{appointment.get('reference_code', '')} · {decision} by {user.get('full_name', '')}",
    )
    return redirect(url_for("web.doctor_appointments"))


@web_bp.get("/appointments")
@login_required
def appointments_page():
    """Legacy/shared list: each module is sent to its own appointments page;
    supporting staff (reception, nurse, medical records) get a read-only list."""
    role = (current_user() or {}).get("role")
    if role == "admin":
        return redirect(url_for("web.admin_appointments"))
    if role == "doctor":
        return redirect(url_for("web.doctor_appointments"))
    if role == "patient":
        return redirect(url_for("web.patient_appointments"))
    from database.healthcare_db import has_permission

    if not has_permission(current_user(), "appointments:view"):
        return render_template("forbidden.html"), 403
    appointments = _repo().list_appointments()
    return render_template("appointments.html", appointments=appointments, **_common_template_context())
