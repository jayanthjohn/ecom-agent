from app.agents.base_agent import BaseAgent
from app.tools.order_tools import LOOKUP_TOOL_DEFS, LOOKUP_HANDLERS

lookup_agent = BaseAgent(
    name="lookup-agent",
    prompt_file="lookup_agent.txt",
    tool_defs=LOOKUP_TOOL_DEFS,
    tool_handlers=LOOKUP_HANDLERS,
)
