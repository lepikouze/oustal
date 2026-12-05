"""Settings every test run needs, for the core's tests and the apps' tests alike: a master key drawn for the run (no
key lives in the tree), and an official registry that is an empty folder (the tests never reach GitHub)."""
import os
import secrets
import tempfile

os.environ.setdefault("OUSTAL_SECRET_KEY", secrets.token_hex(32))
os.environ.setdefault("OUSTAL_OFFICIAL_REGISTRY", "local:" + tempfile.mkdtemp(prefix="oustal-official-"))
for _name in ("OUSTAL_STORE_URL", "OUSTAL_STORE_OWNER", "OUSTAL_STORE_TOKEN", "OUSTAL_STORE_DIR", "OUSTAL_LANG",
              "OUSTAL_KEY_RESET"):
    os.environ.pop(_name, None)
