"""Action / observation types for the Caliper OpenEnv environment."""
from typing import Any, Dict, List

from openenv.core.env_server.types import Action, Observation
from pydantic import Field


class CaliperAction(Action):
    """Call one back-office tool, e.g. {"tool": "get_customer", "arguments": {"customer_id": "C1042"}}.
    Call {"tool": "finish", "arguments": {"summary": "..."}} when the task is complete."""

    tool: str = Field(..., description="Tool name (see `tools` in the reset observation)")
    arguments: Dict[str, Any] = Field(default_factory=dict, description="Tool arguments as a JSON object")


class CaliperObservation(Observation):
    """Reset: the task prompt, system prompt and tool schemas. Step: the tool's JSON result."""

    result: str = Field(default="", description="JSON result of the last tool call (or error)")
    prompt: str = Field(default="", description="The task for the agent (reset only)")
    system_prompt: str = Field(default="", description="Role/context for the agent (reset only)")
    tools: List[Dict[str, Any]] = Field(default_factory=list, description="OpenAI-style tool schemas (reset only)")
    task_id: str = Field(default="", description="Task identifier")
    step: int = Field(default=0, description="Tool calls made so far")
