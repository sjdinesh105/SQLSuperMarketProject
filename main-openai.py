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
import traceback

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


# -------------------- STEP 1: Schema introspection --------------------
def get_db_schema() -> str:
    """Fetch table/column info from Postgres and format as text schema."""
    schema_text = ""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position;
        """)
        rows = cur.fetchall()

    tables = {}
    for table, column, dtype in rows:
        tables.setdefault(table, []).append(f"{column} {dtype}")

    for table, cols in tables.items():
        schema_text += f"{table}(\n  " + ",\n  ".join(cols) + "\n)\n\n"

    return schema_text.strip()

# -------------------- Logging --------------------
def log_query(question: str, generated_sql: str, judged_sql: str, result, status: str, error: str = None):
    try:
        with conn.cursor() as cur:
            cur.execute( """
            INSERT INTO query_logs (question, generated_sql, judged_sql, result, status, error)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (question, generated_sql, judged_sql, json.dumps(result) if result else None, status, error))
        conn.commit()  # commit only if insert succeeds
        print("Sucessfully logged");

    except Exception as e:
        if conn:
            conn.rollback()  # rollback to keep connection usable
        print("Error logging query:", e)
        print(traceback.format_exc())  

# -------------------- STEP 2: LLM-as-Judge --------------------
def judge_sql(schema_info: str, sql_query: str, question: str) -> str:
    """
    Ask the LLM to review SQL for correctness before execution.
    Returns corrected SQL or same SQL if fine.
    """
    judge_prompt = f"""
You are an expert SQL reviewer.
Here is the database schema:
{schema_info}

The user question is:
{question}

The generated SQL is:
{sql_query}

Check if this SQL is valid given the schema and the question.
- If valid, return the same SQL.
- If invalid, return a corrected SQL query.
Only return SQL, nothing else.
"""
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": "You are a strict SQL validator."},
            {"role": "user", "content": judge_prompt}
        ],
        temperature=0
    )
    judged_sql = clean_sql(response.choices[0].message.content)
    return flatten_sql(judged_sql)

# -------------------- SQL generation function --------------------
def generate_sql(prompt: str, max_iterations: int = 5):
    schema_info = get_db_schema()   # 🔹 fetch schema automatically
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

        # Step 2: LLM-as-Judge reviews SQL
        judged_sql = judge_sql(schema_info, sql_query, prompt)
        last_sql = judged_sql

        # Step 3: Try executing SQL
        try:
            with conn.cursor() as cur:
                cur.execute(judged_sql)
                try:
                    rows = cur.fetchall()
                    final_result = rows_to_dict(cur, rows)
                except psycopg2.ProgrammingError:
                    final_result = None

            # ✅ Success → log and return
            attempts.append({
                "iteration": i + 1,
                "sql": judged_sql,
                "status": "success",
                "error": None
            })
 # ✅ log success
            log_query(prompt, sql_query, judged_sql, final_result, "success")

            return {
                "final_sql": last_sql,
                "result": final_result,
                "attempts": attempts
            }

           

        except Exception as e:
             # Rollback the failed transaction so connection stays usable
            conn.rollback()
            error_msg = str(e)
            # ❌ Failed → log error and retry
            attempts.append({
                "iteration": i + 1,
                "sql": judged_sql,
                "status": "error",
                "error": str(e)
            })

            # ❌ log error
            log_query(prompt, sql_query, judged_sql, None, "error", error_msg)

            user_prompt = f"""
Previous SQL attempt:
{judged_sql}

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
        response = generate_sql(request.question, max_iterations=request.max_iterations)
        return response
    except Exception as e:
        return {"error": str(e)}
