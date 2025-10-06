# tests/test_sql_agent.py
import pytest
from fastapi.testclient import TestClient
from main import app  # assumes your FastAPI app is in main.py

client = TestClient(app)

def test_products_sold_last_week():
    payload = {
        "question": "How many products were sold last week?",
        "max_iterations": 3
    }
    response = client.post("/query", json=payload)
    data = response.json()

    # ✅ Ensure request was successful
    assert response.status_code == 200
    assert "final_sql" in data

    sql = data["final_sql"].lower()

    # ✅ Check SQL contains expected tables and fields
    assert "order_items" in sql
    assert "orders" in sql
    assert "sum(" in sql or "count(" in sql

    # ✅ Check that result is returned and is integer-like
    assert isinstance(data["result"], list)
    if data["result"]:  # If not empty
        result_row = data["result"][0]
        assert any(isinstance(val, (int, float)) for val in result_row.values())
