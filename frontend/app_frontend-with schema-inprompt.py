import requests
import streamlit as st

st.title("Supermarket SQL Assistant")

schema = st.text_area("Paste Database Schema:")
question = st.text_input("Ask a question about the data:")

if st.button("Run Query"):
    response = requests.post(
        "http://localhost:8000/query",
        json={"schema": schema, "question": question}

    )
    st.write("### Raw Response (debug)")
    st.text(response.text)  # always show raw response

    if response.status_code == 200:
        data = response.json()

        # Debug: show the full response
        st.write("### Raw Response")
        st.json(data)

        # Show SQL if available
        if "final_sql" in data and data["final_sql"]:
            st.write("### Generated SQL")
            st.code(data["final_sql"], language="sql")
        else:
            st.warning("⚠️ No SQL was generated. Check the backend logs.")

        # Show result if available
        if "result" in data and data["result"] is not None:
            st.write("### Query Result")
            st.json(data["result"])

        # Show attempts log if available
        if "attempts" in data and data["attempts"]:
            st.write("### Attempts Log")
            st.json(data["attempts"])

        # Show top-level error if present
        if "error" in data and data["error"]:
            st.error(f"Backend Error: {data['error']}")
