from pathlib import Path
from typing import Any
from rich.console import Console
from rich.panel import Panel
from adapters.base import BaseAdapter
from core.orchestrator import JarvisOrchestrator, OrchestratorResponse


class CLIAdapter(BaseAdapter):
    """
    Interactive Terminal / CLI Channel Adapter using `rich`.
    Talks directly to `JarvisOrchestrator` with channel="cli".
    """

    channel_name = "cli"

    def __init__(
        self,
        orchestrator: JarvisOrchestrator | None = None,
        console: Console | None = None,
    ):
        super().__init__(orchestrator=orchestrator)
        self.console = console or Console()

    def send_message(
        self,
        user_id: int,
        text: str = "",
        attachments: list[str | Path] | None = None,
        request_voice_reply: bool = False,
    ) -> OrchestratorResponse:
        resp = self.orchestrator.handle_message(
            user_id=user_id,
            text=text,
            attachments=attachments,
            channel=self.channel_name,
            request_voice_reply=request_voice_reply,
        )
        return resp

    def render_response(self, response: OrchestratorResponse) -> str:
        title = f"Jarvis [{response.tier}] (user_id={response.user_id})"
        border_style = "red" if response.requires_approval else "cyan"
        raw_reply = getattr(response, "reply", None) or getattr(response, "text", None)
        body = str(raw_reply or "(No response)")
        if response.requires_approval and response.approval_request:
            req = response.approval_request
            body += f"\n\n[bold yellow]Run '/approve {req.id}' or '/reject {req.id}' to resolve.[/bold yellow]"
        if response.voice_reply_path:
            body += f"\n[dim]Voice Reply Saved: {response.voice_reply_path}[/dim]"

        self.console.print(Panel(body, title=title, border_style=border_style))
        return body

    def handle_and_render(
        self,
        user_id: int,
        text: str = "",
        attachments: list[str | Path] | None = None,
        request_voice_reply: bool = False,
    ) -> dict[str, Any]:
        resp = self.send_message(
            user_id=user_id,
            text=text,
            attachments=attachments,
            request_voice_reply=request_voice_reply,
        )
        rendered = self.render_response(resp)
        return {"response": resp, "rendered": rendered}
