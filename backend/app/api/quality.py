from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.media.quality import quality_service
from app.media.service import database

router = APIRouter(prefix="/quality", tags=["quality and delivery"])


class RejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)


@router.get("/projects/{project_id}/reports")
def project_reports(project_id: str) -> list[dict[str, object]]:
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    reports = []
    for job in database.list_execution_jobs(project_id):
        if job["status"] == "completed" and any(op["kind"] == "export" and op["status"] == "succeeded" for op in job["operations"]):
            try:
                item = quality_service.start_for_job(job["id"])
                item["reviews"] = quality_service.list_reviews(item["id"])
                reports.append(item)
            except ValueError: pass
    with database.connect() as db:
        rows = db.execute("SELECT q.id FROM quality_reports q JOIN execution_jobs j ON j.id=q.execution_job_id JOIN editing_plan_revisions r ON r.id=j.revision_id JOIN editing_requests e ON e.id=r.request_id WHERE e.project_id=? ORDER BY q.created_at DESC", (project_id,)).fetchall()
    known = {item["id"] for item in reports}
    for row in rows:
        item = quality_service.get(row["id"])
        if item and item["id"] not in known:
            item["reviews"] = quality_service.list_reviews(item["id"])
            reports.append(item)
    return reports


@router.post("/jobs/{job_id}/verify")
def verify_job(job_id: str) -> dict[str, object]:
    try: return quality_service.start_for_job(job_id)
    except ValueError as error: raise HTTPException(409, str(error)) from error


@router.get("/reports/{report_id}")
def report(report_id: str) -> dict[str, object]:
    result = quality_service.get(report_id)
    if not result: raise HTTPException(404, "Quality report not found.")
    return result


@router.get("/reports/{report_id}/reviews")
def reviews(report_id: str) -> list[dict[str, object]]:
    if not quality_service.get(report_id): raise HTTPException(404, "Quality report not found.")
    return quality_service.list_reviews(report_id)


@router.post("/reports/{report_id}/reviews")
def review(report_id: str) -> dict[str, object]:
    try: return quality_service.review_with_ai(report_id)
    except ValueError as error: raise HTTPException(409, str(error)) from error
    except RuntimeError as error: raise HTTPException(502, str(error)) from error


@router.post("/reports/{report_id}/approve")
def approve(report_id: str) -> dict[str, object]:
    try: return quality_service.approve(report_id)
    except ValueError as error: raise HTTPException(409, str(error)) from error


@router.post("/reports/{report_id}/reject")
def reject(report_id: str, body: RejectRequest) -> dict[str, object]:
    try: return quality_service.reject(report_id, body.reason)
    except ValueError as error: raise HTTPException(404, str(error)) from error


@router.post("/reports/{report_id}/request-revision")
def request_revision(report_id: str, body: RejectRequest) -> dict[str, object]:
    try: return quality_service.request_revision(report_id, body.reason)
    except ValueError as error: raise HTTPException(409, str(error)) from error


@router.post("/reports/{report_id}/deliver")
def deliver(report_id: str) -> dict[str, object]:
    try: return quality_service.deliver(report_id)
    except ValueError as error: raise HTTPException(409, str(error)) from error


@router.get("/projects/{project_id}/delivery-history")
def delivery_history(project_id: str) -> list[dict[str, object]]:
    if not database.get_project(project_id): raise HTTPException(404, "Project not found.")
    return quality_service.delivery_history(project_id)
