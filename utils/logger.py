# utils/logger.py
import psycopg2
import json
from psycopg2.extras import Json

def log_query(question, generated_sql=None, execution_result=None, judge_feedback=None, is_success=None, error_message=None):
    try:
        conn = psycopg2.connect(
            dbname="supermarket",
            user="postgres",
            password="dinesh2$A",
            host="localhost",
            port="5432"
        )
        cur = conn.cursor()

        cur.execute("""
            INSERT INTO query_logs 
            (question, generated_sql, execution_result, judge_feedback, is_success, error_message)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            question,
            generated_sql,
            Json(execution_result) if execution_result else None,
            judge_feedback,
            is_success,
            error_message
        ))

        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"⚠️ Failed to log query: {e}")
