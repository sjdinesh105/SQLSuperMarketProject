import os
import psycopg2
from dotenv import load_dotenv
from openai import OpenAI
from fastapi import FastAPI
from pydantic import BaseModel
from typing import Optional
import os
import json
import re

load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
DB_USER = os.getenv("DB_USER")
DB_PASS = os.getenv("DB_PASS")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")



client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# -------------------- Database connection --------------------
conn = psycopg2.connect(
    host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASS, database=DB_NAME
)

# -------------------- FastAPI setup --------------------
app = FastAPI(title="Supermarket SQL Agent API")

@app.get("/")
def root():
    return {"message": "Hello, FastAPI"}

# -------------------- Request model --------------------
class QueryRequest(BaseModel):
    schema: str       # Full DB schema as string
    question: str     # User question
    max_iterations: Optional[int] = 5

# -------------------- SQL generation function --------------------

def flatten_sql(sql: str) -> str:
    """Remove newlines and extra spaces from SQL for JSON response."""
    return " ".join(sql.split())


def clean_sql(sql: str) -> str:
    # Remove ```sql ... ``` or ``` ... ```
    sql = re.sub(r"```(?:sql)?\n", "", sql)  # remove opening ```
    sql = re.sub(r"```", "", sql)            # remove closing ```
    return sql.strip()

def apply_coalesce(sql: str) -> str:
    """
    Automatically wrap aggregates (SUM, AVG, COUNT) with COALESCE to avoid nulls.
    """
    sql = re.sub(r"\bSUM\s*\((.*?)\)", r"COALESCE(SUM(\1),0)", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bAVG\s*\((.*?)\)", r"COALESCE(AVG(\1),0)", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bCOUNT\s*\((.*?)\)", r"COALESCE(COUNT(\1),0)", sql, flags=re.IGNORECASE)
    return sql

def rows_to_dict(cursor, rows):
    """Convert psycopg2 rows to list of dicts {column: value}."""
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in rows]



def generate_sql(schema_info: str, prompt: str, max_iterations: int = 5):
    user_prompt = f"""
You are an expert SQL developer.
Here is the database schema:
{schema_info}

Based on this schema, generate a correct SQL query for the following question:
{prompt}

Only return the SQL query, nothing else.
"""
    
    last_sql = None
    final_result = None

    attempts: List[Dict[str, Any]] = []

    for i in range(max_iterations):
        # Call GPT
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "You are an expert SQL developer."},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0
        )

        sql_query = clean_sql(response.choices[0].message.content)
        sql_query = flatten_sql(sql_query)  # <-- flatten into a single line
        sql_query = apply_coalesce(sql_query)  # <-- fix NULL aggregates
        last_sql = sql_query

        # Try executing SQL
        try:
            with conn.cursor() as cur:
                cur.execute(sql_query)
                try:
                    rows = cur.fetchall()
                    final_result = rows_to_dict(cur, rows)
                except psycopg2.ProgrammingError:
                    final_result = None

            # ✅ Success → log and return
            attempts.append({
                "iteration": i + 1,
                "sql": sql_query,
                "status": "success",
                "error": None
            })
            return {
                "final_sql": last_sql,
                "result": final_result,
                "attempts": attempts
            }

        except Exception as e:
             # Rollback the failed transaction so connection stays usable
            conn.rollback()
            # ❌ Failed → log error and retry
            attempts.append({
                "iteration": i + 1,
                "sql": sql_query,
                "status": "error",
                "error": str(e)
            })

            user_prompt = f"""
Previous SQL attempt:
{sql_query}

Execution error:
{e}

Please correct the SQL query. Only return the corrected SQL.
"""

    # ❌ All retries failed
    return {
        "final_sql": last_sql,
        "result": None,
        "error": "Max iterations reached, query may still be invalid",
        "attempts": attempts
    }
# -------------------- API endpoint --------------------
@app.post("/query")
def run_query(request: QueryRequest):
    try:
        response = generate_sql(request.schema, request.question, max_iterations=request.max_iterations)
        return response
    except Exception as e:
        return {"error": str(e)}
