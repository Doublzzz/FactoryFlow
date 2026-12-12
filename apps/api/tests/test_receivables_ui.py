"""Explicit opt-in rendered UI test against the disposable PostgreSQL fixture."""

import os
import socket
import subprocess
import threading

import pytest
import uvicorn
from conftest import ROOT
from factoryflow.bootstrap import create_app
from test_receivables import formal


@pytest.mark.skipif(
    not os.environ.get("FACTORYFLOW_PLAYWRIGHT_PATH"),
    reason="Explicit preinstalled Playwright required",
)
def test_receivable_browser(pg, tmp_path):
    statement, _, _ = formal(pg)
    application = create_app(web_directory=ROOT / "apps/web/dist", settings=pg.settings)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(application, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            evidence = tmp_path / "receivables-ui"
            result = subprocess.run(
                [
                    "node",
                    str(ROOT / "scripts/receivables-ui-smoke.mjs"),
                    f"http://127.0.0.1:{port}",
                    pg.customer_id,
                    str(evidence),
                    statement["id"],
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=150,
                cwd=ROOT,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            assert '"status":"PASS"' in result.stdout
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            application.state.services.close()
            assert not thread.is_alive()
