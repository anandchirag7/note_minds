from typing import TypedDict, Annotated, List, Union, Dict, Any
import operator
import re

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, FunctionMessage
from langchain_core.agents import AgentAction, AgentFinish
from langgraph.graph import StateGraph, END

# Import Tools
from rag_implement.tools.vector_tool import vector_tool
from rag_implement.tools.graph_cypher_tool import graph_cypher_tool
from rag_implement.tools.vector_graph_tool import vector_graph_tool

# Import LLM
from rag_implement.config import get_llm

# =========================================================
# STATE DEFINITION
# =========================================================

class AgentState(TypedDict):
    input: str
    messages: Annotated[List[BaseMessage], operator.add]
    agent_outcome: Union[AgentAction, AgentFinish, None]
    intermediate_steps: Annotated[List[tuple], operator.add]

# =========================================================
# TOOLS SETUP
# =========================================================

tools = {
    "vector-tool": vector_tool,
    "graph-cypher-tool": graph_cypher_tool,
    "vector-graph-tool": vector_graph_tool
}

# =========================================================
# PROMPT & PARSING
# =========================================================

REACT_PROMPT = """Answer the following questions as best you can. You have access to the following tools:

{tool_descriptions}

Use the following format:

Question: the input question you must answer
Thought: you should always think about what to do
Action: the action to take, should be one of [{tool_names}]
Action Input: the input to the action
Observation: the result of the action
... (this Thought/Action/Action Input/Observation can repeat N times)
Thought: I now know the final answer
Final Answer: the final answer to the original input question

Begin!

Question: {input}
Thought:{agent_scratchpad}"""

def format_log_to_str(intermediate_steps):
    """Construct the scratchpad string from previous steps."""
    log = ""
    for action, observation in intermediate_steps:
        log += f"\nAction: {action.tool}\nAction Input: {action.tool_input}\nObservation: {observation}\nThought:"
    return log

def parse_output(text: str) -> Union[AgentAction, AgentFinish]:
    """Parse the LLM output into an Action or Finish."""
    
    # Check for Final Answer
    if "Final Answer:" in text:
        return AgentFinish(
            return_values={"output": text.split("Final Answer:")[-1].strip()},
            log=text
        )
    
    # Check for Action
    # Regex to find "Action: <tool>" and "Action Input: <input>"
    # Matches: Action: vector-tool \n Action Input: query
    action_match = re.search(r"Action:\s*(.*?)\n", text, re.DOTALL)
    input_match = re.search(r"Action Input:\s*(.*)", text, re.DOTALL)
    
    if action_match and input_match:
        tool_name = action_match.group(1).strip()
        tool_input = input_match.group(1).strip()
        return AgentAction(tool=tool_name, tool_input=tool_input, log=text)
    
    # Fallback: Try JSON parsing for models that output JSON
    try:
        # Extract JSON blob if wrapped in markdown
        json_text = text
        if "```json" in text:
            json_text = text.split("```json")[1].split("```")[0].strip()
        elif "```" in text:
             json_text = text.split("```")[1].split("```")[0].strip()
        
        # If text looks like JSON (starts with {)
        if json_text.strip().startswith("{"):
            import json
            data = json.loads(json_text)
            
            # Map common JSON schema variants to AgentAction
            # Schema 1: {"tool": "name", "action_input": "input"}
            # Schema 2: {"action": "name", "action_input": "input"}
            # Schema 3: {"function": "name", "arguments": "input"}
            
            tool_name = data.get("tool") or data.get("action") or data.get("function")
            tool_input = data.get("action_input") or data.get("arguments") or data.get("parameters")
            
            if tool_name and tool_input:
                # If tool_input is a dict, convert to string (expected by our tools usually) or pass as is?
                # Our tools expect a string `query`.
                if isinstance(tool_input, dict):
                     # Flatten or extract common key
                     if "query" in tool_input:
                         tool_input = tool_input["query"]
                     else:
                         tool_input = json.dumps(tool_input)
                
                return AgentAction(tool=tool_name, tool_input=str(tool_input), log=text)
    except Exception:
        pass # Not valid JSON
    
    # Fallback: if no action found but not final answer, maybe retry or just return text
    # For robust handling, try to treat as Final Answer if it looks complete, 
    # otherwise we might get stuck in loops.
    return AgentFinish(return_values={"output": text}, log=text)

# =========================================================
# NODES
# =========================================================

def call_model(state: AgentState):
    """
    Invokes the LLM with the current prompt context.
    """
    llm = get_llm()
    messages = state['messages']
    user_input = state['input']
    intermediate_steps = state.get('intermediate_steps', [])
    
    # Construct Prompt
    tool_descs = "\n".join([f"{name}: {t.description}" for name, t in tools.items()])
    tool_names = ", ".join(tools.keys())
    
    scratchpad = format_log_to_str(intermediate_steps)
    
    final_prompt = REACT_PROMPT.format(
        tool_descriptions=tool_descs,
        tool_names=tool_names,
        input=user_input,
        agent_scratchpad=scratchpad
    )
    
    # Call Custom LLM
    # Note: Our adapter expects a list of dicts/messages
    response = llm.invoke([HumanMessage(content=final_prompt)])
    
    # Parse Result
    agent_outcome = parse_output(response.content)
    
    return {"agent_outcome": agent_outcome}

def call_tool(state: AgentState):
    """
    Executes the tool decided by the agent.
    """
    agent_action = state['agent_outcome']
    
    # Execute selection
    tool_name = agent_action.tool
    tool_input = agent_action.tool_input
    
    if tool_name in tools:
        print(f"--- Executing Tool: {tool_name} with input: {tool_input} ---")
        try:
            observation = tools[tool_name].invoke(tool_input)
        except Exception as e:
            observation = f"Error executing tool: {e}"
    else:
        observation = f"Error: Tool {tool_name} not found. Please select from {list(tools.keys())}."
        
    print(f"--- Observation: {str(observation)[:100]}... ---")
        
    return {
        "intermediate_steps": [(agent_action, str(observation))]
    }

# =========================================================
# GRAPH DEFINITION
# =========================================================

def should_continue(state: AgentState):
    """
    Conditional logic to determine next step.
    """
    outcome = state['agent_outcome']
    if isinstance(outcome, AgentFinish):
        return "end"
    else:
        return "continue"

workflow = StateGraph(AgentState)

workflow.add_node("agent", call_model)
workflow.add_node("action", call_tool)

workflow.set_entry_point("agent")

workflow.add_conditional_edges(
    "agent",
    should_continue,
    {
        "continue": "action",
        "end": END
    }
)

workflow.add_edge("action", "agent")

app = workflow.compile()

# =========================================================
# PUBLIC INTERFACE
# =========================================================

def get_rag_response(question: str) -> str:
    """
    Invokes the LangGraph agent chain.
    """
    inputs = {
        "input": question, 
        "messages": [HumanMessage(content=question)],
        "intermediate_steps": []
    }
    
    try:
        # Recursion limit prevents infinite loops
        result = app.invoke(inputs, config={"recursion_limit": 10})
        
        # Result state contains the final agent_outcome
        outcome = result['agent_outcome']
        if isinstance(outcome, AgentFinish):
            return outcome.return_values['output']
        return "Error: Agent did not reach a conclusion."
        
    except Exception as e:
        return f"Error executing Graph Agent: {e}"
