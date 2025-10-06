from agent.sql_agent import agent

def run():
    print("=== Supermarket LangChain SQL Agent ===")
    while True:
        prompt = input("\nEnter your question (or 'exit' to quit): ")
        if prompt.lower() in ["exit", "quit"]:
            break
        try:
            result = agent.run(prompt)
            print("\nResult:\n", result)
        except Exception as e:
            print("Error:", e)

if __name__ == "__main__":
    run()
