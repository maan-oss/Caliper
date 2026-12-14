"""Client for the Caliper OpenEnv environment.

    from caliper_env import CaliperEnv, CaliperAction
    with CaliperEnv(base_url="http://localhost:8000") as env:
        r = env.reset(family="remittance", task_seed=2)
        print(r.observation.prompt)
        r = env.step(CaliperAction(tool="get_policy_handbook"))
        ...
        r = env.step(CaliperAction(tool="finish", arguments={"summary": "done"}))
        print(r.reward)  # 1.0 or 0.0
"""
from typing import Dict

from openenv.core import EnvClient
from openenv.core.client_types import StepResult
from openenv.core.env_server.types import State

from .models import CaliperAction, CaliperObservation


class CaliperEnv(EnvClient[CaliperAction, CaliperObservation, State]):
    def _step_payload(self, action: CaliperAction) -> Dict:
        return {"tool": action.tool, "arguments": action.arguments}

    def _parse_result(self, payload: Dict) -> StepResult[CaliperObservation]:
        o = payload.get("observation", {})
        obs = CaliperObservation(result=o.get("result", ""), prompt=o.get("prompt", ""),
                                  system_prompt=o.get("system_prompt", ""), tools=o.get("tools", []),
                                  task_id=o.get("task_id", ""), step=o.get("step", 0),
                                  done=payload.get("done", False), reward=payload.get("reward"),
                                  metadata=o.get("metadata", {}))
        return StepResult(observation=obs, reward=payload.get("reward"), done=payload.get("done", False))

    def _parse_state(self, payload: Dict) -> State:
        return State(**{k: v for k, v in payload.items() if k in ("episode_id", "step_count")})
