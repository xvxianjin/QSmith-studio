"""Homepage route tests without database initialization."""

import ast
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from qsmith import PROJECT_REPOSITORY
from starlette.responses import HTMLResponse, JSONResponse

from qsmith.runtime.processing_limits import public_processing_limits


ROOT = Path(__file__).resolve().parents[1]


def test_index_route_serves_project_navigation_and_assets():
    # Execute the actual route alone so importing the app cannot touch user data.
    source = ast.parse((ROOT / "qsmith/app/routes/runtime.py").read_text(encoding="utf-8"))
    route = next(node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == "read_index")
    route.decorator_list = []
    namespace = {
        "os": os, "json": json, "HTMLResponse": HTMLResponse, "JSONResponse": JSONResponse,
        "sys": sys, "PROJECT_ROOT": ROOT,
        "PROJECT_REPOSITORY": PROJECT_REPOSITORY,
        "STATIC_DIR": ROOT / "static", "STATIC_JS_DIR": ROOT / "static/js",
        "STATIC_CSS_DIR": ROOT / "static/css", "LOCAL_TOKEN": "test-token",
        "SERVER_INSTANCE_ID": "test-instance",
        "PDF_CLOUD_ONLY": True,
        "public_processing_limits": public_processing_limits,
    }
    namespace["_core"] = SimpleNamespace(**namespace)
    exec(compile(ast.Module(body=[route], type_ignores=[]), "index-route", "exec"), namespace)
    response = namespace["read_index"]()
    html = response.body.decode()
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert f'href="https://github.com/{PROJECT_REPOSITORY}"' in html
    assert 'window.__localToken = "test-token"' in html
    assert 'window.__qaEnabled' not in html
    assert f"window.__qsmithDevHotReload = {json.dumps((ROOT / '.git').exists() and not getattr(sys, 'frozen', False))}" in html
    assert f"window.__processingLimits = {json.dumps(public_processing_limits())}" in html
    assert html.count('data-app-nav-target="') == 5
    assert '/static/js/qa' not in html
    for workspace in ("dashboard", "bank", "import", "paper", "records"):
        assert f'id="{workspace}WorkspaceSection"' in html
    assert '/static/js/api.js?v=' in html
    assert '/static/js/workspace.js?v=' in html
    assert '/static/css/tailwind.css?v=' in html
