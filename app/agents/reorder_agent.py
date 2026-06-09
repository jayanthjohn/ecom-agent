from app.agents.base_agent import BaseAgent
from app.tools.order_tools import REORDER_TOOL_DEFS, REORDER_HANDLERS

reorder_agent = BaseAgent(
    name="reorder-agent",
    prompt_file="reorder_agent.txt",
    tool_defs=REORDER_TOOL_DEFS,
    tool_handlers=REORDER_HANDLERS,
)
