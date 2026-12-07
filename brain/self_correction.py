from typing import Any, Callable
from core.logger import jarvis_logger
from tools.script_runner import ScriptRunnerTool


def run_with_self_correction(
    user_id: int,
    initial_code: str,
    fixer_fn: Callable[[str, str, int], str],
    max_retries: int = 3,
    timeout_seconds: int = 10,
) -> dict[str, Any]:
    """
    Executes Python code via ScriptRunnerTool.
    If execution fails (non-zero exit code / stderr traceback), feeds `(current_code, stderr, attempt)`
    to `fixer_fn` (which calls the Deep Tier LLM) to patch the code and retries up to `max_retries` times.
    Logs every attempt and returns the final successful output (or structured failure after max_retries).
    """
    runner = ScriptRunnerTool()
    current_code = initial_code
    history: list[dict[str, Any]] = []

    # Initial attempt + up to max_retries fix attempts
    for attempt in range(1, max_retries + 2):
        success, stdout, stderr = runner.run_code(
            user_id=user_id,
            code=current_code,
            filename=f"_self_correct_attempt_{attempt}.py",
            timeout_seconds=timeout_seconds,
        )
        history.append(
            {
                "attempt": attempt,
                "code": current_code,
                "success": success,
                "stdout": stdout,
                "stderr": stderr,
            }
        )
        jarvis_logger.bind(
            user_id=user_id,
            attempt=attempt,
            success=success,
        ).info("Self-correction loop execution attempt finished")

        if success:
            return {
                "success": True,
                "attempts": attempt,
                "final_code": current_code,
                "stdout": stdout,
                "stderr": stderr,
                "history": history,
            }

        if attempt <= max_retries:
            jarvis_logger.bind(user_id=user_id, attempt=attempt, error=stderr.strip()).warning(
                "Script failed; invoking Deep Tier fixer_fn for self-correction"
            )
            current_code = fixer_fn(current_code, stderr, attempt)

    return {
        "success": False,
        "attempts": len(history),
        "final_code": current_code,
        "stdout": history[-1]["stdout"],
        "stderr": history[-1]["stderr"],
        "history": history,
    }
