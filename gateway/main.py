# gateway/main.py

from fastapi import FastAPI, UploadFile, File, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import Annotated
from uuid import uuid4
from fastapi import FastAPI, UploadFile, File, status, Depends
from celery import chain
from sqlalchemy.orm import Session
from worker.tasks import extract_text_task, classify_task, extraction_task
from shared.models import Job, JobStatus, JobResponse
from gateway.database import get_db
from shared.models import Job, JobResponse, JobStatus, JobStatusResponse, JobStatus
from gateway.database import get_db, create_db_and_tables
from worker.tasks import extract_text_task, classify_task, extraction_task

# --- FastAPI App Initialization ---
app = FastAPI(
    title="Intelligent Document Processor API Gateway",
    description="Synchronous entry point for submitting and tracking document extraction jobs."
)

# Run this once on startup to ensure the database schema is created
@app.on_event("startup")
def startup_event():
    # Only try to create tables if we are not running tests
    print("Creating DB tables...")
    create_db_and_tables()

# Type alias for Dependency Injection
DBSession = Annotated[Session, Depends(get_db)]

@app.post("/document/upload", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    file: UploadFile = File(..., description="The PDF document to process."),
    db: Session = Depends(get_db)
):
    """
    Handles file upload and initiates a multi-stage orchestration chain:
    Text Extraction -> Classification -> Structured Data Extraction.
    """
    
    # 1. Generate a unique Job ID
    job_id = str(uuid4())
    
    # 2. MOCK: Generate Cloud Storage URL
    mock_file_url = f"s3://idp-poc-bucket/{job_id}/{file.filename}"
    print(f"[{job_id}] MOCK: File uploaded to {mock_file_url}")
    
    # 3. Log the Job in the Database (Initial PENDING Status)
    new_job = Job(
        job_id=job_id,
        file_url=mock_file_url,
        status=JobStatus.PENDING
    )
    db.add(new_job)
    db.commit()
    db.refresh(new_job)
    
    # 4. 🔗 DEFINE THE ORCHESTRATION CHAIN 🔗
    # .s() creates a "signature" (a blueprint of the task)
    # The output of Stage 1 flows into Stage 2, which flows into Stage 3
    workflow = chain(
        extract_text_task.s(file_url=mock_file_url, job_id=job_id),
        classify_task.s(),
        extraction_task.s()
    )
    
    # 5. DELEGATE: Execute the chain asynchronously
    print(f"[{job_id}] Initiating multi-stage pipeline chain...")
    workflow.apply_async()
    
    # 6. Return immediate response (HTTP 202 ACCEPTED)
    return JobResponse(job_id=job_id, status=JobStatus.PENDING)

# --- 3. Endpoint: GET /status/{job_id} (Status Check) ---
@app.get("/document/status/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: str, db: DBSession = None):
    """
    Checks the status and returns the result (if complete) from the database.
    """
    
    # 1. Query the Database
    job = db.query(Job).filter(Job.job_id == job_id).first()
    
    # 2. Handle Job Not Found
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job ID '{job_id}' not found."
        )
        
    # 3. Return the result using the Pydantic schema
    # Pydantic's ORM mode (from_attributes=True) handles the mapping
    return JobStatusResponse.model_validate(job)