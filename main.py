import os
import psycopg2
from dotenv import load_dotenv
import google.generativeai as genai
from fastapi import FastAPI
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
import json
import re
import traceback

# -------------------- Load Env --------------------
load_dotenv()

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
DB_USER = os.getenv("DB_USER")
DB_PASS = os.getenv("DB_PASS")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")

genai.configure(api_key=GOOGLE_API_KEY)

# -------------------- Database connection --------------------
conn = psycopg2.connect(
    host=DB_HOST, port=DB_PORT, user=DB_USER, password=DB_PASS, database=DB_NAME
)

# -------------------- FastAPI setup --------------------
app = FastAPI(title="Supermarket SQL Agent API")

@app.get("/")
def root():
    return {"message": "Hello, FastAPI with Gemini LLM"}

# -------------------- Request model --------------------
class QueryRequest(BaseModel):
    question: str
    max_iterations: Optional[int] = 5

# -------------------- Utility functions --------------------
def clean_sql(sql: str) -> str:
    sql = re.sub(r"```(?:sql)?\n", "", sql)
    sql = re.sub(r"```", "", sql)
    return sql.strip()

def flatten_sql(sql: str) -> str:
    return " ".join(sql.split())

def apply_coalesce(sql: str) -> str:
    sql = re.sub(r"\bSUM\s*\((.*?)\)", r"COALESCE(SUM(\1),0)", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bAVG\s*\((.*?)\)", r"COALESCE(AVG(\1),0)", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bCOUNT\s*\((.*?)\)", r"COALESCE(COUNT(\1),0)", sql, flags=re.IGNORECASE)
    return sql

def rows_to_dict(cursor, rows):
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in rows]

# -------------------- STEP 1: Schema Introspection --------------------
def get_db_schema() -> str:
    schema_text = ""
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position;
            """)
            rows = cur.fetchall()
    except Exception as e:
        return f"Error retrieving schema: {str(e)}"

    tables = {}
    for table, column, dtype in rows:
        tables.setdefault(table, []).append(f"{column} {dtype}")

    for table, cols in tables.items():
        schema_text += f"{table}(\n  " + ",\n  ".join(cols) + "\n)\n\n"

    return schema_text.strip()

# -------------------- Gemini Chat Function --------------------
#def call_gemini(user_prompt: str) -> str:
    
   # response = genai.chats.create(
   #     model="gemini-2.5-flash",  # Gemini model
   #     messages=[
    #        {"role": "system", "content": "You are an expert SQL developer."},
    #        {"role": "user", "content": user_prompt}
    #    ],
    #    temperature=0
   # )
    #return clean_sql(response.last)

def call_gemini(user_prompt: str) -> str:
    # Prepend role-like instruction to the prompt
    full_prompt = f"""
You are an expert SQL developer.
{user_prompt}
"""

    model = genai.GenerativeModel("gemini-2.5-flash")

    response = model.generate_content(full_prompt, generation_config={"temperature": 0})
    return clean_sql(response.text.strip())   

# -------------------- STEP 2: LLM-as-Judge --------------------
def judge_sql(schema_info: str, sql_query: str, question: str) -> str:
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
    judged_sql = call_gemini(judge_prompt)
    return flatten_sql(judged_sql)

# -------------------- Logging --------------------
def log_query(question: str, generated_sql: str, judged_sql: str, result, status: str, error: str = None):
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS query_logs (
                    id SERIAL PRIMARY KEY,
                    question TEXT,
                    generated_sql TEXT,
                    judged_sql TEXT,
                    result JSONB,
                    status TEXT,
                    error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                INSERT INTO query_logs (question, generated_sql, judged_sql, result, status, error)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (question, generated_sql, judged_sql, json.dumps(result) if result else None, status, error))
        conn.commit()
    except Exception as e:
        if conn:
            conn.rollback()
        print("Error logging query:", e)
        print(traceback.format_exc())

# -------------------- SQL Generation --------------------
def generate_sql(question: str, max_iterations: int = 5):
    schema_info = get_db_schema()
    user_prompt = f"""
You are an expert SQL developer.
Here is the database schema:
{schema_info}

Based on this schema, generate a correct SQL query for the following question:
{question}

Only return the SQL query, nothing else.
"""
    last_sql = None
    final_result = None
    attempts: List[Dict[str, Any]] = []

    for i in range(max_iterations):
        sql_query = call_gemini(user_prompt)
        sql_query = flatten_sql(sql_query)
        sql_query = apply_coalesce(sql_query)
        last_sql = sql_query

        judged_sql = judge_sql(schema_info, sql_query, question)
        last_sql = judged_sql

        try:
            with conn.cursor() as cur:
                cur.execute(judged_sql)
                try:
                    rows = cur.fetchall()
                    final_result = rows_to_dict(cur, rows)
                except psycopg2.ProgrammingError:
                    final_result = None

            attempts.append({
                "iteration": i + 1,
                "sql": judged_sql,
                "status": "success",
                "error": None
            })
            log_query(question, sql_query, judged_sql, final_result, "success")
            return {
                "final_sql": last_sql,
                "result": final_result,
                "attempts": attempts
            }

        except Exception as e:
            conn.rollback()
            attempts.append({
                "iteration": i + 1,
                "sql": judged_sql,
                "status": "error",
                "error": str(e)
            })
            log_query(question, sql_query, judged_sql, None, "error", str(e))
            user_prompt = f"""
Previous SQL attempt:
{judged_sql}

Execution error:
{e}

Please correct the SQL query. Only return the corrected SQL.
"""

    return {
        "final_sql": last_sql,
        "result": None,
        "error": "Max iterations reached, query may still be invalid",
        "attempts": attempts
    }

# -------------------- API Endpoint --------------------
@app.post("/query")
def run_query(request: QueryRequest):
    try:
        response = generate_sql(request.question, max_iterations=request.max_iterations)
        return response
    except Exception as e:
        return {"error": str(e)}