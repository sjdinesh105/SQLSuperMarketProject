from langchain.sql_database import SQLDatabase
from langchain.agents import create_sql_agent
from langchain.chat_models import ChatOpenAI
from db.connection import engine
import os
from dotenv import load_dotenv

load_dotenv()

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

# LangChain SQL Database wrapper
db = SQLDatabase(engine)

# LLM setup
llm = ChatOpenAI(
    temperature=0,
    model_name="gpt-4o-mini",
    openai_api_key=OPENAI_API_KEY
)

# Create SQL Agent
agent = create_sql_agent(llm, db, verbose=True)
