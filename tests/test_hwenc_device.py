"""The iGPU is found by vendor, not by a fixed renderD number: the numbers swap between boots, which once sent
every encode and decode back to the CPU without a word."""

import importlib.util
from pathlib import Path

import pytest

from shared import hwenc

KIT = Path(hwenc.__file__).resolve().parent.parent / "broll_kit" / "scripts" / "plumbing" / "hwenc.py"


def kit_hwenc():
    spec = importlib.util.spec_from_file_location("kit_hwenc", KIT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("find", [hwenc.intel_render_node, kit_hwenc().intel_render_node])
@pytest.mark.parametrize("intel", ["renderD128", "renderD129"])
def test_intel_node_found_in_either_order(tmp_path, find, intel):
    for node in ("renderD128", "renderD129"):
        (tmp_path / node / "device").mkdir(parents=True)
        (tmp_path / node / "device" / "vendor").write_text("0x8086\n" if node == intel else "0x10de\n")
    assert find(str(tmp_path)) == f"/dev/dri/{intel}"


@pytest.mark.parametrize("find", [hwenc.intel_render_node, kit_hwenc().intel_render_node])
def test_no_intel_gpu(tmp_path, find):
    assert find(str(tmp_path)) == ""
