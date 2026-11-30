import importlib.util
from pathlib import Path


def test_inspector_lock_files_include_staged_roots(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[3] / "vscode/media/inspector-locks.py"
    spec = importlib.util.spec_from_file_location("inspector_locks", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    package = tmp_path / "package"
    prefix = tmp_path / "env"
    local = tmp_path / "local"
    roots = [package, prefix / "wintestkit-inspector", local / "WinTestKit/inspector"]
    expected = set()
    for root in roots:
        root.mkdir(parents=True)
        file = root / "agent.dll"
        file.write_bytes(b"agent")
        expected.add(str(file))
        (root / "directory").mkdir()
    monkeypatch.setattr(module, "package_dir", lambda: package)
    monkeypatch.setattr(module.sys, "prefix", str(prefix))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert set(module.inspector_files()) == expected
