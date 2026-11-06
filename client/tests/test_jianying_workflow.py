"""Plain assert-based script (no pytest dependency) exercising
controller.py/workflow.py's orchestration and error-handling against
FakeBackend. Run: python3 tests/test_jianying_workflow.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.jianying.controller import JianYingController
from app.jianying.models import ProjectSpec
from app.jianying.selectors import load as load_selectors
from app.jianying import workflow
from fake_jianying_backend import FakeBackend

SELECTOR_TEMPLATE = Path(__file__).resolve().parent.parent / "app" / "jianying" / "selectors.template.json"


def make_spec(tmpdir: Path, with_output_file: bool) -> ProjectSpec:
    media = tmpdir / "clip1.mp4"
    media.write_bytes(b"fake")
    output = tmpdir / "out.mp4"
    if with_output_file:
        output.write_bytes(b"fake output")
    return ProjectSpec(title="test project", media_paths=[media], output_path=output)


def test_happy_path():
    with tempfile.TemporaryDirectory() as td:
        tmpdir = Path(td)
        selectors = load_selectors(SELECTOR_TEMPLATE)
        backend = FakeBackend()
        controller = JianYingController(backend, selectors, diagnostics_dir=tmpdir / "diag")
        spec = make_spec(tmpdir, with_output_file=True)

        result = workflow.run(controller, "fake.exe", spec)

        assert result.ok, result.steps
        assert [s.step for s in result.steps] == ["open", "new_project", "import_media", "export"]
        assert all(s.ok for s in result.steps)
        assert result.output_path == spec.output_path
        assert ("launch", "fake.exe") in backend.calls
        print("test_happy_path: PASS")


def test_missing_media_fails_before_touching_backend():
    with tempfile.TemporaryDirectory() as td:
        tmpdir = Path(td)
        selectors = load_selectors(SELECTOR_TEMPLATE)
        backend = FakeBackend()
        controller = JianYingController(backend, selectors, diagnostics_dir=tmpdir / "diag")
        spec = ProjectSpec(title="t", media_paths=[tmpdir / "does-not-exist.mp4"], output_path=tmpdir / "out.mp4")

        try:
            workflow.run(controller, "fake.exe", spec)
            raise AssertionError("expected ValueError")
        except ValueError as e:
            assert "not found" in str(e)
            assert backend.calls == []  # validation happens before any backend call
        print("test_missing_media_fails_before_touching_backend: PASS")


def test_control_not_found_stops_workflow_and_writes_diagnostics():
    with tempfile.TemporaryDirectory() as td:
        tmpdir = Path(td)
        selectors = load_selectors(SELECTOR_TEMPLATE)
        backend = FakeBackend(fail_on={"导出"})  # export_button's name in the template
        diag_dir = tmpdir / "diag"
        controller = JianYingController(backend, selectors, diagnostics_dir=diag_dir)
        spec = make_spec(tmpdir, with_output_file=True)

        result = workflow.run(controller, "fake.exe", spec)

        assert not result.ok
        assert result.failed_step.step == "export"
        assert "not found" in result.failed_step.message
        # open/new_project/import_media all recorded ok before the failure
        assert [s.step for s in result.steps] == ["open", "new_project", "import_media", "export"]
        assert [s.ok for s in result.steps] == [True, True, True, False]
        # diagnostics.capture_failure should have run and left a folder behind
        assert diag_dir.exists()
        subfolders = list(diag_dir.iterdir())
        assert len(subfolders) == 1
        assert (subfolders[0] / "screenshot.png").exists()
        assert (subfolders[0] / "control_tree.txt").read_text() == "fake control tree"
        print("test_control_not_found_stops_workflow_and_writes_diagnostics: PASS")


def test_export_timeout_fails_step():
    with tempfile.TemporaryDirectory() as td:
        tmpdir = Path(td)
        selectors = load_selectors(SELECTOR_TEMPLATE)
        backend = FakeBackend()
        controller = JianYingController(backend, selectors, diagnostics_dir=tmpdir / "diag")
        spec = make_spec(tmpdir, with_output_file=False)  # output file never appears

        result = workflow.run(controller, "fake.exe", spec)

        assert not result.ok
        assert result.failed_step.step == "export"
        assert "timed out" in result.failed_step.message
        print("test_export_timeout_fails_step: PASS")


def test_selector_config_schema_validation():
    from app.jianying.selectors import SelectorConfigError

    with tempfile.TemporaryDirectory() as td:
        bad_path = Path(td) / "bad.json"
        bad_path.write_text(json.dumps({"main_window_title": "x"}), encoding="utf-8")
        try:
            load_selectors(bad_path)
            raise AssertionError("expected SelectorConfigError")
        except SelectorConfigError as e:
            assert "missing keys" in str(e)
        print("test_selector_config_schema_validation: PASS")


if __name__ == "__main__":
    test_happy_path()
    test_missing_media_fails_before_touching_backend()
    test_control_not_found_stops_workflow_and_writes_diagnostics()
    test_export_timeout_fails_step()
    test_selector_config_schema_validation()
    print("ALL PASS")
