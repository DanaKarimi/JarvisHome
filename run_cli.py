from rich.console import Console
from rich.prompt import Prompt
from adapters.cli_adapter import CLIAdapter
from core.orchestrator import JarvisOrchestrator


def main() -> None:
    console = Console()
    orchestrator = JarvisOrchestrator()
    orchestrator.memory.initialize()
    adapter = CLIAdapter(orchestrator=orchestrator, console=console)

    console.print("[bold cyan]=== Jarvis Autonomous Agent OS (CLI Adapter) ===[/bold cyan]")
    username = Prompt.ask("Enter username", default="dana")
    user = orchestrator.memory.get_user_by_username(username)
    if not user:
        user = orchestrator.memory.create_user(
            username=username,
            display_name=username.capitalize(),
            persona={
                "tone": "concise, analytical, helpful",
                "style": "structured",
                "rules": ["Always understand Finglish and respond in natural Persian (فارسی)"],
            },
        )
    console.print(f"[green]Active session for {user['display_name']} (user_id={user['id']})[/green]")
    console.print("[dim]Commands: /tasks, /board, /trace, /dnd on|off, /approvals, /approve <id>, /reject <id>, exit[/dim]\n")

    while True:
        try:
            text = Prompt.ask(f"[bold green]{user['username']}[/bold green]")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[yellow]Exiting Jarvis CLI.[/yellow]")
            break
        if text.strip().lower() in {"exit", "quit"}:
            break
        if not text.strip():
            continue
        adapter.handle_and_render(user_id=user["id"], text=text)


if __name__ == "__main__":
    main()
