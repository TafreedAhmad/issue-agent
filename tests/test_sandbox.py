import json
import os
import sys
import textwrap

import pytest

from issue_agent import patching
from issue_agent.patching import Edit, compute_changes, run_tests
from issue_agent.tools import RepoTools

FAKE_DOCKER = textwrap.dedent('''\
    #!{python}
    import json, os, subprocess, sys
    args = sys.argv[1:]
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as f:
        f.write(json.dumps(args) + "\\n")
    if args[0] == "info":
        print("29.0"); sys.exit(0)
    if args[0] == "image":
        sys.exit(1)                      # image not built yet
    if args[0] in ("build", "kill"):
        sys.exit(0)
    # docker run [flags] image command...: run the command locally in the mounted folder
    i, env, mount = 1, {{"PATH": os.environ["PATH"]}}, None
    while args[i].startswith("-"):
        if args[i] in ("--rm", "--read-only"):
            i += 1; continue
        if args[i] == "-e":
            key, value = args[i + 1].split("=", 1); env[key] = value
        if args[i] == "-v":
            mount = args[i + 1].rsplit(":/repo", 1)[0]
        i += 2
    command = [sys.executable if c == "python" else c for c in args[i + 1:]]
    env = {{k: v.replace("/repo", mount) for k, v in env.items()}}
    sys.exit(subprocess.run(command, cwd=mount, env=env).returncode)
''')

ISOLATION_TESTS = textwrap.dedent('''\
    import os, socket, pytest

    def test_no_network():
        with pytest.raises(OSError):
            socket.create_connection(("1.1.1.1", 53), timeout=3)

    def test_not_root():
        assert os.getuid() != 0

    def test_no_secrets():
        assert "MY_API_KEY" not in os.environ   # set on the host by the test, must not reach the container
''')


@pytest.fixture
def fresh_docker_state():
    patching.docker_available.cache_clear()
    patching._built_images.clear()
    yield
    patching.docker_available.cache_clear()
    patching._built_images.clear()


@pytest.mark.skipif(os.name == "nt", reason="the stand-in docker program is a Unix script")
def test_sandbox_flags(toy_repo, settings, tmp_path, monkeypatch, fresh_docker_state):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER.format(python=sys.executable))
    fake.chmod(0o755)
    log = tmp_path / "docker.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    monkeypatch.setenv("MY_API_KEY", "secret")
    (toy_repo / "tests" / "test_env.py").write_text("import os\n\ndef test_no_secret():\n    assert 'MY_API_KEY' not in os.environ\n")

    assert patching.resolve_sandbox("auto") == "docker"
    changes, _ = compute_changes(RepoTools(toy_repo), [Edit(path="src/toy/__init__.py", old_text="in (11, 12):", new_text="in (11, 12, 13):")])
    result = run_tests(toy_repo, changes, settings.test_command, 60, sandbox="docker")
    assert result.ran and result.failed == 0 and result.passed == 3 and result.sandbox == "docker"

    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c[0] for c in calls if c[0] in ("build", "run")] == ["build", "run"]
    run_args = next(c for c in calls if c[0] == "run")
    for flag in (["--network", "none"], ["--cap-drop", "ALL"], ["--security-opt", "no-new-privileges"],
                 ["--memory", "1g"], ["--pids-limit", "256"]):
        assert any(run_args[i:i + 2] == flag for i in range(len(run_args))), flag
    assert "--read-only" in run_args
    assert not any("MY_API_KEY" in a for a in run_args)

    run_tests(toy_repo, None, settings.test_command, 60, sandbox="docker")
    assert sum(1 for line in log.read_text().splitlines() if json.loads(line)[0] == "build") == 1  # image reused


def test_docker_mode_without_docker_is_a_clear_error(monkeypatch, fresh_docker_state):
    monkeypatch.setattr(patching.shutil, "which", lambda name: None)
    assert patching.resolve_sandbox("auto") == "local"
    with pytest.raises(patching.SandboxError, match="Docker isn't running"):
        patching.resolve_sandbox("docker")


@pytest.mark.skipif(os.getenv("RUN_DOCKER_TESTS") != "1", reason="set RUN_DOCKER_TESTS=1 with Docker running")
def test_real_docker_isolation(toy_repo, settings, fresh_docker_state, monkeypatch):
    assert patching.docker_available(), "Docker isn't running"
    monkeypatch.setenv("MY_API_KEY", "secret-on-the-host")
    (toy_repo / "tests" / "test_isolation.py").write_text(ISOLATION_TESTS)
    result = run_tests(toy_repo, None, settings.test_command, 600, sandbox="docker")
    assert result.ran and result.sandbox == "docker", result.output_tail
    # Only the toy repo's planted bug fails: no network, not root and no secrets all pass inside the container
    assert result.failed_tests == ["tests/test_toy.py::test_teens"], result.output_tail
    assert result.passed == 4