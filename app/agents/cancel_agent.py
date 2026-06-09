from app.agents.base_agent import BaseAgent
from app.tools.order_tools import CANCEL_TOOL_DEFS, CANCEL_HANDLERS

cancel_agent = BaseAgent(
    name="cancel-agent",
    prompt_file="cancel_agent.txt",
    tool_defs=CANCEL_TOOL_DEFS,
    tool_handlers=CANCEL_HANDLERS,
)
