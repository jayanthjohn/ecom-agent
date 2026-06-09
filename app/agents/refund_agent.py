from app.agents.base_agent import BaseAgent
from app.tools.order_tools import REFUND_TOOL_DEFS, REFUND_HANDLERS

refund_agent = BaseAgent(
    name="refund-agent",
    prompt_file="refund_agent.txt",
    tool_defs=REFUND_TOOL_DEFS,
    tool_handlers=REFUND_HANDLERS,
)
