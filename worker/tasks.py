# worker/tasks.py
import os
import json
import time
from celery import current_task
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from shared.models import Job, JobStatus, ExtractedDataSchema
from pypdf import PdfReader 
from google import genai
from google.genai import types 
from worker.celery_app import celery_app

# --- 1. Database Setup ---
SQLALCHEMY_DATABASE_URL = (
    f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}"
    f"@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}" 
)
engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_worker_session():
    """Returns a fresh DB session for the current task."""
    engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# --- 2. GenAI Client Initialization ---
try:
    genai_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
except Exception as e:
    print(f"CRITICAL: GenAI Client initialization failed: {e}")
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
    if not genai_client:
        # (Keep your existing mock fallback here)
        return {...}

    # 🌟 EXPANDED SYSTEM INSTRUCTION 🌟
    system_instruction = (
        "You are a specialized auditor for reimbursement forms. "
        "Your task is to extract data from multiple columns: 'Amount to be Reimbursed' and 'In-Kind Match'.\n"
        "Specifically:\n"
        "1. Capture Activity items (like Mileage and Meals).\n"
        "2. Capture 'Other' items (like Laptop and Projector rentals) as line items.\n"
        "3. Identify the 'Bill To' address and name.\n"
        "4. Suggest the GL account (e.g., 'Travel & Meals' if mileage is dominant).\n"
        "Output must be strictly valid JSON matching the schema."
    )
    
    prompt = f"Analyze and categorize the following document text:\n\n{raw_text}"

    # The API call remains the same because it uses the updated ExtractedDataSchema
    response = genai_client.models.generate_content(
        model='gemini-2.5-flash',
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=ExtractedDataSchema, 
        ),
    )

    return json.loads(response.text)

# --- 3. THE BOUND CELERY TASK ---

# --- STAGE 1: Text Extraction ---
@celery_app.task(name='extract_text')
def extract_text_task(file_url: str, job_id: str):
    db = SessionLocal()
    try:
        # Update Status to PROCESSING
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if job:
            job.status = JobStatus.PROCESSING
            db.commit()

        print(f"[{job_id}] Stage 1: Extracting text from PDF...")
        
        # NOTE: Using the file path you provided
        local_path = "worker/Invoice 1.pdf" 
        
        reader = PdfReader(local_path)
        text = ""
        for page in reader.pages:
            text += page.extract_text() + "\n"
        
        if not text.strip():
            text = "Empty PDF content fallback."

        return {"raw_text": text, "job_id": job_id}
    except Exception as e:
        print(f"Stage 1 Error: {e}")
        raise e
    finally:
        db.close()

# --- STAGE 2: Document Classification ---
@celery_app.task(name='classify_document')
def classify_task(input_data: dict):
    text = input_data["raw_text"]
    job_id = input_data["job_id"]
    
    if not genai_client:
        input_data["doc_type"] = "Invoice" # Mock fallback
        return input_data

    print(f"[{job_id}] Stage 2: Classifying document type...")

    prompt = "Classify this document: Invoice, Receipt, or Purchase Order. Return ONLY the word."
    
    try:
        response = genai_client.models.generate_content(
            model='gemini-2.0-flash', 
            contents=prompt
        )
        input_data["doc_type"] = response.text.strip()
        return input_data
    except Exception as e:
        print(f"Stage 2 Error: {e}")
        input_data["doc_type"] = "Invoice" # Resilient fallback
        return input_data

# --- STAGE 3: Final Extraction & GL Coding ---
@celery_app.task(name='extract_structured_data')
def extraction_task(input_data: dict):
    text = input_data["raw_text"]
    doc_type = input_data["doc_type"]
    job_id = input_data["job_id"]
    
    db = SessionLocal()
    try:
        print(f"[{job_id}] Stage 3: Extracting {doc_type} data and GL Coding...")

        instruction = (
            f"You are a specialized auditor. Extract details from this {doc_type}. "
            "Identify reimbursed amounts, in-kind matches, and provide GL coding."
        )
        
        response = genai_client.models.generate_content(
            model='gemini-2.0-flash',
            contents=text,
            config=types.GenerateContentConfig(
                system_instruction=instruction,
                response_mime_type="application/json",
                response_schema=ExtractedDataSchema,
            ),
        )

        # Save Final Result
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if job:
            job.extracted_data = json.loads(response.text)
            job.status = JobStatus.COMPLETE
            db.commit()
            print(f"[{job_id}] PIPELINE SUCCESS.")

        return job.extracted_data if job else None
    
    except Exception as e:
        print(f"Stage 3 Error: {e}")
        job = db.query(Job).filter(Job.job_id == job_id).first()
        if job:
            job.status = JobStatus.FAILED
            db.commit()
        raise e
    finally:
        db.close()



# # (This section remains unchanged as it handles the orchestration, not the business logic)
# @celery_app.task(bind=True, name='process_document')
# def process_document_task(self, job_id: str, file_url: str):
#     """
#     Main task to orchestrate document retrieval, AI extraction, and database updates.
#     """
#     # Use a generator to ensure the database session is opened and closed correctly
#     db_session_gen = get_worker_session()
#     db = next(db_session_gen)
    
#     try:
#         # Step 1: Set Status to PROCESSING
#         job = db.query(Job).filter(Job.job_id == job_id).first()
#         if not job:
#             # We use the correct DB name and connection, so this shouldn't fail unless the job ID is wrong
#             raise ValueError(f"Job ID {job_id} not found.")

#         job.status = JobStatus.PROCESSING
#         db.commit()
#         print(f"[{job_id}] Status set to PROCESSING.")

#         # Step 2: Retrieve and Prepare Document
#         raw_text = extract_text_from_pdf(file_url)
        
#         # Step 3: Run GenAI Extraction (REAL API CALL)
#         # If this fails, the exception is caught below
#         extracted_data = run_genai_extraction(raw_text)
        
#         # Step 4: Update Status to COMPLETE and Store Result
#         job.status = JobStatus.COMPLETE
#         job.extracted_data = extracted_data
#         db.commit()
        
#         print(f"[{job_id}] SUCCESS: Data extracted and stored.")
        
#         return extracted_data
        
#     except Exception as e:
#         # Step 5: Handle Failure and Update Status (including Gemini API failure)
#         error_msg = f"Task failed: {e.__class__.__name__}: {str(e)}"
#         print(f"[{job_id}] FAILURE: {error_msg}")
        
#         # Use a new session block for failure update just in case the original session was corrupted
#         try:
#             db.rollback() 
#             job.status = JobStatus.FAILED
#             job.error_message = error_msg
#             db.commit()
#         except Exception as rollback_e:
#             print(f"CRITICAL: Failed to update status after primary error: {rollback_e}")

#         # Retry the task if it's a transient failure (like a connection error)
#         raise self.retry(exc=e, countdown=5) 
        
#     finally:
#         # Ensure the worker's DB session is closed cleanly
#         try:
#             db_session_gen.close()
#         except Exception as close_e:
#             print(f"Error closing DB session: {close_e}")