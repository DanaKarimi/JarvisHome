import subprocess
import sys
from typing import Any
from core.guardrails import SafetyLevel
from core.isolation import UserWorkspace
from core.logger import jarvis_logger
from tools.base import BaseTool


class ScriptRunnerTool(BaseTool):
    """
    GREEN tool (inside user workspace): Executes Python code snippets in a subprocess
    inside the user's isolated workspace with timeout protection and returns (success, stdout, stderr).
    """

    name = "script_runner"
    description = "Executes Python code inside the user's isolated workspace sandbox with timeout protection."
    safety_level = SafetyLevel.GREEN

    def run_code(
        self,
        user_id: int,
        code: str,
        filename: str = "_temp_runner.py",
        timeout_seconds: int = 10,
    ) -> tuple[bool, str, str]:
        ws = UserWorkspace(user_id=user_id)
        script_path = ws.write_text(filename, code)

        try:
            proc = subprocess.run(
                [sys.executable, str(script_path)],
                cwd=str(ws.root),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            success = proc.returncode == 0
            jarvis_logger.bind(
                user_id=user_id,
                filename=filename,
                returncode=proc.returncode,
                success=success,
            ).info("Executed Python script via ScriptRunnerTool")
            return success, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            err_msg = f"TimeoutError: Script execution exceeded {timeout_seconds} seconds."
            jarvis_logger.bind(user_id=user_id, filename=filename).warning(err_msg)
            stdout_str = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            return False, stdout_str, err_msg

    def execute(self, user_id: int, **kwargs: Any) -> tuple[bool, str, str]:
        code = kwargs.get("code")
        if not code:
            raise ValueError("'code' argument is required for script_runner")
        filename = kwargs.get("filename", "_temp_runner.py")
        timeout_seconds = int(kwargs.get("timeout_seconds", 10))
        return self.run_code(
            user_id=user_id,
            code=code,
            filename=filename,
            timeout_seconds=timeout_seconds,
        )
