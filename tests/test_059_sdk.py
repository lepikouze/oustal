"""0.5.9, core API 1.12 (additive): ``ctx.files_dir()`` (an app's own folder for files kept on disk, next to its
database), ``ctx.ai(..., images=[...])`` (pictures sent to a model that reads them, as OpenAI ``image_url`` parts,
Anthropic ``image`` blocks or Gemini ``inline_data``), and an app's request body limit raised to 32 MB (a 25 MB file
in a form). Domus is the first app to use them."""
from __future__ import annotations

import base64
import io

import pytest

import oustal_sdk
from ai_kit import ai, llm_server  # noqa: F401
from conftest import ROOT


def jpeg(w=40, h=30, colour=(200, 120, 80)):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(out, "JPEG")
    return out.getvalue()


def test_sdk_1_12():
    from packaging.version import Version
    assert Version(oustal_sdk.API_VERSION) >= Version("1.12.0")
    assert hasattr(oustal_sdk.AppContext, "files_dir")
    import inspect
    assert "images" in inspect.signature(oustal_sdk.AppContext.ai).parameters
    from oustal.appsys import manifest
    domus = manifest.load(ROOT / "apps" / "domus")
    assert domus.compatible() and not domus.compatible("1.11.0")


def test_files_dir_is_the_apps_own(ai):
    host = ai.core.host
    with host.context("notes", ai.admin) as ctx:
        folder = ctx.files_dir()
        assert folder.is_dir() and folder == ai.core.config.app_data_dir / "notes" / "files"
        (folder / "x.bin").write_bytes(b"1")
    with host.context("tasks", ai.admin) as ctx:
        assert ctx.files_dir() != folder and not (ctx.files_dir() / "x.bin").exists()
    with host.context("tasks", None) as ctx:              # a job has the folder too
        assert ctx.files_dir().is_dir()
    with pytest.raises(ValueError):
        host.files_dir("../notes")


def test_ctx_ai_sends_pictures(ai):
    picture = jpeg()
    with ai.core.host.context("notes", ai.admin) as ctx:
        ai.fake.script.append({"chunks": ["Un carré orange."]})
        assert ctx.ai("Que vois-tu ?", images=[picture]) == "Un carré orange."
    raw = ai.fake.raw[-1]["body"]
    content = raw["messages"][-1]["content"]
    assert content[0] == {"type": "text", "text": "Que vois-tu ?"}
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(picture).decode()
    assert ai.fake.requests[-1]["pictures"] == 1
    with ai.core.host.context("notes", ai.admin) as ctx:
        ai.fake.script.append({"chunks": ["Texte seul."]})
        assert ctx.ai("Bonjour") == "Texte seul."                       # without pictures: a plain string, as before
        assert isinstance(ai.fake.raw[-1]["body"]["messages"][-1]["content"], str)
        with pytest.raises(ValueError):
            ctx.ai("x", images=[b"GIF89a...."])
        with pytest.raises(ValueError):
            ctx.ai("x", images=[picture] * 5)
        with pytest.raises(ValueError):
            ctx.ai("x", images=["not bytes"])


def test_pictures_for_anthropic_and_gemini():
    from oustal.ai import protocols, service
    pics = service.check_images([jpeg()])
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": service.user_content("Lis ceci", pics)}]
    system, out, _ = protocols.anthropic_payload(msgs)
    assert system == "S"
    blocks = out[0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg" and blocks[0]["source"]["data"]
    assert blocks[1] == {"type": "text", "text": "Lis ceci"}
    _system, contents, _ = protocols.gemini_payload(msgs)
    parts = contents[0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/jpeg" and parts[1] == {"text": "Lis ceci"}
    png = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (4, 4)).save(png, "PNG")
    assert service.check_images([png.getvalue()])[0][0] == "image/png"
    assert service.user_content("x", []) == "x"


def test_app_body_limit_is_32_mb(ai):
    big = b"a" * (25 * 1024 * 1024)
    r = ai.client.post("/apps/notes/n/1/images", content=big, headers={"Content-Type": "application/octet-stream"})
    assert r.status_code != 413                                         # read, then refused for its missing CSRF token
    r = ai.client.post("/apps/notes/n/1/images", content=b"a" * (33 * 1024 * 1024), headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 413
