"""Local test browser resolution only; never changes production engine environment."""
import os
from pathlib import Path


def prepare():
    project=Path(__file__).resolve().parents[1]
    browsers=project/'.ops-browsers'
    if browsers.exists():os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(browsers))
    node=Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'
    if node.exists():os.environ.setdefault('PLAYWRIGHT_NODEJS_PATH',str(node))
