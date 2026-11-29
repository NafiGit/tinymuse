"""Vercel entrypoint. Vercel's FastAPI preset loads the top-level `app`.

The serverless filesystem is read-only except /tmp, so the example home is
copied there on a cold start. The model defaults to the offline fake one;
set MODEL, LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in the project settings
to use a real model.
"""
import os
import shutil
from pathlib import Path

os.environ.setdefault("MODEL", "fake")
os.environ.setdefault("TINYMUSE_SERVERLESS", "1")
os.environ.setdefault("TINYMUSE_HOME", "/tmp/tinymuse-home")

home = Path(os.environ["TINYMUSE_HOME"])
if not home.exists():
    shutil.copytree(Path(__file__).parent / "example-home", home)

from tinymuse.server import api as app  # noqa: E402
