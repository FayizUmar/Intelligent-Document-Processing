# worker/celery_app.py

import os
from celery import Celery
from dotenv import load_dotenv

# Load environment variables from .env file (for local development)
load_dotenv()

# --- 1. Construct the Celery Backend URL (for storing results) ---
# We reuse the DB credentials to construct the connection string for Celery's backend
db_user = os.getenv("DB_USER")
db_password = os.getenv("DB_PASSWORD")
db_host = os.getenv("DB_HOST")
db_name = os.getenv("DB_NAME")

# Format is 'db+postgresql://user:password@host/database'
CELERY_DB_BACKEND = f"db+postgresql://{db_user}:{db_password}@{db_host}/{db_name}"

# --- 2. Initialize the Celery Application ---
celery_app = Celery(
    'idp_worker',  # Name of the Celery app
    
    # CELERY_BROKER_URL comes directly from the .env and maps to the Redis container
    broker=os.getenv("CELERY_BROKER_URL"), 
    
    # Store results (status and data) in the PostgreSQL database
    backend=CELERY_DB_BACKEND,  
    
    # Specify which modules to look for tasks in (our tasks.py file)
    include=['worker.tasks'] 
)

# --- 3. Optional Configuration ---
# Setting timezones and result expiration for production-grade behavior
celery_app.conf.update(
    task_track_started=True,
    task_time_limit=300, # Max time a task can run (5 minutes)
    timezone='UTC',
    enable_utc=True,
)

# Optional: Add a logger here to confirm Celery starts up correctly
# import logging
# logger = logging.getLogger(__name__)
# logger.info("Celery App Initialized.")