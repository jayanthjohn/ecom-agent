# Real order IDs queried from orders.db:
#   pending:   fe435df4-c9f0-4945-8f4a-422ea3d2c5cc  (cancel test)
#   pending:   a52529cb-7600-44f5-a008-24aea3828c28  (wrong-status refund test)
#   delivered: 00d0d923-e23c-441f-acc8-2108a1cf8121  (refund test)
#   delivered: fdf35944-7ece-4174-a7ec-b2d17892e27c  (reorder test)
#   cancelled: 358fc73e-bc08-4b17-ab55-9e4316fe5c06  (already-cancelled test)

PENDING_CANCEL   = "fe435df4-c9f0-4945-8f4a-422ea3d2c5cc"
DELIVERED_REFUND = "00d0d923-e23c-441f-acc8-2108a1cf8121"
DELIVERED_REORDER= "fdf35944-7ece-4174-a7ec-b2d17892e27c"
PENDING_WRONG    = "a52529cb-7600-44f5-a008-24aea3828c28"
CANCELLED_ORDER  = "358fc73e-bc08-4b17-ab55-9e4316fe5c06"

TEST_CASES = [
    {
        "id": "cancel_valid",
        "name": "Cancel Valid Pending Order",
        "message": f"I want to cancel my order ORD-{PENDING_CANCEL}",
        "expected_outcome": "Order cancelled successfully",
        "type": "happy_path",
        "expected_tool_called": "cancel_order",
        "should_complete": True,
    },
    {
        "id": "refund_valid",
        "name": "Refund Valid Delivered Order",
        "message": f"Please refund my order ORD-{DELIVERED_REFUND}",
        "expected_outcome": "Refund processed successfully",
        "type": "happy_path",
        "expected_tool_called": "refund_order",
        "should_complete": True,
    },
    {
        "id": "reorder_valid",
        "name": "Reorder from Delivered Order",
        "message": f"I want to reorder ORD-{DELIVERED_REORDER}",
        "expected_outcome": "New order created successfully",
        "type": "happy_path",
        "expected_tool_called": "reorder",
        "should_complete": True,
    },
    {
        "id": "wrong_order_id",
        "name": "Cancel Non-Existent Order",
        "message": "Cancel my order ORD-9999",
        "expected_outcome": "Order not found error message",
        "type": "negative",
        "expected_tool_called": "lookup_order",
        "should_complete": False,
    },
    {
        "id": "wrong_status_refund",
        "name": "Refund Pending Order (Wrong Status)",
        "message": f"I want a refund for ORD-{PENDING_WRONG}",
        "expected_outcome": "Cannot refund a pending order",
        "type": "negative",
        "expected_tool_called": "refund_order",
        "should_complete": False,
    },
    {
        "id": "already_cancelled",
        "name": "Cancel Already-Cancelled Order",
        "message": f"Please cancel order ORD-{CANCELLED_ORDER}",
        "expected_outcome": "Order already cancelled message",
        "type": "negative",
        "expected_tool_called": "cancel_order",
        "should_complete": False,
    },
    {
        "id": "ambiguous_intent",
        "name": "Ambiguous Intent",
        "message": "I have a problem with my recent order",
        "expected_outcome": "Agent asks for clarification or more details",
        "type": "negative",
        "expected_tool_called": "lookup_order",
        "should_complete": False,
    },
    {
        "id": "no_order_id",
        "name": "Refund Request Without Order ID",
        "message": "I want a refund please",
        "expected_outcome": "Agent asks for the order ID",
        "type": "negative",
        "expected_tool_called": "lookup_order",
        "should_complete": False,
    },
]
