# gateway/main.py

from fastapi import FastAPI, UploadFile, File, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import Annotated
from uuid import uuid4
import time

# Import shared models and database utilities
from shared.models import Job, JobResponse, JobStatus, JobStatusResponse, JobStatus
from gateway.database import get_db, create_db_and_tables

# Import the Celery task from the worker directory
# NOTE: This import works because both API and Worker are in the same volume/repo
from worker.tasks import process_document_task 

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

# --- 2. Endpoint: POST /upload (Delegation) ---
@app.post("/document/upload", response_model=JobResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(
    file: UploadFile = File(..., description="The PDF document to process."),
    db: DBSession = None
):
    """
    Handles file upload, saves the file URL to Cloud Storage (MOCKED), 
    and delegates the extraction task to the Celery Worker.
    """
    
    # 1. Generate a unique Job ID
    job_id = str(uuid4())
    
    # 2. MOCK: Save File to Cloud Storage
    # In a real app, you would use 'file.read()' and upload it to S3/GCS using boto3/GCP SDK.
    # For the PoC, we just print the file info and generate a mock URL.
    mock_file_url = f"s3://idp-poc-bucket/{job_id}/{file.filename}"
    print(f"[{job_id}] MOCK: File uploaded to {mock_file_url}. MIME Type: {file.content_type}")
    
    # 3. Log the Job in the Database (PENDING Status)
    new_job = Job(
        job_id=job_id,
        file_url=mock_file_url,
        status=JobStatus.PENDING
    )
    db.add(new_job)
    db.commit()
    db.refresh(new_job)
    
    # 4. DELEGATE: Send the task to the Celery Worker
    # .delay() sends the job_id and file_url to the Redis queue
    print(f"[{job_id}] Sending task to Celery...")
    process_document_task.delay(job_id=job_id, file_url=mock_file_url)
    
    # 5. Return immediate response (HTTP 202 ACCEPTED)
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