# gateway/database.py

import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from shared.models import Base
from dotenv import load_dotenv
from time import sleep

# Load environment variables from .env file
load_dotenv()

# Build the connection string from environment variables
# Revert to using the actual database name specified in .env (idp_db)
SQLALCHEMY_DATABASE_URL = (
    f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}"
    f"@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}" 
)

# Create the SQLAlchemy Engine
# The 'pool_pre_ping' checks if the connection is still alive before using it
engine = create_engine(
    SQLALCHEMY_DATABASE_URL, 
    pool_pre_ping=True
)

# Create a SessionLocal class. Each SessionLocal instance will be a DB session.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Function to create tables (called on API startup)
def create_db_and_tables(retries=5, delay=5):
    """Create the database tables based on the models."""
    # Base.metadata.drop_all(bind=engine) # Optional: uncomment for quick testing
    for i in range(retries):
        try:
            print(f"Attempting to connect to DB and create tables (Attempt {i+1}/{retries})...")
            
            # This is the line that will fail if the DB isn't ready
            Base.metadata.create_all(bind=engine)
            print("DB connection successful and tables created!")
            return
        except Exception as e:
            print(f"DB connection failed: {e}. Retrying in {delay} seconds...")
            sleep(delay)
            
    # If the loop finishes without success, raise the final error
    raise ConnectionError("Failed to connect to the database after multiple retries.")


# Dependency to get a DB session (used by FastAPI routes)
def get_db():
    """Provides a fresh database session and ensures it is closed after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()