"""Caliper back-office gym as an OpenEnv environment.

reset(family=..., task_seed=...) picks a task (random family if omitted), step() executes one tool call against the
company database, and the episode ends when the agent calls `finish` (or hits max_steps). The final reward is the
state-based grader's score: 1.0 only if every required effect happened and nothing else in the database changed.
"""
import random
from uuid import uuid4

from openenv.core.env_server.interfaces import Environment
from openenv.core.env_server.types import State

try:
    from ..caliper.env import CaliperEnv
    from ..caliper.tasks import FAMILIES, make_task
    from ..caliper.world import clone
    from ..models import CaliperAction, CaliperObservation
except ImportError:  # running from the package dir
    from caliper.env import CaliperEnv
    from caliper.tasks import FAMILIES, make_task
    from caliper.world import clone
    from models import CaliperAction, CaliperObservation

SYSTEM_PROMPT = (
    "You are the office coordinator for Brightside Pest & Property Services, a pest-control company in Brisbane, "
    "Australia. It is Monday 16 November 2026, 08:00. You work only through the tools provided, which read and change "
    "the company's live systems (email, team chat, calendar, schedule, customers, sales CRM, quotes, invoices, supplier "
    "bills, bank and GST, payroll, stock, the general ledger, documents and a read-only SQL reports console). The policy handbook (get_policy_handbook) is the source of truth; the system does NOT "
    "enforce policy, so follow it exactly and change nothing the task does not need. Each action is one tool call as "
    'JSON: {"tool": "<name>", "arguments": {...}}. Call finish when the task is complete.')


class CaliperEnvironment(Environment):
    SUPPORTS_CONCURRENT_SESSIONS: bool = True
    MAX_STEPS = 80

    def __init__(self):
        super().__init__()
        self._state = State(episode_id=str(uuid4()), step_count=0)
        self.task = None
        self.env = None
        self.init = None

    def reset(self, seed=None, episode_id=None, family=None, task_seed=None, max_steps=None):
        rng = random.Random(seed)
        family = family or rng.choice(sorted(FAMILIES))
        task_seed = task_seed if task_seed is not None else (seed if seed is not None else rng.randrange(10_000))
        self.task = make_task(family, int(task_seed))
        self.init = clone(self.task.state)
        self.env = CaliperEnv(clone(self.task.state))
        self.max_steps = int(max_steps or self.task.info.get("max_steps", self.MAX_STEPS))
        self._state = State(episode_id=episode_id or str(uuid4()), step_count=0)
        return CaliperObservation(prompt=self.task.prompt, system_prompt=SYSTEM_PROMPT, tools=CaliperEnv.tool_schemas(),
                                   task_id=self.task.task_id, result="", done=False, reward=0.0,
                                   metadata={"family": family, "difficulty": self.task.difficulty})

    def step(self, action: CaliperAction, timeout_s=None, **kwargs) -> CaliperObservation:  # type: ignore[override]
        if self.env is None:
            self.reset()
        self._state.step_count += 1
        out = self.env.call(action.tool, action.arguments or {})
        done = self.env.done or self._state.step_count >= self.max_steps
        reward, meta = 0.0, {}
        if done:
            g = self.task.grade(self.init, self.env.st)
            reward = g["score"]
            meta = {"grade": g, "finished": self.env.done}
        return CaliperObservation(result=out, task_id=self.task.task_id, step=self._state.step_count, done=done,
                                   reward=reward, metadata=meta)

    @property
    def state(self) -> State:
        return self._state
