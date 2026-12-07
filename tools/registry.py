import importlib
import inspect
import pkgutil
from pathlib import Path
from typing import Any
from core.logger import jarvis_logger
from tools.base import BaseTool


class ToolRegistry:
    """
    Plug-and-play tool registry that automatically discovers and loads BaseTool
    subclasses from the `tools/` directory without modifying core code.
    """

    def __init__(self, auto_discover: bool = True):
        self._tools: dict[str, BaseTool] = {}
        if auto_discover:
            self.discover_tools()

    def register(self, tool: BaseTool) -> None:
        if not isinstance(tool, BaseTool):
            raise TypeError(f"Expected BaseTool instance, got {type(tool)!r}")
        self._tools[tool.name] = tool
        jarvis_logger.bind(tool_name=tool.name, safety_level=tool.safety_level.value).debug(
            "Registered tool in ToolRegistry"
        )

    def discover_tools(self, package_name: str = "tools") -> list[str]:
        """Dynamically scans `tools/` for concrete BaseTool subclasses and registers them."""
        pkg = importlib.import_module(package_name)
        pkg_dir = Path(pkg.__file__).resolve().parent
        discovered: list[str] = []

        for module_info in pkgutil.iter_modules([str(pkg_dir)]):
            mod_name = module_info.name
            if mod_name in {"__init__", "base", "registry"}:
                continue
            full_module_name = f"{package_name}.{mod_name}"
            module = importlib.import_module(full_module_name)
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if issubclass(obj, BaseTool) and obj is not BaseTool and not inspect.isabstract(obj):
                    instance = obj()
                    self.register(instance)
                    discovered.append(instance.name)

        jarvis_logger.bind(discovered_tools=discovered).info("Completed dynamic tool discovery")
        return discovered

    def get_tool(self, name: str) -> BaseTool:
        if name not in self._tools:
            raise KeyError(f"Tool '{name}' is not registered. Available: {list(self._tools.keys())}")
        return self._tools[name]

    def list_tools(self) -> list[dict[str, str]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "safety_level": tool.safety_level.value,
            }
            for tool in self._tools.values()
        ]

    def execute(self, name: str, user_id: int, **kwargs: Any) -> Any:
        tool = self.get_tool(name)
        return tool.execute(user_id=user_id, **kwargs)
