import os
import sys
import subprocess
import threading
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import text, func
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import SessionLocal, get_db

router = APIRouter(
    prefix="/api/v1/system",
    tags=["system"],
)

STAGES = [
    {"key": "scraper", "label": "Scraping articles"},
]
SCRAPE_METHODS = {"auto", "playwright", "http"}

_state_lock = threading.Lock()
_scrape_log_table_ready = False
_scrape_log_table_lock = threading.Lock()
_pipeline_state: dict = {
    "running": False,
    "status": "idle",  # "idle" | "running" | "done" | "error"
    "current_stage_index": -1,
    "stages": STAGES,
    "logs": [],
    "started_at": None,
    "finished_at": None,
    "error": None,
}


def _update_state(**kwargs):
    with _state_lock:
        _pipeline_state.update(kwargs)


def _append_log(line: str):
    with _state_lock:
        _pipeline_state["logs"].append(line)


def _resolve_scraper_python_executable() -> str:
    configured = (os.getenv("SCRAPER_PYTHON_EXECUTABLE") or "").strip()
    if configured:
        return configured
    return sys.executable


def _resolve_method(method: str | None) -> str:
    normalized = (method or "auto").strip().lower()
    if normalized not in SCRAPE_METHODS:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid scrape method '{normalized}'. Use one of: auto, playwright, http.",
        )
    return normalized


def _ensure_scrape_log_table() -> None:
    global _scrape_log_table_ready
    if _scrape_log_table_ready:
        return

    with _scrape_log_table_lock:
        if _scrape_log_table_ready:
            return

        session = SessionLocal()
        try:
            session.execute(
                text(
                    '''
                    CREATE TABLE IF NOT EXISTS "ScrapeRunLog" (
                        id SERIAL PRIMARY KEY,
                        started_at TIMESTAMP NOT NULL,
                        finished_at TIMESTAMP NOT NULL,
                        status VARCHAR(32) NOT NULL,
                        error TEXT NULL,
                        log_lines JSON NOT NULL,
                        created_at TIMESTAMP DEFAULT NOW()
                    )
                    '''
                )
            )
            session.commit()
            _scrape_log_table_ready = True
        finally:
            session.close()


def _persist_scrape_run_log(
    started_at: datetime,
    finished_at: datetime,
    status: str,
    error: Optional[str],
    log_lines: List[str],
) -> None:
    _ensure_scrape_log_table()

    session = SessionLocal()
    try:
        log_row = models.ScrapeRunLog(
            started_at=started_at,
            finished_at=finished_at,
            status=status,
            error=error,
            log_lines=log_lines,
            created_at=datetime.utcnow(),
        )
        session.add(log_row)
        session.commit()
    finally:
        session.close()


def run_scraper_task(
    target_outlet: str | None = None,
    scrape_method: str = "auto",
    days_back: int | None = None,
):
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    python_exec = _resolve_scraper_python_executable()
    normalized_method = _resolve_method(scrape_method)
    started_at = datetime.utcnow()
    run_logs: List[str] = ["Scraper started..."]
    run_status = "done"
    run_error: Optional[str] = None

    _update_state(
        running=True,
        status="running",
        current_stage_index=0,
        logs=list(run_logs),
        started_at=started_at.isoformat(),
        finished_at=None,
        error=None,
    )

    run_logs.append(f"Python executable: {python_exec}")
    _append_log(f"Python executable: {python_exec}")
    run_logs.append(f"Scrape method: {normalized_method}")
    _append_log(f"Scrape method: {normalized_method}")
    if target_outlet:
        run_logs.append(f"Target outlet: {target_outlet}")
        _append_log(f"Target outlet: {target_outlet}")
    if days_back is not None:
        run_logs.append(f"Days back: {days_back}")
        _append_log(f"Days back: {days_back}")

    cmd = [python_exec, "-m", "src.collection.scraper"]
    if target_outlet:
        cmd.extend(["--outlet", target_outlet])
    cmd.extend(["--method", normalized_method])
    if days_back is not None:
        cmd.extend(["--days-back", str(days_back)])

    env = os.environ.copy()
    if normalized_method == "http":
        env["SCRAPE_USE_PLAYWRIGHT"] = "false"
    elif normalized_method == "playwright":
        env["SCRAPE_USE_PLAYWRIGHT"] = "true"

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            cwd=backend_dir,
            env=env,
        )
        for line in proc.stdout:  # type: ignore
            stripped = line.rstrip()
            if stripped:
                run_logs.append(stripped)
                _append_log(stripped)
        proc.wait()

        if proc.returncode != 0:
            run_status = "error"
            run_error = f"Scraper failed with exit code {proc.returncode}"
            run_logs.append(f"Scraper failed (exit {proc.returncode})")
            _update_state(
                running=False,
                status="error",
                finished_at=datetime.utcnow().isoformat(),
                error=run_error,
            )
            _append_log(f"Scraper failed (exit {proc.returncode})")
            return

        run_logs.append("Scraper completed successfully")
        _append_log("Scraper completed successfully")
        _update_state(
            running=False,
            status="done",
            current_stage_index=1,
            finished_at=datetime.utcnow().isoformat(),
        )
    except Exception as exc:
        run_status = "error"
        run_error = str(exc)
        run_logs.append(f"Error running scraper: {str(exc)}")
        _append_log(f"Error running scraper: {str(exc)}")
        _update_state(
            running=False,
            status="error",
            finished_at=datetime.utcnow().isoformat(),
            error=run_error,
        )
    finally:
        finished_at = datetime.utcnow()
        try:
            _persist_scrape_run_log(started_at, finished_at, run_status, run_error, run_logs)
        except Exception:
            # Do not fail scraper flow if persisting logs fails.
            pass


@router.get("/pipeline-status")
def get_pipeline_status():
    with _state_lock:
        return dict(_pipeline_state)


@router.get("/scrape-logs", response_model=List[schemas.ScrapeRunLogResponse])
def list_scrape_logs(
    limit: int = Query(10, ge=1, le=100),
    db: Session = Depends(get_db),
):
    _ensure_scrape_log_table()
    rows = (
        db.query(models.ScrapeRunLog)
        .order_by(models.ScrapeRunLog.id.desc())
        .limit(limit)
        .all()
    )
    return rows


@router.get("/scrape-logs/latest", response_model=Optional[schemas.ScrapeRunLogResponse])
def latest_scrape_log(db: Session = Depends(get_db)):
    _ensure_scrape_log_table()
    row = db.query(models.ScrapeRunLog).order_by(models.ScrapeRunLog.id.desc()).first()
    return row


@router.post("/clean-and-rescrape")
def clean_and_rescrape(background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    with _state_lock:
        if _pipeline_state["running"]:
            raise HTTPException(status_code=409, detail="Scraper is already running.")

    try:
        db.execute(text('DELETE FROM "Article";'))
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Article cleanup failed: {str(exc)}")

    background_tasks.add_task(run_scraper_task)
    return {
        "status": "ok",
        "message": "Article table cleaned and scraper started in the background.",
    }


@router.post("/scrape-outlet")
def scrape_single_outlet(
    payload: schemas.OutletScrapeRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    with _state_lock:
        if _pipeline_state["running"]:
            raise HTTPException(status_code=409, detail="Scraper is already running.")

    method = _resolve_method(payload.method)
    outlet_name = payload.outlet_name.strip()
    if not outlet_name:
        raise HTTPException(status_code=422, detail="outlet_name is required")

    exists = (
        db.query(models.Outlet.id)
        .filter(func.lower(models.Outlet.name) == outlet_name.lower())
        .first()
    )
    if not exists:
        raise HTTPException(status_code=404, detail=f'Outlet not found in DB: "{outlet_name}"')

    days_back = payload.days_back
    if days_back is not None and days_back <= 0:
        raise HTTPException(status_code=422, detail="days_back must be greater than 0")

    background_tasks.add_task(run_scraper_task, outlet_name, method, days_back)
    return {
        "status": "ok",
        "message": f'Started scraping outlet "{outlet_name}" with method "{method}".',
    }


@router.post("/clean-db")
def clean_db_only(db: Session = Depends(get_db)):
    try:
        db.execute(text('DELETE FROM "Article";'))
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Article cleanup failed: {str(exc)}")

    return {
        "status": "ok",
        "message": "Article table cleaned successfully.",
    }
