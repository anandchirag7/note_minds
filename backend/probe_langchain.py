import sys
try:
    import langchain
    print(f"LangChain Path: {langchain.__file__}")
    print(f"LangChain Version: {langchain.__version__}")
except:
    print("LangChain not found")

try:
    import langchain.agents
    print("langchain.agents members:", dir(langchain.agents))
except ImportError as e:
    print("Could not import langchain.agents:", e)

try:
    from langchain.agents import AgentExecutor
    print("Found AgentExecutor in langchain.agents")
except ImportError:
    print("AgentExecutor NOT in langchain.agents")
    try:
        from langchain.agents.agent import AgentExecutor
        print("Found AgentExecutor in langchain.agents.agent")
    except ImportError:
        print("AgentExecutor NOT in langchain.agents.agent")
