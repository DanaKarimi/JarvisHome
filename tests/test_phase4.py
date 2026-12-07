from datetime import datetime, timedelta, timezone
import pytest
from family.handshake import AgentHandshakeManager
from family.shared_board import SharedFamilyBoard
from memory.memory_manager import MemoryManager
from proactive.governor import AntiSpamGovernor
from proactive.heartbeat import CognitiveHeartbeat
from tools.registry import ToolRegistry


@pytest.fixture(scope="module")
def memory_manager() -> MemoryManager:
    mm = MemoryManager()
    mm.initialize()
    with mm.db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM family_board_items;")
            cur.execute("DELETE FROM users WHERE username IN ('p4_user_a', 'p4_user_b', 'p4_user_c');")
    return mm


@pytest.fixture(scope="module")
def test_users(memory_manager: MemoryManager) -> tuple[dict, dict, dict]:
    user_a = memory_manager.create_user(
        username="p4_user_a",
        display_name="Dana (Lead Engineer)",
        persona={
            "tone": "casual, energetic, fast-paced",
            "style": "short punchy updates",
            "motivation_rules": ["Keep momentum high"],
        },
    )
    user_b = memory_manager.create_user(
        username="p4_user_b",
        display_name="Parent (Family Anchor)",
        persona={
            "tone": "polite, calm, warm and respectful",
            "style": "clear reassuring sentences",
            "motivation_rules": ["Maintain peaceful household harmony"],
        },
    )
    user_c = memory_manager.create_user(
        username="p4_user_c",
        display_name="Charlie (Sibling)",
        persona={
            "tone": "humorous, concise",
            "style": "direct one-liners",
            "motivation_rules": ["Stay organized"],
        },
    )
    return user_a, user_b, user_c


def test_a_shared_family_board_and_auto_discovery(
    memory_manager: MemoryManager, test_users: tuple[dict, dict, dict]
):
    """
    a) Shared Family Board & Auto-Discovery:
    `family_board_tool` and `handshake_tool` are auto-discovered by `ToolRegistry`;
    both `user_a` and `user_b` can add/read/complete shared shopping items and events.
    """
    user_a, user_b, _ = test_users
    registry = ToolRegistry(auto_discover=True)
    tool_names = {t["name"] for t in registry.list_tools()}

    assert "family_board_tool" in tool_names
    assert "handshake_tool" in tool_names

    # user_a adds a shared shopping item
    shop_res = registry.execute(
        "family_board_tool",
        user_id=user_a["id"],
        action="add",
        item_type="shopping",
        title="Buy fresh sourdough bread and olive oil",
        details={"quantity": 2, "store": "Local Bakery"},
    )
    assert shop_res["status"] == "success"
    item_id = shop_res["item"]["id"]

    # user_b lists active shopping items and sees user_a's shared item
    list_res_b = registry.execute(
        "family_board_tool",
        user_id=user_b["id"],
        action="list",
        item_type="shopping",
        status="active",
    )
    assert len(list_res_b["items"]) == 1
    assert list_res_b["items"][0]["id"] == item_id
    assert list_res_b["items"][0]["title"] == "Buy fresh sourdough bread and olive oil"

    # user_b completes the shared shopping item
    complete_res = registry.execute(
        "family_board_tool",
        user_id=user_b["id"],
        action="complete",
        item_id=item_id,
    )
    assert complete_res["item"]["status"] == "completed"

    # Active shopping list is now empty
    active_after = registry.execute(
        "family_board_tool",
        user_id=user_a["id"],
        action="list",
        item_type="shopping",
        status="active",
    )
    assert active_after["items"] == []


def test_b_morning_briefing_shared_event_awareness_and_private_isolation(
    memory_manager: MemoryManager, test_users: tuple[dict, dict, dict]
):
    """
    b) Morning Briefing Shared-Event Awareness + Private Isolation:
    Add a shared event ("Guests for dinner at 20:00") to SharedFamilyBoard,
    plus separate private tasks for `user_a` and `user_b`.
    Trigger `morning_wakeup` for both -> verify BOTH briefings mention the shared event,
    while `user_a`'s private task never appears in `user_b`'s briefing (and vice versa).
    """
    user_a, user_b, _ = test_users
    board = SharedFamilyBoard(db_manager=memory_manager.db)
    now = datetime.now(timezone.utc)

    # 1. Shared family event
    board.add_item(
        user_id=user_b["id"],
        item_type="event",
        title="Guests for dinner at 20:00",
        details={"headcount": 6},
        event_at=now + timedelta(hours=10),
    )

    # 2. Strictly private tasks for user_a and user_b
    memory_manager.add_task(
        user_id=user_a["id"],
        title="PRIVATE_A: Deploy Kubernetes GPU cluster",
        priority=1,
    )
    memory_manager.add_task(
        user_id=user_b["id"],
        title="PRIVATE_B: Review annual dental insurance renewal",
        priority=1,
    )

    heartbeat = CognitiveHeartbeat(memory_manager=memory_manager)
    brief_a = heartbeat.handle_event(user_id=user_a["id"], event_type="morning_wakeup", now=now)
    brief_b = heartbeat.handle_event(user_id=user_b["id"], event_type="morning_wakeup", now=now)

    msg_a = brief_a["message"]["content"]
    msg_b = brief_b["message"]["content"]

    # Both briefings mention the shared family event
    assert "Guests for dinner at 20:00" in msg_a
    assert "Guests for dinner at 20:00" in msg_b

    # Each briefing contains ONLY its owner's private task and persona
    assert "PRIVATE_A: Deploy Kubernetes GPU cluster" in msg_a
    assert "PRIVATE_B: Review annual dental insurance renewal" not in msg_a
    assert "casual, energetic, fast-paced" in msg_a

    assert "PRIVATE_B: Review annual dental insurance renewal" in msg_b
    assert "PRIVATE_A: Deploy Kubernetes GPU cluster" not in msg_b
    assert "polite, calm, warm and respectful" in msg_b


def test_c_end_to_end_agent_handshake_persona_and_dnd_respect(
    memory_manager: MemoryManager, test_users: tuple[dict, dict, dict]
):
    """
    c) End-to-End Agent Handshake + Persona & DND Respect:
    - `user_a` initiates a handshake asking `user_b` about dinner plans while `user_b` has DND enabled
      -> verify delivery is `queued` and phrased in `user_b`'s persona.
    - Disable DND and flush, then `user_b` responds
      -> verify `user_a` receives ONLY the explicit answer in `user_a`'s persona and
         zero private memories/tasks of `user_b` are leaked.
    """
    user_a, user_b, _ = test_users
    governor = AntiSpamGovernor(db_manager=memory_manager.db)
    registry = ToolRegistry(auto_discover=True)

    # Seed a top-secret private memory for user_b to ensure handshake never leaks it
    memory_manager.add_semantic_memory(
        user_id=user_b["id"],
        content="SECRET_B_VAULT: Anniversary surprise watch hidden in top closet drawer",
        category="private_secret",
        importance_score=0.99,
    )

    # Enable DND on user_b before user_a initiates handshake
    governor.set_dnd(user_id=user_b["id"], enabled=True, max_proactive_per_hour=10)

    init_res = registry.execute(
        "handshake_tool",
        user_id=user_a["id"],
        action="initiate",
        to_user_id=user_b["id"],
        intent="dinner_eta_check",
        message="Are we eating at 20:00 when the guests arrive, and should I pick up dessert?",
    )
    assert init_res["status"] == "success"
    handshake = init_res["handshake"]
    delivery = init_res["delivery"]

    # Because user_b has DND active, the notification is queued (not delivered)
    assert delivery["status"] == "queued"
    assert handshake["status"] == "pending"

    # Verify prompt was phrased in user_b's persona ("polite, calm, warm and respectful")
    assert "polite, calm, warm and respectful" in handshake["delivered_prompt"]
    assert "Parent (Family Anchor)" in handshake["delivered_prompt"]
    assert "Dana (Lead Engineer)" in handshake["delivered_prompt"]

    # Disable DND on user_b and flush queued messages
    governor.set_dnd(user_id=user_b["id"], enabled=False, max_proactive_per_hour=10)
    flushed = governor.flush_queued_messages(user_id=user_b["id"])
    assert any(m["id"] == delivery["id"] and m["status"] == "delivered" for m in flushed)

    # user_b responds via handshake_tool
    reply_res = registry.execute(
        "handshake_tool",
        user_id=user_b["id"],
        action="respond",
        handshake_id=handshake["id"],
        reply_text="Yes, dinner is at 20:00 sharp. Please grab a pistachio cake on your way home!",
    )
    assert reply_res["status"] == "success"
    assert reply_res["handshake"]["status"] == "answered"
    assert reply_res["reply_delivery"]["status"] == "delivered"

    # Verify reply delivered to user_a is formatted in user_a's persona ("casual, energetic, fast-paced")
    formatted_reply = reply_res["formatted_reply"]
    assert "casual, energetic, fast-paced" in formatted_reply
    assert "Dana (Lead Engineer)" in formatted_reply
    assert "pistachio cake" in formatted_reply

    # Verify ZERO private memories or private tasks of user_b leaked into the reply or trace
    assert "SECRET_B_VAULT" not in formatted_reply
    assert "PRIVATE_B" not in formatted_reply


def test_d_authorization_and_third_party_isolation(
    memory_manager: MemoryManager, test_users: tuple[dict, dict, dict]
):
    """
    d) Authorization & Third-Party Isolation:
    - Verify a third user (`user_c`) or `user_a` trying to answer `user_b`'s handshake raises `PermissionError`.
    - Verify `get_handshakes_for_user(user_c)` returns zero handshakes from `user_a`/`user_b`.
    """
    user_a, user_b, user_c = test_users
    handshake_mgr = AgentHandshakeManager(db_manager=memory_manager.db)

    # Create a fresh handshake from user_a to user_b
    created = handshake_mgr.initiate_handshake(
        from_user_id=user_a["id"],
        to_user_id=user_b["id"],
        intent="weekend_trip_query",
        message="Are you free Saturday morning for a hike?",
    )
    hs_id = created["handshake"]["id"]

    # 1. Third-party user_c attempts to answer user_b's handshake -> PermissionError
    with pytest.raises(PermissionError):
        handshake_mgr.respond_to_handshake(
            handshake_id=hs_id,
            responder_user_id=user_c["id"],
            reply_text="Spoofed answer from Charlie",
        )

    # 2. Sender user_a attempts to answer their own outgoing handshake -> PermissionError
    with pytest.raises(PermissionError):
        handshake_mgr.respond_to_handshake(
            handshake_id=hs_id,
            responder_user_id=user_a["id"],
            reply_text="Self-answering attempt",
        )

    # 3. Third-party isolation: user_c sees zero handshakes between user_a and user_b
    c_handshakes = handshake_mgr.get_handshakes_for_user(user_id=user_c["id"])
    assert c_handshakes == []

    # Both user_a and user_b see their own handshakes
    a_handshakes = handshake_mgr.get_handshakes_for_user(user_id=user_a["id"])
    b_handshakes = handshake_mgr.get_handshakes_for_user(user_id=user_b["id"])
    assert len(a_handshakes) >= 2
    assert len(b_handshakes) >= 2
