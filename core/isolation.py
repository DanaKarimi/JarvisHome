import re
from pathlib import Path
from typing import Union
from config.settings import settings
from core.logger import jarvis_logger


class UserWorkspace:
    """
    Strict per-user file sandbox under workspaces/<user_id>/ with path-traversal protection
    using Path.resolve() so User A can NEVER read/write outside their own folder.
    """

    VALID_USER_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")

    def __init__(self, user_id: Union[int, str], base_workspaces_dir: Path | None = None):
        user_id_str = str(user_id).strip()
        if not user_id_str or not self.VALID_USER_ID_PATTERN.match(user_id_str):
            raise ValueError(f"Invalid user_id for workspace sandbox: {user_id!r}")

        self.user_id = user_id_str
        root_base = (base_workspaces_dir or settings.WORKSPACES_DIR).resolve()
        self.root = (root_base / self.user_id).resolve()

        # Verify self.root is directly inside root_base
        if not self.root.is_relative_to(root_base) or self.root == root_base:
            raise PermissionError("Workspace root escape detected during initialization.")

        self.root.mkdir(parents=True, exist_ok=True)

    def resolve_path(self, relative_path: Union[str, Path]) -> Path:
        """
        Resolves a user-supplied path inside the user's sandbox and verifies it does not
        escape the user's root directory via '..' or symlinks.
        Raises PermissionError if outside the user's workspace.
        """
        rel_str = str(relative_path)
        candidate = (self.root / rel_str).resolve()

        if not candidate.is_relative_to(self.root):
            jarvis_logger.bind(user_id=self.user_id, attempted_path=rel_str).warning(
                "Blocked path traversal attempt outside user sandbox"
            )
            raise PermissionError(
                f"Access denied: Path '{relative_path}' resolves outside workspace for user '{self.user_id}'."
            )
        return candidate

    def write_text(self, relative_path: Union[str, Path], content: str, encoding: str = "utf-8") -> Path:
        target = self.resolve_path(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding=encoding)
        jarvis_logger.bind(user_id=self.user_id, file=str(relative_path)).info("User wrote file in sandbox")
        return target

    def read_text(self, relative_path: Union[str, Path], encoding: str = "utf-8") -> str:
        target = self.resolve_path(relative_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File '{relative_path}' not found in workspace for user '{self.user_id}'.")
        return target.read_text(encoding=encoding)

    def write_bytes(self, relative_path: Union[str, Path], data: bytes) -> Path:
        target = self.resolve_path(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def read_bytes(self, relative_path: Union[str, Path]) -> bytes:
        target = self.resolve_path(relative_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File '{relative_path}' not found in workspace for user '{self.user_id}'.")
        return target.read_bytes()

    def list_files(self, relative_dir: Union[str, Path] = ".") -> list[str]:
        target_dir = self.resolve_path(relative_dir)
        if not target_dir.exists():
            return []
        return [
            str(p.relative_to(self.root))
            for p in target_dir.rglob("*")
            if p.is_file() and p.resolve().is_relative_to(self.root)
        ]

    def delete_file(self, relative_path: Union[str, Path]) -> bool:
        target = self.resolve_path(relative_path)
        if target.exists() and target.is_file():
            target.unlink()
            return True
        return False
