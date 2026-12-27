"""n8n/workflows/ is generated: building again must change nothing, or the check on GitHub fails."""
import subprocess
import sys

from conftest import ROOT


def test_the_committed_workflows_match_the_generator():
    files = sorted((ROOT / "n8n" / "workflows").glob("*.json"))
    before = {f: f.read_bytes() for f in files}
    try:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_n8n_workflows.py")], check=True, capture_output=True, cwd=ROOT)
        changed = [f.name for f in files if f.read_bytes().replace(b"\r\n", b"\n") != before[f].replace(b"\r\n", b"\n")]
    finally:
        for f, data in before.items():
            f.write_bytes(data)
    assert not changed
