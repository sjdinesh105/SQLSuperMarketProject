import os
from sqlalchemy import create_engine
from dotenv import load_dotenv

# Load .env variables
load_dotenv()

DB_USER = os.getenv("DB_USER")
DB_PASS = os.getenv("DB_PASS")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")

# SQLAlchemy engine
engine = create_engine(
    f"postgresql+psycopg2://{DB_USER}:{DB_PASS}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
)

# Optional: test connection
def test_connection():
    with engine.connect() as conn:
        result = conn.execute("SELECT 1")
        print("DB connection successful:", result.fetchone()[0])
