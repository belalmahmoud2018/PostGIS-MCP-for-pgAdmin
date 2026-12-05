/////////////////////////////////////////////////////////////
//
// PostGIS MCP for pgAdmin — Management Panel (No Chat Inside pgAdmin)
//
// Released under the PostgreSQL Licence
//
//////////////////////////////////////////////////////////////
import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import PropTypes from 'prop-types';
import {
  Box, Tabs, Tab, Typography, Chip, Switch, FormControlLabel,
  TextField, Select, MenuItem, InputLabel, FormControl,
  Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Paper,
  Alert, Divider, Stack,
} from '@mui/material';
import { styled } from '@mui/material/styles';
import PlayArrowRoundedIcon from '@mui/icons-material/PlayArrowRounded';
import StopRoundedIcon from '@mui/icons-material/StopRounded';
import RefreshRoundedIcon from '@mui/icons-material/RefreshRounded';
import CheckCircleOutlineRoundedIcon from '@mui/icons-material/CheckCircleOutlineRounded';
import ContentCopyRoundedIcon from '@mui/icons-material/ContentCopyRounded';
import DeleteSweepRoundedIcon from '@mui/icons-material/DeleteSweepRounded';
import SaveRoundedIcon from '@mui/icons-material/SaveRounded';
import gettext from 'sources/gettext';
import url_for from 'sources/url_for';
import getApiInstance, { parseApiError } from '../../../../static/js/api_instance';
import { PrimaryButton, DefaultButton } from '../../../../static/js/components/Buttons';
import Loader from 'sources/components/Loader';

const Root = styled(Box)(({ theme }) => ({
  display: 'flex',
  flexDirection: 'column',
  height: '100%',
  overflow: 'hidden',
  backgroundColor: theme.palette.background.default,
  '& .PostgisMcp-header': {
    padding: '10px 14px',
    borderBottom: `1px solid ${theme.otherVars?.borderColor || '#444'}`,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '10px',
    flexWrap: 'wrap',
  },
  '& .PostgisMcp-tabs': {
    borderBottom: `1px solid ${theme.otherVars?.borderColor || '#444'}`,
    minHeight: '36px',
  },
  '& .PostgisMcp-body': {
    flexGrow: 1,
    overflowY: 'auto',
    padding: '14px',
  },
}));

export default function PostgisMcpPanel({ nodeData }) {
  // getApiInstance() returns a fresh axios wrapper per call; memoizing it keeps useCallback stable
  // and prevents loadState() from looping and overwriting user edits.
  const api = useMemo(() => getApiInstance(), []);
  const initialNodeAppliedRef = useRef(false);
  const [tab, setTab] = useState(0);
  const [loader, setLoader] = useState(null);
  const [banner, setBanner] = useState(null);

  const [daemonRunning, setDaemonRunning] = useState(false);
  const [mcpEnabled, setMcpEnabled] = useState(true);
  const [controlEndpoint, setControlEndpoint] = useState('http://127.0.0.1:18765');
  const [serverExe, setServerExe] = useState('');
  const [serverCmd, setServerCmd] = useState([]);

  const [servers, setServers] = useState([]);
  const [selectedServerId, setSelectedServerId] = useState('');
  const [dbOptions, setDbOptions] = useState([]);

  const [target, setTarget] = useState({
    server_name: 'Local PostgreSQL 18',
    host: '127.0.0.1',
    port: 5432,
    database: 'postgres',
    maintenance_db: 'postgres',
    username: 'postgres',
    sslmode: 'prefer',
    pg_bin_dir: 'C:\\Program Files\\PostgreSQL\\18\\bin',
    save_password_encrypted: false,
  });
  const [password, setPassword] = useState('');
  const [testResult, setTestResult] = useState(null);

  const [limits, setLimits] = useState({
    permission_mode: 'read_write',
    allow_ddl: true,
    allow_database_create: true,
    allow_drop_replace: true,
    require_confirmation_for_destructive: true,
    statement_timeout_ms: 30000,
    max_rows: 200,
    allowed_io_dirs: [],
  });
  const [ioDirsText, setIoDirsText] = useState('');

  const [tools, setTools] = useState([]);
  const [logs, setLogs] = useState([]);
  const [logFilter, setLogFilter] = useState('all');
  const [antigravityPaths, setAntigravityPaths] = useState([]);
  const [antigravityResult, setAntigravityResult] = useState(null);

  const loadState = useCallback(async () => {
    try {
      const [stRes, srvRes] = await Promise.all([
        api.get(url_for('postgis_mcp.state')),
        api.get(url_for('postgis_mcp.servers')),
      ]);
      const st = stRes?.data?.data || {};
      setDaemonRunning(Boolean(st.daemon_running));
      setMcpEnabled(st.mcp_enabled !== false);
      if (st.control_endpoint) setControlEndpoint(st.control_endpoint);
      if (st.server_exe) setServerExe(st.server_exe);
      if (st.server_command) setServerCmd(st.server_command);
      if (st.antigravity_config_paths) setAntigravityPaths(st.antigravity_config_paths);
      if (st.active_target) {
        setTarget((prev) => ({ ...prev, ...st.active_target }));
      }
      if (st.limits) {
        setLimits((prev) => ({ ...prev, ...st.limits }));
        setIoDirsText((st.limits.allowed_io_dirs || []).join('\n'));
      }

      const srvList = srvRes?.data?.data?.servers || [];
      setServers(srvList);

      // If user opened from a selected tree node in pgAdmin, prefill server/database on initial load
      if (!initialNodeAppliedRef.current && nodeData?.server?._id) {
        const match = srvList.find((s) => s.id === nodeData.server._id);
        if (match) {
          initialNodeAppliedRef.current = true;
          setSelectedServerId(String(match.id));
          setTarget((prev) => ({
            ...prev,
            server_name: match.name,
            host: match.host,
            port: match.port,
            username: match.username,
            maintenance_db: match.maintenance_db,
            sslmode: match.sslmode,
            database: nodeData?.database?.label || prev.database,
          }));
        }
      }
    } catch (err) {
      setBanner({ severity: 'error', text: parseApiError(err) });
    }
  }, [api]); // eslint-disable-line react-hooks/exhaustive-deps

  const loadTools = useCallback(async () => {
    try {
      const res = await api.get(url_for('postgis_mcp.tools_list'));
      setTools(res?.data?.data?.tools || []);
    } catch {
      setTools([]);
    }
  }, [api]);

  const loadLogs = useCallback(async () => {
    try {
      const res = await api.get(url_for('postgis_mcp.logs'));
      setLogs(res?.data?.data?.entries || []);
    } catch {
      setLogs([]);
    }
  }, [api]);

  useEffect(() => {
    loadState();
  }, [loadState]);

  useEffect(() => {
    if (tab === 2) loadTools();
    if (tab === 3) loadLogs();
  }, [tab, loadTools, loadLogs]);

  const handleServerSelect = async (sidStr) => {
    setSelectedServerId(sidStr);
    const srv = servers.find((s) => String(s.id) === String(sidStr));
    if (!srv) return;
    setTarget((prev) => ({
      ...prev,
      server_name: srv.name,
      host: srv.host,
      port: srv.port,
      username: srv.username,
      maintenance_db: srv.maintenance_db,
      sslmode: srv.sslmode,
    }));
    try {
      const res = await api.get(url_for('postgis_mcp.databases', { sid: srv.id }));
      setDbOptions(res?.data?.data?.databases || []);
    } catch {
      setDbOptions([]);
    }
  };

  const handleBindAndSave = async () => {
    setLoader(gettext('Saving target binding and settings...'));
    setBanner(null);
    try {
      const parsedDirs = ioDirsText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      const updatedLimits = { ...limits, allowed_io_dirs: parsedDirs };
      const res = await api.post(url_for('postgis_mcp.bind'), {
        active_target: target,
        limits: updatedLimits,
        mcp_enabled: mcpEnabled,
        password: password || undefined,
      });
      const st = res?.data?.data || {};
      setDaemonRunning(Boolean(st.daemon_running));
      setLimits(updatedLimits);
      setPassword('');
      setBanner({ severity: 'success', text: gettext('Target connection, permissions, and execution limits saved.') });
    } catch (err) {
      setBanner({ severity: 'error', text: parseApiError(err) });
    } finally {
      setLoader(null);
    }
  };

  const handleTestConnection = async () => {
    setLoader(gettext('Testing PostgreSQL & PostGIS connection...'));
    setTestResult(null);
    setBanner(null);
    try {
      const res = await api.post(url_for('postgis_mcp.test_connection'), {
        target,
        password: password || undefined,
      });
      setTestResult(res?.data?.data);
    } catch (err) {
      setBanner({ severity: 'error', text: parseApiError(err) });
    } finally {
      setLoader(null);
    }
  };

  const handleServiceAction = async (action) => {
    setLoader(action === 'start' ? gettext('Starting PostGIS MCP service...') : gettext('Stopping PostGIS MCP service...'));
    setBanner(null);
    try {
      const res = await api.post(url_for('postgis_mcp.service_control'), { action });
      const st = res?.data?.data || {};
      setDaemonRunning(Boolean(st.daemon_running));
      setMcpEnabled(Boolean(st.mcp_enabled));
      setBanner({
        severity: 'success',
        text: action === 'start' ? gettext('PostGIS MCP service is active.') : gettext('PostGIS MCP service paused.'),
      });
    } catch (err) {
      setBanner({ severity: 'error', text: parseApiError(err) });
    } finally {
      setLoader(null);
    }
  };

  const handleConfigureAntigravity = async () => {
    setLoader(gettext('Updating Antigravity mcp_config.json safely (with backup)...'));
    setBanner(null);
    try {
      const res = await api.post(url_for('postgis_mcp.antigravity_configure'), {});
      setAntigravityResult(res?.data?.data);
      setBanner({ severity: 'success', text: gettext('Antigravity mcp_config.json updated safely. Backup created.') });
    } catch (err) {
      setBanner({ severity: 'error', text: parseApiError(err) });
    } finally {
      setLoader(null);
    }
  };

  const mcpSnippetObj = {
    mcpServers: {
      'postgis-mcp': {
        command: serverCmd[0] || serverExe || 'postgis-mcp-server.exe',
        args: (serverCmd.length > 1 ? serverCmd.slice(1) : []).concat(['--stdio']),
      },
    },
  };
  const mcpSnippetText = JSON.stringify(mcpSnippetObj, null, 2);

  const copySnippet = () => {
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(mcpSnippetText);
      setBanner({ severity: 'info', text: gettext('Copied Antigravity MCP JSON configuration to clipboard.') });
    }
  };

  const filteredLogs = logs.filter((entry) => {
    if (logFilter === 'all') return true;
    return entry.status === logFilter;
  });

  return (
    <Root>
      <Loader message={loader} />
      <Box className="PostgisMcp-header">
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="subtitle1" fontWeight={700}>
            {gettext('PostGIS MCP Control Center')}
          </Typography>
          <Chip
            size="small"
            color={daemonRunning && mcpEnabled ? 'success' : 'default'}
            label={daemonRunning && mcpEnabled ? gettext('MCP Running') : (daemonRunning ? gettext('MCP Paused') : gettext('Daemon Stopped'))}
          />
          <Chip
            size="small"
            variant="outlined"
            label={`${target.host}:${target.port} / ${target.database}`}
          />
        </Stack>
        <Stack direction="row" spacing={1}>
          <PrimaryButton
            size="small"
            startIcon={<PlayArrowRoundedIcon />}
            onClick={() => handleServiceAction('start')}
            disabled={daemonRunning && mcpEnabled}
          >
            {gettext('Start MCP')}
          </PrimaryButton>
          <DefaultButton
            size="small"
            startIcon={<StopRoundedIcon />}
            onClick={() => handleServiceAction('stop')}
            disabled={!mcpEnabled && !daemonRunning}
          >
            {gettext('Stop MCP')}
          </DefaultButton>
          <DefaultButton size="small" startIcon={<RefreshRoundedIcon />} onClick={loadState}>
            {gettext('Refresh')}
          </DefaultButton>
        </Stack>
      </Box>

      {banner && (
        <Alert severity={banner.severity} onClose={() => setBanner(null)} sx={{ borderRadius: 0 }}>
          {banner.text}
        </Alert>
      )}

      <Tabs value={tab} onChange={(_e, v) => setTab(v)} className="PostgisMcp-tabs" variant="scrollable">
        <Tab label={gettext('Connection & Status')} />
        <Tab label={gettext('Antigravity Setup')} />
        <Tab label={gettext('Available Tools')} />
        <Tab label={gettext('Operations & Error Log')} />
        <Tab label={gettext('Permissions & Limits')} />
      </Tabs>

      <Box className="PostgisMcp-body">
        {tab === 0 && (
          <Stack spacing={2}>
            <Alert severity="info">
              {gettext('All natural-language conversations and geospatial queries happen inside Antigravity. Use this panel to bind the active PostgreSQL/PostGIS target and manage the MCP bridge.')}
            </Alert>

            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <FormControl fullWidth size="small">
                <InputLabel>{gettext('Registered pgAdmin Server')}</InputLabel>
                <Select
                  value={selectedServerId}
                  label={gettext('Registered pgAdmin Server')}
                  onChange={(e) => handleServerSelect(e.target.value)}
                >
                  <MenuItem value="">{gettext('-- Manual / Custom --')}</MenuItem>
                  {servers.map((s) => (
                    <MenuItem key={s.id} value={String(s.id)}>
                      {`${s.name} (${s.host}:${s.port})`}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>

              <FormControl fullWidth size="small">
                <InputLabel>{gettext('Discovered Databases')}</InputLabel>
                <Select
                  value={dbOptions.includes(target.database) ? target.database : ''}
                  label={gettext('Discovered Databases')}
                  onChange={(e) => setTarget((prev) => ({ ...prev, database: e.target.value }))}
                  disabled={dbOptions.length === 0}
                >
                  {dbOptions.map((d) => (
                    <MenuItem key={d} value={d}>{d}</MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Stack>

            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', sm: 'minmax(150px, 1.8fr) minmax(110px, 120px) minmax(140px, 1.6fr) minmax(140px, 1.6fr)' },
                gap: 2,
              }}
            >
              <TextField
                size="small"
                fullWidth
                label={gettext('Host')}
                value={target.host}
                onChange={(e) => setTarget((prev) => ({ ...prev, host: e.target.value }))}
              />
              <TextField
                size="small"
                fullWidth
                label={gettext('Port')}
                type="number"
                inputProps={{ min: 1, max: 65535 }}
                value={target.port}
                onChange={(e) => setTarget((prev) => ({ ...prev, port: Number(e.target.value || 5432) }))}
              />
              <TextField
                size="small"
                fullWidth
                label={gettext('Target Database')}
                value={target.database}
                onChange={(e) => setTarget((prev) => ({ ...prev, database: e.target.value }))}
              />
              <TextField
                size="small"
                fullWidth
                label={gettext('Maintenance DB')}
                value={target.maintenance_db}
                onChange={(e) => setTarget((prev) => ({ ...prev, maintenance_db: e.target.value }))}
              />
            </Box>

            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: { xs: '1fr', sm: 'minmax(130px, 1fr) minmax(180px, 1.4fr) auto' },
                gap: 2,
                alignItems: 'center',
              }}
            >
              <TextField
                size="small"
                fullWidth
                label={gettext('Username')}
                value={target.username}
                onChange={(e) => setTarget((prev) => ({ ...prev, username: e.target.value }))}
              />
              <TextField
                size="small"
                fullWidth
                type="password"
                label={gettext('Password (DPAPI / session)')}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="new-password"
              />
              <FormControlLabel
                sx={{ whiteSpace: 'nowrap', mr: 0 }}
                control={(
                  <Switch
                    color="primary"
                    checked={Boolean(target.save_password_encrypted)}
                    onChange={(e) => setTarget((prev) => ({ ...prev, save_password_encrypted: e.target.checked }))}
                  />
                )}
                label={gettext('Remember encrypted (Windows DPAPI)')}
              />
            </Box>

            <TextField
              size="small"
              fullWidth
              label={gettext('PostgreSQL Bin Directory (pg_dump / pg_restore / raster2pgsql)')}
              value={target.pg_bin_dir || ''}
              onChange={(e) => setTarget((prev) => ({ ...prev, pg_bin_dir: e.target.value }))}
            />

            <Stack direction="row" spacing={1}>
              <PrimaryButton startIcon={<SaveRoundedIcon />} onClick={handleBindAndSave}>
                {gettext('Save & Apply Binding')}
              </PrimaryButton>
              <DefaultButton startIcon={<CheckCircleOutlineRoundedIcon />} onClick={handleTestConnection}>
                {gettext('Test Connection & PostGIS')}
              </DefaultButton>
            </Stack>

            {testResult && (
              <Paper variant="outlined" sx={{ p: 1.5 }}>
                {testResult.ok ? (
                  <Stack spacing={0.5}>
                    <Typography variant="body2" fontWeight={700} color="success.main">
                      {gettext('Connected successfully')} ({testResult.latency_ms} ms)
                    </Typography>
                    <Typography variant="caption"><b>PostgreSQL:</b> {testResult.postgresql_version}</Typography>
                    <Typography variant="caption">
                      <b>PostGIS:</b> {testResult.postgis_installed ? testResult.postgis_full_version : gettext('Not enabled in this database')}
                    </Typography>
                    <Typography variant="caption">
                      <b>Privileges:</b> {JSON.stringify(testResult.role_privileges)}
                    </Typography>
                  </Stack>
                ) : (
                  <Typography variant="body2" color="error.main">
                    {gettext('Connection failed:')} {testResult.error}
                  </Typography>
                )}
              </Paper>
            )}
          </Stack>
        )}

        {tab === 1 && (
          <Stack spacing={2}>
            <Typography variant="body2">
              {gettext('Configure Antigravity to connect to PostGIS MCP over local STDIO transport. Existing MCP servers (such as arcgis-pro) are preserved and a timestamped backup is created.')}
            </Typography>
            <Paper variant="outlined" sx={{ p: 1.5 }}>
              <Typography variant="caption" display="block"><b>{gettext('Local Control Endpoint')}:</b> {controlEndpoint}</Typography>
              <Typography variant="caption" display="block"><b>{gettext('Detected Antigravity Config')}:</b> {antigravityPaths.join(', ') || '~/.gemini/antigravity/mcp_config.json'}</Typography>
            </Paper>
            <Stack direction="row" spacing={1}>
              <PrimaryButton onClick={handleConfigureAntigravity}>
                {gettext('Auto-Configure Antigravity')}
              </PrimaryButton>
              <DefaultButton startIcon={<ContentCopyRoundedIcon />} onClick={copySnippet}>
                {gettext('Copy JSON Snippet')}
              </DefaultButton>
            </Stack>
            <TextField
              multiline
              minRows={8}
              fullWidth
              InputProps={{ readOnly: true, sx: { fontFamily: 'monospace', fontSize: 12 } }}
              value={mcpSnippetText}
            />
            {antigravityResult && (
              <Alert severity="success">
                {antigravityResult.restart_note}
              </Alert>
            )}
          </Stack>
        )}

        {tab === 2 && (
          <Stack spacing={1.5}>
            <Stack direction="row" justifyContent="space-between" alignItems="center">
              <Typography variant="body2" fontWeight={600}>
                {gettext('Registered MCP Tools')} ({tools.length})
              </Typography>
              <DefaultButton size="small" startIcon={<RefreshRoundedIcon />} onClick={loadTools}>
                {gettext('Reload Tools')}
              </DefaultButton>
            </Stack>
            <TableContainer component={Paper} variant="outlined" sx={{ maxHeight: 380 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell><b>{gettext('Tool Name')}</b></TableCell>
                    <TableCell><b>{gettext('Description')}</b></TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {tools.map((t) => (
                    <TableRow key={t.name}>
                      <TableCell sx={{ fontFamily: 'monospace', whiteSpace: 'nowrap' }}>{t.name}</TableCell>
                      <TableCell>{t.description}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Stack>
        )}

        {tab === 3 && (
          <Stack spacing={1.5}>
            <Stack direction="row" spacing={1} justifyContent="space-between" alignItems="center">
              <FormControl size="small" sx={{ minWidth: 150 }}>
                <InputLabel>{gettext('Status Filter')}</InputLabel>
                <Select value={logFilter} label={gettext('Status Filter')} onChange={(e) => setLogFilter(e.target.value)}>
                  <MenuItem value="all">{gettext('All')}</MenuItem>
                  <MenuItem value="ok">{gettext('Success')}</MenuItem>
                  <MenuItem value="error">{gettext('Errors')}</MenuItem>
                </Select>
              </FormControl>
              <Stack direction="row" spacing={1}>
                <DefaultButton size="small" startIcon={<RefreshRoundedIcon />} onClick={loadLogs}>
                  {gettext('Refresh')}
                </DefaultButton>
                <DefaultButton
                  size="small"
                  startIcon={<DeleteSweepRoundedIcon />}
                  onClick={async () => {
                    await api.post(url_for('postgis_mcp.logs_clear'), {});
                    loadLogs();
                  }}
                >
                  {gettext('Clear')}
                </DefaultButton>
              </Stack>
            </Stack>
            <TableContainer component={Paper} variant="outlined" sx={{ maxHeight: 380 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell>{gettext('Time')}</TableCell>
                    <TableCell>{gettext('Operation')}</TableCell>
                    <TableCell>{gettext('Status')}</TableCell>
                    <TableCell>{gettext('Target / Error')}</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {filteredLogs.map((entry) => (
                    <TableRow key={entry.id}>
                      <TableCell sx={{ fontSize: 11, whiteSpace: 'nowrap' }}>{entry.timestamp}</TableCell>
                      <TableCell sx={{ fontFamily: 'monospace', fontSize: 12 }}>{entry.operation}</TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          color={entry.status === 'ok' ? 'success' : 'error'}
                          label={entry.status}
                        />
                      </TableCell>
                      <TableCell sx={{ fontSize: 12 }}>
                        {entry.error ? entry.error : JSON.stringify(entry.target)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Stack>
        )}

        {tab === 4 && (
          <Stack spacing={2}>
            <FormControl size="small" fullWidth>
              <InputLabel>{gettext('Permission Mode')}</InputLabel>
              <Select
                value={limits.permission_mode}
                label={gettext('Permission Mode')}
                onChange={(e) => setLimits({ ...limits, permission_mode: e.target.value })}
              >
                <MenuItem value="read_only">{gettext('Read Only (SELECT / EXPLAIN only)')}</MenuItem>
                <MenuItem value="read_write">{gettext('Read & Write (Query, Import, Export, Spatial Analysis, DDL)')}</MenuItem>
                <MenuItem value="admin">{gettext('Admin (Full Database & Role Administration)')}</MenuItem>
              </Select>
            </FormControl>

            <Divider />
            <Stack spacing={0.5}>
              <FormControlLabel
                control={<Switch color="primary" checked={Boolean(limits.allow_ddl)} onChange={(e) => setLimits((prev) => ({ ...prev, allow_ddl: e.target.checked }))} />}
                label={gettext('Allow DDL (create schemas, tables, views, indexes)')}
              />
              <FormControlLabel
                control={<Switch color="primary" checked={Boolean(limits.allow_database_create)} onChange={(e) => setLimits((prev) => ({ ...prev, allow_database_create: e.target.checked }))} />}
                label={gettext('Allow creating new databases')}
              />
              <FormControlLabel
                control={<Switch color="primary" checked={Boolean(limits.allow_drop_replace)} onChange={(e) => setLimits((prev) => ({ ...prev, allow_drop_replace: e.target.checked }))} />}
                label={gettext('Allow DROP / TRUNCATE / REPLACE operations')}
              />
              <FormControlLabel
                control={<Switch color="primary" checked={Boolean(limits.require_confirmation_for_destructive)} onChange={(e) => setLimits((prev) => ({ ...prev, require_confirmation_for_destructive: e.target.checked }))} />}
                label={gettext('Require scope-bound confirmation token for destructive operations')}
              />
            </Stack>

            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField
                size="small"
                type="number"
                fullWidth
                label={gettext('Statement Timeout (ms)')}
                value={limits.statement_timeout_ms}
                onChange={(e) => setLimits({ ...limits, statement_timeout_ms: Number(e.target.value || 30000) })}
              />
              <TextField
                size="small"
                type="number"
                fullWidth
                label={gettext('Max Returned Rows')}
                value={limits.max_rows}
                onChange={(e) => setLimits({ ...limits, max_rows: Number(e.target.value || 200) })}
              />
            </Stack>

            <TextField
              size="small"
              multiline
              minRows={3}
              fullWidth
              label={gettext('Allowed Import/Export Directories (one per line; empty or * allows any local path)')}
              value={ioDirsText}
              onChange={(e) => setIoDirsText(e.target.value)}
            />

            <PrimaryButton startIcon={<SaveRoundedIcon />} onClick={handleBindAndSave}>
              {gettext('Save Permissions & Limits')}
            </PrimaryButton>
          </Stack>
        )}
      </Box>
    </Root>
  );
}

PostgisMcpPanel.propTypes = {
  nodeData: PropTypes.object,
};
