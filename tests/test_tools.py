"""The packaging tool used by CI: check, package (reproducible archive + checksum + manifest JSON), local publish."""
import hashlib
import json
import subprocess
import sys
import tarfile

from conftest import HELLO, ROOT

TOOL = ROOT / "tools" / "oustal_apps.py"


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


def test_check_and_package(tmp_path):
    r = run("check", HELLO)
    assert r.returncode == 0 and "hello 1.2.0: ok (schema 3)" in r.stdout
    r = run("package", HELLO, "-o", tmp_path)
    assert r.returncode == 0, r.stderr
    archive = tmp_path / "hello-1.2.0.tar.gz"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert (tmp_path / "hello-1.2.0.tar.gz.sha256").read_text().split()[0] == digest
    meta = json.loads((tmp_path / "oustal-app.json").read_text())
    assert meta["id"] == "hello" and meta["version"] == "1.2.0" and meta["sha256"] == digest and meta["data_schema"] == 3
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert "oustal-app.toml" in names and "hello/__init__.py" in names and "migrations/0002_mood.py" in names
    assert not any("tests" in n or "__pycache__" in n for n in names)
    # Reproducible: packaging twice gives the same bytes.
    again = tmp_path / "again"
    run("package", HELLO, "-o", again)
    assert hashlib.sha256((again / "hello-1.2.0.tar.gz").read_bytes()).hexdigest() == digest


def test_publish_to_a_local_registry(tmp_path):
    r = run("publish", HELLO, "--registry-dir", tmp_path / "reg")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "reg" / "oustal-hello" / "1.2.0" / "hello-1.2.0.tar.gz").is_file()


def test_publish_needs_a_target():
    assert run("publish", HELLO).returncode != 0


def test_changed_lists_apps_touched_since_a_ref():
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    r = run("changed", "--base", head)
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_publish_to_forgejo_uploads_three_files_once(monkeypatch):
    import importlib.util

    import httpx
    spec = importlib.util.spec_from_file_location("oustal_apps_tool", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    stored, calls = {}, []

    def handler(request):
        calls.append((request.method, request.url.path, request.headers.get("authorization")))
        if request.method == "PUT":
            stored[request.url.path] = request.content
            return httpx.Response(201)
        return httpx.Response(200 if request.url.path in stored else 404)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    out = tool.publish_forgejo(HELLO, "https://git.example.org", "louis", "tok")
    assert out.startswith("hello 1.2.0: published")
    base = "/api/packages/louis/generic/oustal-hello/1.2.0/"
    assert sorted(stored) == [base + "hello-1.2.0.tar.gz", base + "hello-1.2.0.tar.gz.sha256", base + "oustal-app.json"]
    assert all(auth == "token tok" for _, _, auth in calls)
    again = tool.publish_forgejo(HELLO, "https://git.example.org", "louis", "tok")
    assert again.endswith("already published, skipped")
