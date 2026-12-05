##########################################################################
#
# PostGIS MCP for pgAdmin — pgAdmin 4 Integrated Module
#
# This module is released under the PostgreSQL Licence
#
##########################################################################

"""Implements the PostGIS MCP management module inside pgAdmin 4."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from flask import request
from flask_babel import gettext
from flask_security import current_user
from pgadmin.model import Server, ServerGroup
from pgadmin.user_login_check import pga_login_required
from pgadmin.utils import PgAdminModule
from pgadmin.utils.ajax import bad_request, internal_server_error, make_json_response
from pgadmin.utils.driver import get_driver
import config as pgadmin_config

MODULE_NAME = 'postgis_mcp'

_DAEMON_PROC = None


def _resolve_postgis_mcp_core_paths():
    """Locate PostGIS MCP data directory and standalone server command."""
    local_app = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    data_dir = Path(os.environ.get('POSTGIS_MCP_DATA_DIR', str(Path(local_app) / 'PostGISMCP')))
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def _discover_server_command():
    """
    Locate the bundled postgis-mcp-server executable or dev module command.
    In packaged mode, postgis-mcp-server.exe lives beside the pgAdmin runtime or in ../mcp-server/.
    """
    env_cmd = os.environ.get('POSTGIS_MCP_SERVER_EXE')
    if env_cmd and Path(env_cmd).is_file():
        return [env_cmd], env_cmd

    app_root = Path(__file__).resolve().parents[4]  # .../pgadmin4 or .../web/..
    candidates = [
        app_root / 'mcp-server' / 'postgis-mcp-server.exe',
        app_root.parent / 'mcp-server' / 'postgis-mcp-server.exe',
        Path(sys.executable).resolve().parent / 'postgis-mcp-server.exe',
    ]
    for c in candidates:
        if c.is_file():
            return [str(c)], str(c)

    # Development mode fallback: check repo .venv
    repo_root = Path(__file__).resolve().parents[6] if len(Path(__file__).resolve().parents) > 6 else None
    if repo_root:
        dev_py = repo_root / '.venv' / 'Scripts' / 'python.exe'
        if dev_py.is_file():
            return [str(dev_py), '-m', 'postgis_mcp_server.cli'], str(dev_py)

    return [sys.executable, '-m', 'postgis_mcp_server.cli'], sys.executable


def _read_config_and_token():
    data_dir = _resolve_postgis_mcp_core_paths()
    cfg_path = data_dir / 'config.json'
    tok_path = data_dir / 'control.token'
    cfg = {}
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        except Exception:
            cfg = {}
    ctrl = cfg.get('control', {})
    host = ctrl.get('control_host', '127.0.0.1')
    port = int(ctrl.get('control_port', 18765))
    token = tok_path.read_text(encoding='utf-8').strip() if tok_path.exists() else ''
    return data_dir, cfg, host, port, token


def _daemon_request(method: str, path: str, payload: dict | None = None, timeout: float = 10.0):
    _, _, host, port, token = _read_config_and_token()
    url = f'http://{host}:{port}{path}'
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _is_daemon_running() -> bool:
    _, _, host, port, _ = _read_config_and_token()
    try:
        with urllib.request.urlopen(f'http://{host}:{port}/health', timeout=1.2) as resp:
            return resp.status == 200
    except Exception:
        return False


def _ensure_daemon_started():
    global _DAEMON_PROC
    if _is_daemon_running():
        return True, 'already_running'
    cmd_prefix, _ = _discover_server_command()
    cmd = cmd_prefix + ['--control-daemon']
    env = os.environ.copy()
    # Ensure dev src path is visible if running from source
    repo_src = Path(__file__).resolve().parents[6] / 'src' if len(Path(__file__).resolve().parents) > 6 else None
    if repo_src and repo_src.is_dir():
        env['PYTHONPATH'] = str(repo_src) + os.pathsep + env.get('PYTHONPATH', '')
    creation_flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    _DAEMON_PROC = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
    )
    for _ in range(25):
        if _is_daemon_running():
            return True, 'started'
        time.sleep(0.2)
    return False, 'timeout_starting_daemon'


class PostgisMcpModule(PgAdminModule):
    """pgAdmin 4 tool module for configuring and controlling PostGIS MCP."""

    LABEL = gettext('PostGIS MCP')

    def get_exposed_url_endpoints(self):
        return [
            'postgis_mcp.state',
            'postgis_mcp.servers',
            'postgis_mcp.databases',
            'postgis_mcp.bind',
            'postgis_mcp.test_connection',
            'postgis_mcp.service_control',
            'postgis_mcp.antigravity_configure',
            'postgis_mcp.tools_list',
            'postgis_mcp.logs',
            'postgis_mcp.logs_clear',
        ]


blueprint = PostgisMcpModule(MODULE_NAME, __name__, static_url_path='')


@blueprint.route('/', endpoint='index')
@pga_login_required
def index():
    return bad_request(errormsg=gettext('This URL cannot be called directly.'))


@blueprint.route('/servers', methods=['GET'], endpoint='servers')
@pga_login_required
def list_pgadmin_servers():
    """List servers registered in pgAdmin for the current user."""
    items = []
    groups = {g.id: g.name for g in ServerGroup.query.filter_by(user_id=current_user.id).all()}
    servers = Server.query.filter(
        Server.user_id == current_user.id,
        Server.is_adhoc == 0,
    ).order_by(Server.name).all()
    for srv in servers:
        conn_params = srv.connection_params if isinstance(srv.connection_params, dict) else {}
        items.append({
            'id': srv.id,
            'name': srv.name,
            'group': groups.get(srv.servergroup_id, 'Servers'),
            'host': srv.host or '127.0.0.1',
            'port': int(srv.port or 5432),
            'maintenance_db': srv.maintenance_db or 'postgres',
            'username': srv.username or 'postgres',
            'sslmode': conn_params.get('sslmode', 'prefer'),
        })
    return make_json_response(data={'servers': items})


@blueprint.route('/databases/<int:sid>', methods=['GET'], endpoint='databases')
@pga_login_required
def list_server_databases(sid: int):
    """List databases on a pgAdmin registered server if currently connected."""
    try:
        driver = get_driver(pgadmin_config.PG_DEFAULT_DRIVER)
        manager = driver.connection_manager(sid)
        conn = manager.connection()
        if not conn.connected():
            return make_json_response(data={
                'connected': False,
                'databases': [],
                'message': gettext('Server is not connected in pgAdmin yet; you can still type the database name or connect in Object Explorer.'),
            })
        status, res = conn.execute_dict(
            "SELECT datname AS name FROM pg_database WHERE NOT datistemplate AND datallowconn ORDER BY datname"
        )
        if not status:
            return make_json_response(data={'connected': True, 'databases': [], 'error': str(res)})
        dbs = [r['name'] for r in res.get('rows', [])]
        return make_json_response(data={'connected': True, 'databases': dbs})
    except Exception as exc:
        return make_json_response(data={'connected': False, 'databases': [], 'error': str(exc)})


@blueprint.route('/state', methods=['GET'], endpoint='state')
@pga_login_required
def get_state():
    running = _is_daemon_running()
    cmd_prefix, cmd_exe = _discover_server_command()
    if running:
        try:
            st = _daemon_request('GET', '/api/status')
            st['daemon_running'] = True
            st['server_command'] = cmd_prefix
            st['server_exe'] = cmd_exe
            return make_json_response(data=st)
        except Exception as exc:
            return make_json_response(data={'daemon_running': False, 'error': str(exc), 'server_command': cmd_prefix})

    _, cfg, host, port, _ = _read_config_and_token()
    return make_json_response(data={
        'ok': True,
        'daemon_running': False,
        'mcp_enabled': cfg.get('control', {}).get('mcp_enabled', True),
        'control_endpoint': f'http://{host}:{port}',
        'active_target': cfg.get('active_target', {
            'server_name': 'Local PostgreSQL 18',
            'host': '127.0.0.1',
            'port': 5432,
            'database': 'postgres',
            'maintenance_db': 'postgres',
            'username': 'postgres',
            'sslmode': 'prefer',
            'pg_bin_dir': '',
            'save_password_encrypted': False,
        }),
        'limits': cfg.get('limits', {
            'permission_mode': 'read_write',
            'allow_ddl': True,
            'allow_database_create': True,
            'allow_drop_replace': True,
            'require_confirmation_for_destructive': True,
            'statement_timeout_ms': 30000,
            'max_rows': 200,
            'allowed_io_dirs': [],
        }),
        'server_command': cmd_prefix,
        'server_exe': cmd_exe,
    })


@blueprint.route('/bind', methods=['POST'], endpoint='bind')
@pga_login_required
def bind_config():
    body = request.get_json(force=True, silent=True) or {}
    ok, msg = _ensure_daemon_started()
    if not ok:
        return internal_server_error(errormsg=f'Failed to start local PostGIS MCP daemon: {msg}')
    try:
        res = _daemon_request('POST', '/api/config', body)
        res['daemon_running'] = True
        return make_json_response(data=res)
    except Exception as exc:
        return internal_server_error(errormsg=str(exc))


@blueprint.route('/test', methods=['POST'], endpoint='test_connection')
@pga_login_required
def test_connection():
    body = request.get_json(force=True, silent=True) or {}
    ok, msg = _ensure_daemon_started()
    if not ok:
        return internal_server_error(errormsg=f'Failed to start local PostGIS MCP daemon: {msg}')
    try:
        res = _daemon_request('POST', '/api/test-connection', body, timeout=15.0)
        return make_json_response(data=res)
    except Exception as exc:
        return internal_server_error(errormsg=str(exc))


@blueprint.route('/service', methods=['POST'], endpoint='service_control')
@pga_login_required
def service_control():
    body = request.get_json(force=True, silent=True) or {}
    action = str(body.get('action', 'start')).lower()
    if action == 'start':
        ok, msg = _ensure_daemon_started()
        if not ok:
            return internal_server_error(errormsg=f'Failed to start daemon: {msg}')
        res = _daemon_request('POST', '/api/config', {'mcp_enabled': True})
        res['daemon_running'] = True
        return make_json_response(data=res)
    elif action == 'stop':
        if _is_daemon_running():
            res = _daemon_request('POST', '/api/config', {'mcp_enabled': False})
            res['daemon_running'] = True
            return make_json_response(data=res)
        return make_json_response(data={'ok': True, 'daemon_running': False, 'mcp_enabled': False})
    return bad_request(errormsg=f'Unsupported service action: {action}')


@blueprint.route('/antigravity/configure', methods=['POST'], endpoint='antigravity_configure')
@pga_login_required
def antigravity_configure():
    ok, msg = _ensure_daemon_started()
    if not ok:
        return internal_server_error(errormsg=f'Failed to start daemon: {msg}')
    cmd_prefix, _ = _discover_server_command()
    command = cmd_prefix[0]
    args = cmd_prefix[1:] + ['--stdio']
    try:
        res = _daemon_request('POST', '/api/antigravity/configure', {'command': command, 'args': args})
        return make_json_response(data=res)
    except Exception as exc:
        return internal_server_error(errormsg=str(exc))


@blueprint.route('/tools', methods=['GET'], endpoint='tools_list')
@pga_login_required
def tools_list():
    ok, msg = _ensure_daemon_started()
    if not ok:
        return make_json_response(data={'ok': False, 'tools': [], 'error': msg})
    try:
        res = _daemon_request('GET', '/api/tools')
        return make_json_response(data=res)
    except Exception as exc:
        return make_json_response(data={'ok': False, 'tools': [], 'error': str(exc)})


@blueprint.route('/logs', methods=['GET'], endpoint='logs')
@pga_login_required
def logs_list():
    if not _is_daemon_running():
        data_dir = _resolve_postgis_mcp_core_paths()
        log_file = data_dir / 'operations.jsonl'
        entries = []
        if log_file.exists():
            for ln in reversed(log_file.read_text(encoding='utf-8', errors='replace').splitlines()[-100:]):
                if ln.strip():
                    try:
                        entries.append(json.loads(ln))
                    except Exception:
                        pass
        return make_json_response(data={'ok': True, 'entries': entries})
    try:
        res = _daemon_request('GET', '/api/logs')
        return make_json_response(data=res)
    except Exception as exc:
        return make_json_response(data={'ok': False, 'entries': [], 'error': str(exc)})


@blueprint.route('/logs/clear', methods=['POST'], endpoint='logs_clear')
@pga_login_required
def logs_clear():
    if _is_daemon_running():
        res = _daemon_request('POST', '/api/logs/clear', {})
        return make_json_response(data=res)
    data_dir = _resolve_postgis_mcp_core_paths()
    log_file = data_dir / 'operations.jsonl'
    if log_file.exists():
        log_file.write_text('', encoding='utf-8')
    return make_json_response(data={'ok': True})
