"""REST API for hospital patients, medical documents, search and audit."""
from __future__ import annotations
import logging, sqlite3
from flask import Blueprint, current_app, jsonify, request
from database.healthcare_db import DEPARTMENTS, DOCUMENT_CATEGORIES
from routes.auth import audit, can_access_patient, current_user, login_required, permission_required
from services.document_service import DocumentNotFoundError, DocumentProcessingError, DocumentService, DocumentValidationError
logger = logging.getLogger(__name__)
api_bp = Blueprint("api", __name__, url_prefix="/api")
def _service() -> DocumentService: return current_app.extensions["document_service"]
def _healthcare(): return current_app.extensions["healthcare_repository"]
def _patient_scope(documents):
    enriched = _healthcare().enrich_documents(documents)
    user = current_user() or {}
    return [d for d in enriched if d.get("patient_id") == user.get("patient_id")] if user.get("role") == "patient" else enriched
def _filter_documents(documents):
    result = documents
    for key in ("patient_id", "category", "department", "workflow_status"):
        value = request.args.get(key, "").strip()
        if value: result = [d for d in result if str(d.get(key, "")) == value]
    return result

@api_bp.get("/me")
@login_required
def me(): return jsonify({"user": current_user()}), 200

@api_bp.get("/patients")
@permission_required("patients:view")
def list_patients():
    patients = _healthcare().list_patients(query=request.args.get("q", "", type=str), limit=min(request.args.get("limit", 100, type=int), 500))
    user = current_user() or {}
    if user.get("role") == "patient": patients = [p for p in patients if p["patient_id"] == user.get("patient_id")]
    return jsonify({"patients": patients, "count": len(patients)}), 200

@api_bp.post("/patients")
@permission_required("patients:create")
def create_patient():
    payload = request.get_json(silent=True) or request.form.to_dict()
    try: patient = _healthcare().create_patient(payload, created_by=(current_user() or {}).get("username", ""))
    except (ValueError, sqlite3.IntegrityError) as exc: return jsonify({"error": str(exc)}), 400
    audit("patient.create", entity_type="patient", entity_id=patient["patient_id"], patient_id=patient["patient_id"], details=patient.get("mrn", ""))
    return jsonify({"patient": patient, "message": "Patient registered successfully."}), 201

@api_bp.get("/patients/<patient_id>")
@permission_required("patients:view")
def get_patient(patient_id):
    if not can_access_patient(patient_id): return jsonify({"error": "Patient not found."}), 404
    patient = _healthcare().get_patient(patient_id)
    if not patient: return jsonify({"error": "Patient not found."}), 404
    documents = _filter_documents(_patient_scope(_service().list_documents(limit=500, offset=0)))
    patient["documents"] = [d for d in documents if d.get("patient_id") == patient_id]
    audit("patient.view", entity_type="patient", entity_id=patient_id, patient_id=patient_id)
    return jsonify({"patient": patient}), 200

@api_bp.patch("/patients/<patient_id>")
@permission_required("patients:update")
def update_patient(patient_id):
    patient = _healthcare().update_patient(patient_id, request.get_json(silent=True) or {})
    if not patient: return jsonify({"error": "Patient not found."}), 404
    audit("patient.update", entity_type="patient", entity_id=patient_id, patient_id=patient_id)
    return jsonify({"patient": patient}), 200

@api_bp.get("/documents")
@permission_required("documents:view")
def list_documents():
    limit = max(1, min(request.args.get("limit", 100, type=int), 500)); offset = max(0, request.args.get("offset", 0, type=int))
    documents = _filter_documents(_patient_scope(_service().list_documents(limit=500, offset=0)))
    page = documents[offset:offset + limit]
    return jsonify({"documents": page, "count": len(page), "total": len(documents)}), 200

@api_bp.post("/documents/upload")
@permission_required("documents:upload")
def upload_document():
    patient_id = request.form.get("patient_id", "", type=str).strip()
    category = request.form.get("category", "Other", type=str).strip()
    department = request.form.get("department", "General Medicine", type=str).strip()
    if category not in DOCUMENT_CATEGORIES: category = "Other"
    if department not in DEPARTMENTS: department = "General Medicine"
    if patient_id and not _healthcare().get_patient(patient_id): return jsonify({"error": "Selected patient does not exist."}), 400
    role = (current_user() or {}).get("role")
    if role == "lab_technician" and category not in {"Lab Report", "Other"}: return jsonify({"error": "Lab technicians can upload lab reports only."}), 403
    if role == "radiologist" and category not in {"Radiology Report", "Medical Image", "Other"}: return jsonify({"error": "Radiologists can upload radiology reports and medical images only."}), 403
    try: document = _service().upload_document(request.files.get("file"), reference_text=request.form.get("reference_text", "", type=str)[:2000])
    except DocumentValidationError as exc: return jsonify({"error": str(exc)}), 400
    except DocumentProcessingError as exc: return jsonify({"error": str(exc)}), 422
    _healthcare().set_document_metadata(document["document_id"], {
        "patient_id": patient_id, "category": category, "department": department,
        "encounter_type": request.form.get("encounter_type", "Outpatient", type=str).strip()[:80],
        "document_date": request.form.get("document_date", "", type=str).strip()[:20],
        "sensitivity": request.form.get("sensitivity", "confidential", type=str).strip()[:40],
        "workflow_status": "pending_review", "uploaded_by": (current_user() or {}).get("username", "")})
    document = {**document, **_healthcare().document_metadata(document["document_id"])}
    audit("document.upload", entity_type="document", entity_id=document["document_id"], patient_id=patient_id, details=f"{category} · {document.get('filename','')}")
    return jsonify({"message": f"'{document['filename']}' uploaded for medical-record review.", "document": document}), 201

@api_bp.get("/documents/<doc_id>")
@permission_required("documents:view")
def get_document(doc_id):
    metadata = _healthcare().document_metadata(doc_id)
    if (current_user() or {}).get("role") == "patient" and not can_access_patient(metadata.get("patient_id", "")): return jsonify({"error": "Document not found."}), 404
    try: document = _service().get_document(doc_id)
    except DocumentNotFoundError as exc: return jsonify({"error": str(exc)}), 404
    audit("document.view", entity_type="document", entity_id=doc_id, patient_id=metadata.get("patient_id", ""))
    return jsonify({"document": {**document, **metadata}}), 200

@api_bp.post("/documents/<doc_id>/verify")
@permission_required("documents:verify")
def verify_document(doc_id):
    if not _healthcare().verify_document(doc_id, (current_user() or {}).get("username", "")): return jsonify({"error": "Document not found."}), 404
    metadata = _healthcare().document_metadata(doc_id)
    audit("document.verify", entity_type="document", entity_id=doc_id, patient_id=metadata.get("patient_id", ""))
    return jsonify({"message": "Medical document verified.", "document_id": doc_id, "workflow_status": "verified"}), 200

@api_bp.delete("/documents/<doc_id>")
@permission_required("documents:delete")
def delete_document(doc_id):
    metadata = _healthcare().document_metadata(doc_id)
    try: result = _service().delete_document(doc_id)
    except DocumentNotFoundError as exc: return jsonify({"error": str(exc)}), 404
    audit("document.delete", entity_type="document", entity_id=doc_id, patient_id=metadata.get("patient_id", ""), details=result.get("filename", ""))
    return jsonify({"message": f"'{result['filename']}' was deleted.", "deleted": True, "document_id": doc_id}), 200

@api_bp.get("/search")
@permission_required("search")
def search_documents():
    query = request.args.get("q", "", type=str)[:300]
    payload = _service().search_documents(query=query, mode=request.args.get("mode", "all", type=str), visual_only=request.args.get("visual_only", "false", type=str).lower() == "true")
    results = _filter_documents(_patient_scope(payload.get("results", [])))
    payload["results"] = results; payload["total_matches"] = len(results)
    audit("document.search", details=f"query={query[:120]} results={len(results)}")
    return jsonify(payload), 200

@api_bp.get("/stats")
@permission_required("patients:view")
def get_stats():
    stats = _service().get_statistics(); stats.update(_healthcare().dashboard_stats())
    stats["database_backend"] = current_app.config.get("DATABASE_BACKEND", "sqlite")
    return jsonify(stats), 200

@api_bp.get("/audit")
@permission_required("audit:view")
def list_audit():
    entries = _healthcare().list_audit(limit=max(1, min(request.args.get("limit", 100, type=int), 500)))
    return jsonify({"audit_log": entries, "count": len(entries)}), 200
