"""Runner safety tests, not evidence that a real container image passed."""

import json
import subprocess
from types import SimpleNamespace

import pytest
import test_container_nonroot as gate


@pytest.mark.parametrize("failure", ["timeout", "missing", "exit"])
def test_docker_errors_are_bounded_and_do_not_echo_process_output(monkeypatch, failure):
    def run(*args, **kwargs):
        assert kwargs["timeout"] == 5
        if failure == "timeout":
            raise subprocess.TimeoutExpired("docker", 5, output="private-output")
        if failure == "missing":
            raise OSError("private-output")
        return SimpleNamespace(
            returncode=1, stdout="private-output", stderr="private-output"
        )

    monkeypatch.setattr(gate.subprocess, "run", run)
    with pytest.raises(RuntimeError) as caught:
        gate.docker("version", timeout=5)
    assert "private-output" not in str(caught.value)


def test_invalid_image_options_fail_before_contacting_docker(monkeypatch):
    monkeypatch.setenv("FPMEASURE_CONTAINER_IMAGE", "--untrusted-option")
    monkeypatch.setattr(
        gate, "docker", lambda *args, **kwargs: pytest.fail("Docker called")
    )
    with pytest.raises(pytest.fail.Exception, match="local image name"):
        gate.test_final_image_runs_nonroot_and_recovers_persistent_sqlite()


@pytest.mark.parametrize("identity", [{"uid": 0, "gid": 0}, {"uid": 10001, "gid": 0}])
def test_root_identity_is_refused_before_creating_storage(monkeypatch, identity):
    monkeypatch.setenv("FPMEASURE_CONTAINER_IMAGE", "fixture-local:latest")

    def docker(*args, **kwargs):
        if args[0] == "version":
            return "28.3.2"
        if args[:2] == ("image", "inspect"):
            return "sha256:" + "a" * 64
        if args[0] == "run":
            return json.dumps(identity)
        pytest.fail("Storage mutation attempted before non-root identity check")

    monkeypatch.setattr(gate, "docker", docker)
    with pytest.raises(AssertionError, match="root"):
        gate.test_final_image_runs_nonroot_and_recovers_persistent_sqlite()


def test_failed_probe_removes_exited_owned_container_before_its_volume(monkeypatch):
    monkeypatch.setenv("FPMEASURE_CONTAINER_IMAGE", "fixture-local:latest")
    resources = {"container": None, "volume": None}

    def docker(*args, **kwargs):
        if args[0] == "version":
            return "28.3.2"
        if args[:2] == ("image", "inspect"):
            return "sha256:" + "a" * 64
        if args[0] == "run" and kwargs.get("input") is None:
            return json.dumps({"uid": 10001, "gid": 10001})
        if args[:2] == ("volume", "create"):
            resources["volume"] = args[-1]
            return args[-1]
        if args[0] == "run":
            resources["container"] = args[args.index("--name") + 1]
            raise RuntimeError("Synthetic probe failure; container exited")
        if args[1] == "ls":
            if args[0] == "container" and "--all" not in args:
                return ""  # Exited containers are omitted by Docker's default.
            return resources[args[0]] or ""
        if args[1] == "rm":
            if args[0] == "volume" and resources["container"]:
                raise RuntimeError("Volume still used by exited container")
            assert args[-1] == resources[args[0]]
            resources[args[0]] = None
            return "removed"
        pytest.fail("Unexpected runner operation")

    monkeypatch.setattr(gate, "docker", docker)
    with pytest.raises(RuntimeError):
        gate.test_final_image_runs_nonroot_and_recovers_persistent_sqlite()
    assert resources == {"container": None, "volume": None}
