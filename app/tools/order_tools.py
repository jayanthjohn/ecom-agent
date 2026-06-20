import uuid
from datetime import datetime
import newrelic.agent
from app.db.database import db_cursor

# ── Tool definitions ──────────────────────────────────────────────────────────

_LOOKUP_ORDER_DEF = {
    "type": "function",
    "function": {
        "name": "lookup_order",
        "description": "Look up a single order by order_id. Always call this before any action.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "The UUID of the order."}
            },
            "required": ["order_id"],
        },
    },
}

_LIST_CUSTOMER_ORDERS_DEF = {
    "type": "function",
    "function": {
        "name": "list_customer_orders",
        "description": "List all orders for a customer by their name. Returns up to 10 most recent orders.",
        "parameters": {
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "description": "Full or partial customer name to search."}
            },
            "required": ["customer_name"],
        },
    },
}

_REFUND_ORDER_DEF = {
    "type": "function",
    "function": {
        "name": "refund_order",
        "description": "Process a refund for a delivered order. Only works on delivered orders.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "The UUID of the order to refund."}
            },
            "required": ["order_id"],
        },
    },
}

_CANCEL_ORDER_DEF = {
    "type": "function",
    "function": {
        "name": "cancel_order",
        "description": "Cancel a pending order. Only works on pending orders.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "The UUID of the order to cancel."}
            },
            "required": ["order_id"],
        },
    },
}

_REORDER_DEF = {
    "type": "function",
    "function": {
        "name": "reorder",
        "description": "Create a new order copying the product and amount from a previous order.",
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "The UUID of the original order to reorder."}
            },
            "required": ["order_id"],
        },
    },
}

# ── Per-agent tool subsets ────────────────────────────────────────────────────

LOOKUP_TOOL_DEFS  = [_LOOKUP_ORDER_DEF, _LIST_CUSTOMER_ORDERS_DEF]
REFUND_TOOL_DEFS  = [_LOOKUP_ORDER_DEF, _REFUND_ORDER_DEF]
CANCEL_TOOL_DEFS  = [_LOOKUP_ORDER_DEF, _CANCEL_ORDER_DEF]
REORDER_TOOL_DEFS = [_LOOKUP_ORDER_DEF, _REORDER_DEF]

# ── Implementations ───────────────────────────────────────────────────────────

def lookup_order(order_id: str) -> dict:
    with db_cursor() as cur:
        with newrelic.agent.DatastoreTrace('SQLite', 'orders', 'select'):
            cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,))
        row = cur.fetchone()
    if not row:
        return {"error": f"Order {order_id} not found."}
    return dict(row)


def list_customer_orders(customer_name: str) -> dict:
    with db_cursor() as cur:
        with newrelic.agent.DatastoreTrace('SQLite', 'orders', 'select'):
            cur.execute(
                "SELECT * FROM orders WHERE customer LIKE ? ORDER BY created_at DESC LIMIT 10",
                (f"%{customer_name}%",),
            )
        rows = cur.fetchall()
    if not rows:
        return {"error": f"No orders found for customer '{customer_name}'."}
    return {"orders": [dict(r) for r in rows], "count": len(rows)}


def refund_order(order_id: str) -> dict:
    order = lookup_order(order_id)
    if "error" in order:
        return order
    if order["status"] != "delivered":
        return {"error": f"Cannot refund order with status '{order['status']}'. Only delivered orders can be refunded."}
    with db_cursor() as cur:
        with newrelic.agent.DatastoreTrace('SQLite', 'orders', 'update'):
            cur.execute("UPDATE orders SET status = 'refunded' WHERE order_id = ?", (order_id,))
    return {"success": True, "order_id": order_id, "message": f"Refund processed for order {order_id}. Amount ${order['amount']:.2f} will be returned."}


def cancel_order(order_id: str) -> dict:
    order = lookup_order(order_id)
    if "error" in order:
        return order
    if order["status"] != "pending":
        return {"error": f"Cannot cancel order with status '{order['status']}'. Only pending orders can be cancelled."}
    with db_cursor() as cur:
        with newrelic.agent.DatastoreTrace('SQLite', 'orders', 'update'):
            cur.execute("UPDATE orders SET status = 'cancelled' WHERE order_id = ?", (order_id,))
    return {"success": True, "order_id": order_id, "message": f"Order {order_id} has been cancelled."}


def reorder(order_id: str) -> dict:
    order = lookup_order(order_id)
    if "error" in order:
        return order
    new_order_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    with db_cursor() as cur:
        with newrelic.agent.DatastoreTrace('SQLite', 'orders', 'insert'):
            cur.execute(
                "INSERT INTO orders (order_id, customer, product, amount, status, created_at) VALUES (?,?,?,?,?,?)",
                (new_order_id, order["customer"], order["product"], order["amount"], "pending", now),
            )
    return {
        "success": True,
        "new_order_id": new_order_id,
        "message": f"New order created: {new_order_id} for {order['product']} (${order['amount']:.2f}).",
    }


# ── Handler maps (tool name → function) ──────────────────────────────────────

LOOKUP_HANDLERS = {
    "lookup_order": lookup_order,
    "list_customer_orders": list_customer_orders,
}

REFUND_HANDLERS = {
    "lookup_order": lookup_order,
    "refund_order": refund_order,
}

CANCEL_HANDLERS = {
    "lookup_order": lookup_order,
    "cancel_order": cancel_order,
}

REORDER_HANDLERS = {
    "lookup_order": lookup_order,
    "reorder": reorder,
}

# Kept for any code that still imports the old names
TOOL_DEFINITIONS = REFUND_TOOL_DEFS + CANCEL_TOOL_DEFS + REORDER_TOOL_DEFS
TOOL_HANDLERS = {**LOOKUP_HANDLERS, **REFUND_HANDLERS, **CANCEL_HANDLERS, **REORDER_HANDLERS}
