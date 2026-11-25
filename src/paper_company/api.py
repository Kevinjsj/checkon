from fastapi import APIRouter

router = APIRouter(prefix="/api/v1")


@router.get("/overview")
def overview() -> dict:
    return {
        "company_status": "initialized",
        "active_tasks": 0,
        "waiting_tasks": 0,
        "review_tasks": 0,
        "approval_pending": 0,
        "failed_tasks": 0,
    }
