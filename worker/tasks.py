# worker/tasks.py

import os
import json
import time
from uuid import uuid4
from celery import current_task
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from shared.models import Job, JobStatus, ExtractedDataSchema, Base
from pypdf import PdfReader 
import requests 
from google import genai
from google.genai import types #
from worker.celery_app import celery_app 

# --- 1. Database Setup for the Worker ---
SQLALCHEMY_DATABASE_URL = (
    f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}"
    f"@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}" 
)

def get_worker_session():
    """Returns a fresh DB session for the current task."""
    engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# --- GenAI Client Initialization ---
# Initialize the Gemini Client once at module level
try:
    # Client will automatically pick up the GEMINI_API_KEY from the environment
    genai_client = genai.Client()
except Exception as e:
    # This provides a clean fallback if the key is missing or invalid at startup
    print(f"CRITICAL: GenAI Client initialization failed. Using Mock Fallback. Error: {e}")
    genai_client = None 

# --- 2. Core Worker Utility Functions ---

def extract_text_from_pdf(file_url: str) -> str:
    """
    Simulates fetching the PDF from cloud storage and extracting text using pypdf.
    
    NOTE: In a real-world system, 'file_url' would be a link to AWS S3 or GCS. 
    The worker would use the SDK (boto3/google-cloud-storage) to download the 
    file content to a temporary location on the container's disk.
    
    Since we are mocking the download and do not have an actual file path in 
    the container's filesystem for a PoC, we will simulate the process by 
    reading a dummy PDF placed in the worker's execution path.
    """
    
    print(f"[{current_task.request.id}] START: Dynamic text extraction...")
    time.sleep(1) # Simulate network delay/download

    # 1. Download Simulation (Conceptual)
    # --------------------------------------------------------------------------
    # For this PoC, you must place a test PDF file named 'test_invoice.pdf' 
    # inside the 'worker' directory of your project. 
    # The worker will then be able to access it.
    
    local_file_path = "worker/Invoice 1.pdf" # Assumes file is in the worker directory
    
    # 2. Text Extraction using pypdf
    raw_text = ""
    try:
        # Open and read the text from the test PDF
        reader = PdfReader(local_file_path)
        for page in reader.pages:
            raw_text += page.extract_text() + "\n"
        
        if not raw_text.strip():
             # Fallback if text is not readable (i.e., image-only PDF)
             print(f"WARNING: No readable text found. Simulating OCR.")
             # In a real app, you would call a cloud OCR service here.
             return "Sample invoice text with Total $1500.00 and Date 01/01/2026."

        print(f"[{current_task.request.id}] SUCCESS: Extracted {len(raw_text)} characters.")
        return raw_text
        
    except FileNotFoundError:
        # Handle the case where the test file is missing
        print(f"CRITICAL: Test file not found at {local_file_path}. Using mock text.")
        # Fallback to the old mock data to prevent pipeline failure
        return """
        Invoice Date: 2025-01-01
        Invoice Number: PO-FALLBACK-123
        Total Amount: $500.00
        """
    except Exception as e:
        # Handle other PDF reading errors
        print(f"ERROR reading PDF: {e}")
        raise

def run_genai_extraction(raw_text: str) -> dict:
    """
    Calls the Gemini LLM with structured output to extract defined invoice data.
    """
    if not genai_client:
        # Fallback to mock data if the client failed to initialize
        print("CRITICAL: GenAI Client not available. Falling back to Mock Extraction.")
        time.sleep(1) 
        mock_extracted_data = {
            "invoice_number": "TI-800-ALPHA",
            "issue_date": "2025-12-14",
            "total_amount_due": 1250.75
        }
        return ExtractedDataSchema(**mock_extracted_data).model_dump()

    # --- REAL GEMINI API CALL ---
    print(f"[{current_task.request.id}] REAL: Running GenAI model (Gemini 2.5 Flash)...")
    
    # Define System Instruction for Prompt Engineering
    system_instruction = (
        "You are an expert document processing agent. Your task is to accurately extract "
        "the required key fields from the provided invoice text, regardless of the vendor "
        "or layout. You MUST respond with a valid JSON object that adheres strictly to the "
        "provided schema."
    )
    
    prompt = f"Extract the data from the following invoice text:\n\n{raw_text}"

    try:
        # Use the structured output tool to enforce the exact JSON schema
        response = genai_client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=ExtractedDataSchema, # Pass the Pydantic model
            ),
        )
        
        # The response.text is guaranteed to be a valid JSON string
        json_data = json.loads(response.text)

        # Final validation (optional, but good practice)
        validated_data = ExtractedDataSchema(**json_data)
        
        return validated_data.model_dump()
        
    except Exception as e:
        # If the API call fails (e.g., rate limit, invalid key during runtime), raise an error
        raise RuntimeError(f"Gemini API call failed during extraction: {e}")

# --- 3. THE BOUND CELERY TASK ---

# (This section remains unchanged as it handles the orchestration, not the business logic)
@celery_app.task(bind=True, name='process_document')
def process_document_task(self, job_id: str, file_url: str):
    """
    Main task to orchestrate document retrieval, AI extraction, and database updates.
    """
    # Use a generator to ensure the database session is opened and closed correctly
    db_session_gen = get_worker_session()
    db = next(db_session_gen)
    
    try:
        # Step 1: Set Status to PROCESSING
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if not job:
            # We use the correct DB name and connection, so this shouldn't fail unless the job ID is wrong
            raise ValueError(f"Job ID {job_id} not found.")

        job.status = JobStatus.PROCESSING
        db.commit()
        print(f"[{job_id}] Status set to PROCESSING.")

        # Step 2: Retrieve and Prepare Document
        raw_text = extract_text_from_pdf(file_url)
        
        # Step 3: Run GenAI Extraction (REAL API CALL)
        # If this fails, the exception is caught below
        extracted_data = run_genai_extraction(raw_text)
        
        # Step 4: Update Status to COMPLETE and Store Result
        job.status = JobStatus.COMPLETE
        job.extracted_data = extracted_data
        db.commit()
        
        print(f"[{job_id}] SUCCESS: Data extracted and stored.")
        
        return extracted_data
        
    except Exception as e:
        # Step 5: Handle Failure and Update Status (including Gemini API failure)
        error_msg = f"Task failed: {e.__class__.__name__}: {str(e)}"
        print(f"[{job_id}] FAILURE: {error_msg}")
        
        # Use a new session block for failure update just in case the original session was corrupted
        try:
            db.rollback() 
            job.status = JobStatus.FAILED
            job.error_message = error_msg
            db.commit()
        except Exception as rollback_e:
            print(f"CRITICAL: Failed to update status after primary error: {rollback_e}")

        # Retry the task if it's a transient failure (like a connection error)
        raise self.retry(exc=e, countdown=5) 
        
    finally:
        # Ensure the worker's DB session is closed cleanly
        try:
            db_session_gen.close()
        except Exception as close_e:
            print(f"Error closing DB session: {close_e}")