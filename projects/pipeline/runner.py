"""Step definitions and the loop that runs them.

Each step declares its outputs and its inputs; the runner owns skipping,
timing, status recording, background execution and failure attribution, so
the step functions only do their actual work.

A step is skipped only when its outputs are valid AND .pipeline-state.json
records that it finished from the same inputs (see state.py). Once a step
really runs, every later step that depends on it runs too.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from video_editing.utils import print_info, print_success, print_warning

from projects.pipeline.common import PipelineError, is_valid_file
from projects.pipeline.context import Outputs, PipelineContext
from projects.pipeline.state import describe_changes


@dataclass(frozen=True)
class Decision:
    """Whether a step runs, and why (shown in the overview and when the step starts)."""

    skip: bool
    reason: str = ""
    # Skipped because its outputs are already up to date (rather than e.g. --skip-review).
    complete: bool = False
    # Skipped by adopting the output of a run from before .pipeline-state.json existed.
    adopt: bool = False

    @classmethod
    def run(cls, reason: str = "") -> "Decision":
        return cls(False, reason)

    @classmethod
    def skipped(cls, reason: str) -> "Decision":
        return cls(True, reason)

    @classmethod
    def up_to_date(cls, reason: str, adopt: bool = False) -> "Decision":
        return cls(True, reason, complete=True, adopt=adopt)


@dataclass(frozen=True)
class Step:
    index: int
    key: str  # stable id in .pipeline-state.json
    name: str  # short name for summary.md and the timing table
    title: str  # banner title
    description: str  # line in the pre-run overview
    run: Callable[[PipelineContext], None]
    # Files the step makes; all must be valid for it to be skipped.
    outputs: Callable[[Outputs], tuple] = lambda outputs: ()
    # What the step is made from, besides earlier steps' outputs (a JSON-able dict).
    inputs: Callable[[PipelineContext], dict] = lambda ctx: {}
    # Checked first. Returns a Decision, or None to apply the default rule.
    skip_check: Callable[[PipelineContext, str | None], Decision | None] | None = None
    # For a project processed before .pipeline-state.json existed: whether the existing
    # outputs are provably complete and may be adopted. None never adopts them.
    legacy_complete: Callable[[PipelineContext], bool] | None = None
    # Called when the step is skipped at its turn (e.g. to reload an earlier run's results).
    on_skip: Callable[[PipelineContext], None] | None = None
    # Whether running this step forces later steps to re-run.
    invalidates_downstream: bool = True
    # The earlier steps whose re-run makes this one re-run. None means any of them.
    # (Metadata only depends on the speech cut, not on the music or the encoder.)
    affected_by: tuple[int, ...] | None = None
    # Run on a worker thread so its (network) latency overlaps later steps.
    background: bool = False
    # Background steps that must have finished before this step starts.
    waits_for: tuple[int, ...] = ()

    def decide(self, ctx: PipelineContext, force_reason: str | None) -> Decision:
        """Decide whether to run. Pure: probes files and reads the state, never writes."""
        if self.skip_check is not None:
            decision = self.skip_check(ctx, force_reason)
            if decision is not None:
                return decision
        if force_reason:
            return Decision.run(force_reason)
        paths = self.outputs(ctx.outputs)
        for path in paths:
            if not is_valid_file(path):
                return Decision.run(f"{path.name} is missing or incomplete")
        done = f"already complete -> {paths[0].name}" if paths else "already done for these inputs"
        record = ctx.state.get(self.key)
        if record is None:
            if ctx.state.legacy and self.legacy_complete is not None and self.legacy_complete(ctx):
                return Decision.up_to_date(f"{done} (from an earlier run)", adopt=True)
            return Decision.run("no record of it finishing (first run, or an interrupted one)")
        changed = describe_changes(record.get("inputs") or {}, self.inputs(ctx))
        if changed:
            return Decision.run(f"{changed} changed since the last run")
        return Decision.up_to_date(done)


def cascade_reason(step: Step, force_reason: str | None, reruns: list[tuple[int, str]]) -> str | None:
    """Why ``step`` must re-run because of -f or an earlier step re-running, or None."""
    if force_reason:
        return force_reason
    for index, reason in reruns:
        if step.affected_by is None or index in step.affected_by:
            return reason
    return None


def plan_steps(steps: list[Step], ctx: PipelineContext) -> dict[int, Decision]:
    """Predict each step's decision before anything runs."""
    reruns: list[tuple[int, str]] = []
    plan = {}
    for step in steps:
        plan[step.index] = step.decide(ctx, cascade_reason(step, ctx.force_reason, reruns))
        if not plan[step.index].skip and step.invalidates_downstream:
            reruns.append((step.index, f"Step {step.index} ({step.name}) will re-run"))
    return plan


class BackgroundTask:
    """Run one step on a worker thread, remembering its error and run time.

    ``elapsed`` covers only the work inside the thread: spawn-to-join wall time
    would also absorb the steps it overlapped.
    """

    def __init__(self, step: Step, ctx: PipelineContext) -> None:
        self.step = step
        self.elapsed = 0.0
        self.error: BaseException | None = None
        self.joined = False
        self._thread = threading.Thread(name=f"step{step.index}", target=self._run, args=(ctx,))

    def start(self) -> None:
        self._thread.start()

    def join(self) -> None:
        if self._thread.is_alive():
            print_info(f"Waiting for background Step {self.step.index} ({self.step.name}) to finish...")
        self._thread.join()
        self.joined = True

    def _run(self, ctx: PipelineContext) -> None:
        start = time.perf_counter()
        try:
            self.step.run(ctx)
        except BaseException as exc:
            self.error = exc
        finally:
            self.elapsed = time.perf_counter() - start


def _attribute(step: Step, exc: PipelineError) -> PipelineError:
    """Prefix a PipelineError with the step it came from."""
    return PipelineError(f"Step {step.index} ({step.name}) failed: {exc}", exc.exit_code)


class PipelineRunner:
    def __init__(self, steps: list[Step], ctx: PipelineContext) -> None:
        self.steps = steps
        self.ctx = ctx
        self.tasks: dict[int, BackgroundTask] = {}
        # (step index, reason) for each invalidating step that has re-run so far
        self.reruns: list[tuple[int, str]] = []
        # (step, start time) of the foreground step currently running.
        self._in_flight: tuple[Step, float] | None = None

    def run(self) -> None:
        try:
            for step in self.steps:
                for index in step.waits_for:
                    self._join(index)
                self._run_step(step)
            for index in list(self.tasks):
                self._join(index)
        except BaseException:
            self._record_abort()
            raise

    def _record(self, step: Step, status: str, duration: float) -> None:
        self.ctx.summary.record_step(step.index, step.name, status, duration)
        if status == "ran":
            # Only now are the step's outputs known to be complete.
            self.ctx.state.record(step.key, step.inputs(self.ctx), self.ctx.step_data.pop(step.key, None))

    def _run_step(self, step: Step) -> None:
        print_info(f"\n--- [Step {step.index}/{len(self.steps)}] {step.title} ---")
        decision = step.decide(self.ctx, cascade_reason(step, self.ctx.force_reason, self.reruns))
        if decision.skip:
            print_success(f"[SKIP] Step {step.index}: {decision.reason}")
            if decision.adopt:
                self.ctx.state.record(step.key, step.inputs(self.ctx), {"adopted": True})
            if step.on_skip is not None:
                step.on_skip(self.ctx)
            self.ctx.summary.record_step(step.index, step.name, "skipped", 0.0)
            return

        if decision.reason:
            print_info(f"Running Step {step.index}: {decision.reason}.")
        # Until it finishes again, its old record must not vouch for files it is rewriting.
        self.ctx.state.forget(step.key)
        if step.invalidates_downstream:
            self.reruns.append((step.index, f"Step {step.index} ({step.name}) re-ran"))
            # On disk too: if this run stops halfway, the next one must still redo them.
            for later in self.steps:
                if later.index > step.index and (later.affected_by is None or step.index in later.affected_by):
                    self.ctx.state.forget(later.key)

        if step.background:
            task = BackgroundTask(step, self.ctx)
            self.tasks[step.index] = task
            task.start()
            print_info(f"Step {step.index} ({step.name}) running in the background.")
            return

        start = time.perf_counter()
        self._in_flight = (step, start)
        try:
            step.run(self.ctx)
        except PipelineError as exc:
            raise _attribute(step, exc) from exc
        self._in_flight = None
        self._record(step, "ran", time.perf_counter() - start)
        print_success(f"[DONE] Step {step.index} ({step.name})")

    def _join(self, index: int) -> None:
        task = self.tasks.get(index)
        if task is None or task.joined:
            return
        task.join()
        if task.error is not None:
            self._record(task.step, "failed", task.elapsed)
            if isinstance(task.error, PipelineError):
                raise _attribute(task.step, task.error) from task.error
            # Anything else is re-raised as is (chaining it to itself would make it its own cause)
            raise task.error
        self._record(task.step, "ran", task.elapsed)
        print_success(f"[DONE] Step {index} ({task.step.name}, background)")

    def _record_abort(self) -> None:
        """Record the failed step, let background work finish, and mark the rest skipped."""
        if self._in_flight is not None:
            step, start = self._in_flight
            self._record(step, "failed", time.perf_counter() - start)
            self._in_flight = None

        # Let background work finish (e.g. so a transcription is kept for a
        # resumed run) and record how it went, without masking the original error.
        for task in self.tasks.values():
            if task.joined:
                continue
            task.join()
            if task.error is not None:
                print_warning(f"Background Step {task.step.index} ({task.step.name}) also failed: {task.error}")
                self._record(task.step, "failed", task.elapsed)
            else:
                self._record(task.step, "ran", task.elapsed)

        for step in self.steps:
            if step.index not in self.ctx.summary.steps:
                self._record(step, "skipped", 0.0)
