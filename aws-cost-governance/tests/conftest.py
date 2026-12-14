import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="costgov_test_")
os.environ["COSTGOV_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["COSTGOV_LOG_DIR"] = os.path.join(_tmp, "logs")
os.environ["COSTGOV_CONFIG"] = os.path.join(_tmp, "config.json")

import pytest  # noqa: E402

from costgov import db, demo  # noqa: E402
from costgov.config import load_config  # noqa: E402
from costgov.monitor import effective_config  # noqa: E402


@pytest.fixture()
def cfg():
    return effective_config(load_config())


@pytest.fixture()
def demo_conn(tmp_path):
    conn = db.connect(tmp_path / "demo.db")
    demo.generate(conn)
    return conn


@pytest.fixture()
def frames(demo_conn, cfg):
    return db.load_frames(demo_conn, cfg)
