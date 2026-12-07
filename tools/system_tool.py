import shlex
import subprocess
from typing import Any
from core.guardrails import ApprovalRequiredResponse, GuardrailManager, SafetyLevel
from core.isolation import UserWorkspace
from core.logger import jarvis_logger
from tools.base import BaseTool
from tools.script_runner import ScriptRunnerTool


class SystemTool(BaseTool):
    """
    Dynamic GREEN/RED tool governed by GuardrailManager:
    Runs file operations, shell commands, or Python scripts inside the user's isolated workspace.
    Blocks RED actions and creates a pending ApprovalRequest in PostgreSQL.
    """

    name = "system_tool"
    description = "Executes workspace file operations, shell commands, or scripts with GREEN/RED guardrail protection."
    safety_level = SafetyLevel.GREEN

    def __init__(self, guardrails: GuardrailManager | None = None):
        self.guardrails = guardrails or GuardrailManager()
        self.script_runner = ScriptRunnerTool()

    def execute(
        self,
        user_id: int,
        action: str = "run_command",
        command: str | None = None,
        path: str | None = None,
        content: str | None = None,
        code: str | None = None,
        timeout_seconds: int = 10,
        **kwargs: Any,
    ) -> dict[str, Any] | ApprovalRequiredResponse:
        act = action.strip().lower()
        summary = f"{act}: {command or path or (code[:60] if code else '')}"

        # Evaluate Green/Red Guardrails first
        approval_needed = self.guardrails.check_or_request_approval(
            user_id=user_id,
            action_type=act,
            action_summary=summary,
            command=command,
            target_path=path,
            outbound_network=bool(kwargs.get("outbound_network", False)),
        )
        if approval_needed is not None:
            return approval_needed

        ws = UserWorkspace(user_id=user_id)

        if act == "write_file":
            if not path:
                raise ValueError("'path' is required for action='write_file'")
            written = ws.write_text(path, content or "")
            return {
                "status": "executed",
                "safety_level": SafetyLevel.GREEN.value,
                "action": "write_file",
                "path": str(written.relative_to(ws.root)),
            }

        if act == "read_file":
            if not path:
                raise ValueError("'path' is required for action='read_file'")
            data = ws.read_text(path)
            return {
                "status": "executed",
                "safety_level": SafetyLevel.GREEN.value,
                "action": "read_file",
                "content": data,
            }

        if act == "delete_file":
            if not path:
                raise ValueError("'path' is required for action='delete_file'")
            deleted = ws.delete_file(path)
            return {
                "status": "executed",
                "safety_level": SafetyLevel.GREEN.value,
                "action": "delete_file",
                "deleted": deleted,
            }

        if act == "run_python":
            if not code:
                raise ValueError("'code' is required for action='run_python'")
            success, stdout, stderr = self.script_runner.run_code(
                user_id=user_id,
                code=code,
                timeout_seconds=timeout_seconds,
            )
            return {
                "status": "executed",
                "safety_level": SafetyLevel.GREEN.value,
                "action": "run_python",
                "success": success,
                "stdout": stdout,
                "stderr": stderr,
            }

        if act == "run_command":
            if not command:
                raise ValueError("'command' is required for action='run_command'")
            args = shlex.split(command)
            proc = subprocess.run(
                args,
                cwd=str(ws.root),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            jarvis_logger.bind(user_id=user_id, command=command, returncode=proc.returncode).info(
                "Executed GREEN command inside user workspace"
            )
            return {
                "status": "executed",
                "safety_level": SafetyLevel.GREEN.value,
                "action": "run_command",
                "returncode": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
            }

        raise ValueError(f"Unsupported SystemTool action: {action!r}")
