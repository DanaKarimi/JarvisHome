import argparse
import sys
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path when invoked as `python scripts/manage_users.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from rich.console import Console
from rich.table import Table
from memory.memory_manager import MemoryManager


DEFAULT_FINGLISH_RULE = "Always understand Finglish and respond in natural Persian (فارسی)"


def upsert_family_user(
    username: str,
    display_name: str | None = None,
    telegram_id: int | None = None,
    tone: str = "concise, analytical, helpful",
    style: str = "structured bullet points",
    motivation_rules: list[str] | None = None,
    memory_manager: MemoryManager | None = None,
) -> dict[str, Any]:
    """Creates or updates a Jarvis family user and links their optional Telegram ID."""
    mm = memory_manager or MemoryManager()
    mm.initialize()

    existing = mm.get_user_by_username(username)
    existing_persona = (existing.get("persona") or {}) if existing else {}

    base_rules = list(existing_persona.get("rules") or [])
    if DEFAULT_FINGLISH_RULE not in base_rules:
        base_rules.append(DEFAULT_FINGLISH_RULE)

    if motivation_rules is not None:
        for r in motivation_rules:
            if r not in base_rules:
                base_rules.append(r)

    persona = {
        "tone": tone or existing_persona.get("tone", "concise, analytical, helpful"),
        "style": style or existing_persona.get("style", "structured bullet points"),
        "rules": base_rules,
        "motivation_rules": (
            motivation_rules
            if motivation_rules is not None
            else existing_persona.get(
                "motivation_rules",
                ["Focus on high-impact priorities", DEFAULT_FINGLISH_RULE],
            )
        ),
    }
    final_display_name = display_name or (existing["display_name"] if existing else username.capitalize())
    user = mm.create_user(
        username=username.strip(),
        display_name=final_display_name,
        persona=persona,
        telegram_id=telegram_id,
    )
    if telegram_id is not None and user.get("telegram_id") != telegram_id:
        updated = mm.db.set_user_telegram_id(user["id"], telegram_id)
        if updated:
            user = updated
    return user


def render_users_table(users: list[dict[str, Any]], console: Console | None = None) -> None:
    out = console or Console()
    table = Table(title="Jarvis Registered Family Users")
    table.add_column("ID", style="cyan", justify="right")
    table.add_column("Username", style="bold green")
    table.add_column("Display Name", style="white")
    table.add_column("Telegram ID", style="yellow")
    table.add_column("Persona Tone", style="magenta")
    table.add_column("Persona Style", style="blue")

    for u in users:
        persona = u.get("persona") or {}
        table.add_row(
            str(u["id"]),
            u["username"],
            u["display_name"],
            str(u.get("telegram_id") or "-"),
            str(persona.get("tone", "-")),
            str(persona.get("style", "-")),
        )
    out.print(table)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create, update, link Telegram IDs, or list Jarvis family users in PostgreSQL."
    )
    parser.add_argument("--username", type=str, help="Unique username (e.g., dana, mom, dad)")
    parser.add_argument("--name", type=str, help="Display name (e.g., 'Alex Demo')")
    parser.add_argument("--telegram-id", type=int, help="Telegram numeric user/chat ID")
    parser.add_argument("--tone", type=str, default="concise, analytical, helpful", help="Persona tone")
    parser.add_argument("--style", type=str, default="structured bullet points", help="Persona style")
    parser.add_argument(
        "--rule",
        action="append",
        dest="rules",
        help="Motivation rule (can be specified multiple times)",
    )
    parser.add_argument("--list", action="store_true", help="List all registered users")
    args = parser.parse_args(argv)

    mm = MemoryManager()
    mm.initialize()
    console = Console()

    if args.username:
        user = upsert_family_user(
            username=args.username,
            display_name=args.name,
            telegram_id=args.telegram_id,
            tone=args.tone,
            style=args.style,
            motivation_rules=args.rules,
            memory_manager=mm,
        )
        console.print(
            f"[bold green]Saved user '{user['username']}' (id={user['id']}, telegram_id={user.get('telegram_id')})[/bold green]"
        )

    if args.list or not args.username:
        users = mm.list_users()
        render_users_table(users, console=console)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
