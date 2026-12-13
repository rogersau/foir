"""Background job manager for progressive book recommendations."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from app.db import Database
from app.models import BookRecommendation, RecommendationRequest
from app.services.recommender import run_recommendations_pipeline

ACTIVE_JOB_STATUSES = frozenset({"queued", "running", "enriching"})

_active_tasks: dict[str, asyncio.Task[Any]] = {}
_cancelled_ids: set[str] = set()


def start_recommendation_job(db: Database, req: RecommendationRequest) -> dict[str, Any]:
    """Create a persistent recommendation job and launch it in the background."""
    job_id = uuid.uuid4().hex[:16]
    job = db.create_recommendation_job(
        job_id,
        req.model_dump(),
        stage_message="Starting search…",
    )
    task = asyncio.create_task(_execute_job(db, job_id, req))
    _active_tasks[job_id] = task

    def _cleanup(_t: asyncio.Task[Any], jid: str = job_id) -> None:
        _active_tasks.pop(jid, None)
        _cancelled_ids.discard(jid)

    task.add_done_callback(_cleanup)
    return job


async def _execute_job(db: Database, job_id: str, req: RecommendationRequest) -> None:
    current_recs: list[dict[str, Any]] = []

    def on_stage(stage: str, message: str) -> None:
        if job_id in _cancelled_ids:
            return
        db.update_recommendation_job(
            job_id,
            status="running",
            stage=stage,
            stage_message=message,
        )

    def on_picks(
        recs: list[BookRecommendation], provider: str, warning: str
    ) -> None:
        if job_id in _cancelled_ids:
            return
        current_recs[:] = [r.model_dump() for r in recs]
        total = len(current_recs)
        msg = (
            f"Checking covers & download sources (0 of {total})…"
            if total
            else "Finishing up…"
        )
        db.update_recommendation_job(
            job_id,
            status="enriching",
            stage="enriching",
            stage_message=msg,
            provider_used=provider,
            warning=warning,
            recommendations=current_recs,
            enriched_count=0,
            total_count=total,
        )

    def on_book_enriched(
        idx: int, book: BookRecommendation, done: int, total: int
    ) -> None:
        if job_id in _cancelled_ids:
            return
        if 0 <= idx < len(current_recs):
            current_recs[idx] = book.model_dump()
        db.update_recommendation_job(
            job_id,
            status="enriching",
            stage="enriching",
            stage_message=f"Checking covers & download sources ({done} of {total})…",
            recommendations=current_recs,
            enriched_count=done,
            total_count=total,
        )

    try:
        response = await run_recommendations_pipeline(
            db,
            req,
            on_stage=on_stage,
            on_picks=on_picks,
            on_book_enriched=on_book_enriched,
        )
        if job_id in _cancelled_ids:
            return
        final_recs = [r.model_dump() for r in response.recommendations]
        db.update_recommendation_job(
            job_id,
            status="completed",
            stage="done",
            stage_message="Done",
            provider_used=response.provider_used,
            warning=response.warning,
            recommendations=final_recs,
            enriched_count=len(final_recs),
            total_count=len(final_recs),
            recommendation_id=response.recommendation_id,
            error="",
        )
    except asyncio.CancelledError:
        existing = db.get_recommendation_job(job_id)
        if existing and existing["status"] in ACTIVE_JOB_STATUSES:
            db.update_recommendation_job(
                job_id,
                status="cancelled",
                stage="cancelled",
                stage_message="Search cancelled.",
            )
        raise
    except Exception as exc:
        db.update_recommendation_job(
            job_id,
            status="failed",
            stage="failed",
            stage_message="Search failed.",
            error=str(exc),
        )


def cancel_recommendation_job(db: Database, job_id: str) -> dict[str, Any] | None:
    """Cancel an in-flight recommendation job if still active."""
    existing = db.get_recommendation_job(job_id)
    if not existing:
        return None
    if existing["status"] not in ACTIVE_JOB_STATUSES:
        return existing

    _cancelled_ids.add(job_id)
    updated = db.update_recommendation_job(
        job_id,
        status="cancelled",
        stage="cancelled",
        stage_message="Search cancelled.",
    )
    task = _active_tasks.get(job_id)
    if task and not task.done():
        task.cancel()
    else:
        _cancelled_ids.discard(job_id)
    return updated


def mark_interrupted_recommendation_jobs(db: Database) -> int:
    """Reconcile any jobs left active from a prior process crash/restart."""
    active = db.list_active_recommendation_jobs()
    reconciled = 0
    for job in active:
        job_id = job["id"]
        if job_id in _active_tasks:
            continue
        recs = list(job.get("recommendations") or [])
        if recs:
            for item in recs:
                if isinstance(item, dict):
                    item["enriching"] = False
            warn_bits = [job.get("warning") or ""]
            warn_bits.append(
                "Server restarted before all covers and sources finished loading."
            )
            warning = " ".join(b.strip() for b in warn_bits if b.strip())
            rec_id = job.get("recommendation_id")
            if rec_id is None:
                rec_id = db.log_recommendation(
                    job.get("request") or {},
                    {
                        "provider_used": job.get("provider_used") or "",
                        "recommendations": recs,
                        "warning": warning,
                    },
                )
            db.update_recommendation_job(
                job_id,
                status="completed",
                stage="done",
                stage_message="Done",
                warning=warning,
                recommendations=recs,
                enriched_count=len(recs),
                total_count=len(recs),
                recommendation_id=rec_id,
            )
        else:
            db.update_recommendation_job(
                job_id,
                status="failed",
                stage="failed",
                stage_message="Search interrupted.",
                error="Server restarted while searching. Please try again.",
            )
        reconciled += 1
    return reconciled


async def wait_for_recommendation_jobs(timeout: float = 50.0) -> None:
    """Wait briefly during graceful shutdown so in-flight jobs can finish."""
    tasks = [t for t in _active_tasks.values() if not t.done()]
    if not tasks:
        return
    _, pending = await asyncio.wait(tasks, timeout=timeout)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
