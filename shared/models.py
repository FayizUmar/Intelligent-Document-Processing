# shared/models.py

from sqlalchemy import Column, Integer, String, DateTime, Enum, JSON
from sqlalchemy.orm import declarative_base
from datetime import datetime
from enum import Enum as PyEnum
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any

# --- 1. Enumeration for Job Status ---
class JobStatus(PyEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    
# Base class for the ORM models
Base = declarative_base()

# --- 2. SQLAlchemy ORM Model for the Database ---
class Job(Base):
    """Maps to the 'jobs' table in PostgreSQL."""
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, index=True)
    
    # job_id is the UUID returned to the client
    job_id = Column(String, unique=True, index=True, nullable=False) 
    
    # Store the URL where the raw file is saved (e.g., S3/GCS URL)
    file_url = Column(String, nullable=False)
    
    # Use SQLAlchemy Enum to map the Python Enum to a database type
    status = Column(Enum(JobStatus), default=JobStatus.PENDING, nullable=False)
    
    # Use JSON type to store the final, extracted structured data
    extracted_data = Column(JSON, nullable=True) 
    
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Optional field to store error message if status is FAILED
    error_message = Column(String, nullable=True) 

    def __repr__(self):
        return f"<Job(job_id='{self.job_id}', status='{self.status.value}')>"


# --- 3. Pydantic Schemas for FastAPI Responses ---
# These ensure data is validated and serialized correctly for the client.

class ExtractedDataSchema(BaseModel):
    """Schema for the final extracted invoice data."""
    invoice_number: Optional[str] = Field(None, example="INV-98765")
    issue_date: Optional[str] = Field(None, example="2025-12-14")
    total_amount_due: Optional[float] = Field(None, example=1250.75)
    
class JobResponse(BaseModel):
    """The response returned immediately after POST /upload."""
    job_id: str = Field(..., example="a1b2c3d4-e5f6-7890-abcd-ef0123456789")
    status: JobStatus = JobStatus.PENDING

class JobStatusResponse(BaseModel):
    """The response returned after GET /status/{job_id}."""
    job_id: str = Field(..., example="a1b2c3d4-e5f6-7890-abcd-ef0123456789")
    status: JobStatus
    file_url: str
    extracted_data: Optional[Dict[str, Any]] = None
    created_at: datetime
    error_message: Optional[str] = None

    # Configuration for Pydantic to work with SQLAlchemy ORM models
    class Config:
        use_enum_values = True  # Output enum value as string
        from_attributes = True  # Use ORM mode for serialization
        
class LineItem(BaseModel):
    description: str
    reimbursed_amount: Optional[float] = Field(None, description="Amount from the 'Amount to be Reimbursed' column.")
    in_kind_match: Optional[float] = Field(None, description="Amount from the 'In-Kind Match' column.")
    total: float = Field(description="The total value for this specific row.")

class ExtractedDataSchema(BaseModel):
    document_type: str = Field(description="Classify the document (e.g., Invoice, Expense Report).")
    invoice_number: Optional[str] = Field(None, description="The unique reference number (e.g., XX001).")
    vendor_name: Optional[str] = Field(None, description="The entity issuing the invoice (e.g., SAFVIC).")
    bill_to: Optional[str] = Field(None, description="The entity being billed (e.g., TMPA/SAFVIC).")
    
    # Financial Totals
    total_reimbursed: float = Field(description="The final total of the 'Amount to be Reimbursed' column.")
    total_in_kind: float = Field(0.0, description="The final total of the 'In-Kind Match' column.")
    
    line_items: List[LineItem] = Field(description="Detailed list of all activity and 'Other' items.")
    
    # Intelligent Tasks
    suggested_gl_account: str = Field(description="The accounting category (e.g., Travel & Meals, Professional Services).")
    confidence_score: float = Field(description="AI confidence score between 0 and 1.")