/////////////////////////////////////////////////////////////
//
// PostGIS MCP for pgAdmin — Frontend Module Entrypoint
//
// Released under the PostgreSQL Licence
//
//////////////////////////////////////////////////////////////
import pgAdmin from 'sources/pgadmin';
import pgBrowser from 'top/browser/static/js/browser';
import gettext from 'sources/gettext';
import { BROWSER_PANELS } from '../../../../browser/static/js/constants';
import { isDefaultWorkspace } from '../../../../static/js/utils';
import PostgisMcpPanel from './PostgisMcpPanel';

/* eslint-disable */
__webpack_public_path__ = window.resourceBasePath;
/* eslint-enable */

export default class PostgisMcpModule {
  static instance;

  static getInstance(...args) {
    if (!PostgisMcpModule.instance) {
      PostgisMcpModule.instance = new PostgisMcpModule(...args);
    }
    return PostgisMcpModule.instance;
  }

  init() {
    if (this.initialized) return;
    this.initialized = true;

    const menus = [{
      name: 'postgis_mcp',
      module: this,
      applies: ['tools'],
      callback: 'showPostgisMcp',
      enable: isDefaultWorkspace,
      priority: 1,
      label: gettext('PostGIS MCP...'),
    }];

    pgBrowser.add_menus(menus);
  }

  showPostgisMcp(_action, treeItem) {
    let nodeData = null;
    try {
      const selected = treeItem || pgBrowser.tree.selected();
      if (selected) {
        nodeData = pgBrowser.tree.getTreeNodeHierarchy(selected);
      }
    } catch {
      nodeData = null;
    }

    const panelId = BROWSER_PANELS.POSTGIS_MCP;
    pgAdmin.Browser.docker.default_workspace.openDialog({
      id: panelId,
      title: gettext('PostGIS MCP — Antigravity Bridge'),
      manualClose: false,
      content: (
        <PostgisMcpPanel
          nodeData={nodeData}
          onClose={() => pgAdmin.Browser.docker.default_workspace.close(panelId)}
        />
      ),
    }, pgAdmin.Browser.stdW.lg, pgAdmin.Browser.stdH.lg);
  }
}

if (!pgAdmin.Tools) {
  pgAdmin.Tools = {};
}
pgAdmin.Tools.PostgisMcp = PostgisMcpModule.getInstance();

module.exports = {
  PostgisMcp: pgAdmin.Tools.PostgisMcp,
};
