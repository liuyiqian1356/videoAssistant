"""Chains the controller's steps into the one flow the UI actually
triggers: open JianYing, start a project, import media, export. Stops at
the first failed step and reports which one, rather than either silently
continuing or raising something the caller has to go digging into.
"""
from __future__ import annotations

from .controller import JianYingController
from .errors import WorkflowStepError
from .models import ProjectSpec, StepResult, WorkflowResult


def run(controller: JianYingController, exe_path: str, spec: ProjectSpec) -> WorkflowResult:
    spec.validate()
    steps: list[StepResult] = []

    actions = [
        ("open", lambda: controller.open(exe_path)),
        ("new_project", lambda: controller.new_project()),
        ("import_media", lambda: controller.import_media(spec.media_paths)),
        ("export", lambda: controller.export(spec.output_path)),
    ]

    for name, action in actions:
        try:
            action()
        except WorkflowStepError as e:
            steps.append(StepResult(step=name, ok=False, message=str(e)))
            return WorkflowResult(ok=False, steps=steps)
        steps.append(StepResult(step=name, ok=True))

    return WorkflowResult(ok=True, steps=steps, output_path=spec.output_path)
