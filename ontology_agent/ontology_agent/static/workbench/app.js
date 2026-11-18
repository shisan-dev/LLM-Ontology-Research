/* Ontology Workbench client: graph, object explorer, actions, AI agent, governance & audit. */
(() => {
  const GPU_SAMPLE_TEXT = `# 智算实验室 GPU 服务器借用管理规范

本规范适用于实验室内部 GPU 计算节点、课题组用户、算力借用单与运维工单的全流程管理。

## 一、节点与用户

每台 GPU 服务器由服务器编号唯一标识，登记主机名、显卡型号、显存容量（GB）、当前可用卡数和运行状态。运行状态分为空闲、部分占用、满载和故障停机四类。服务器的带外管理密码属于系统管理员保密信息，只有持有系统管理员授权的人员才能查看。

每位实验室成员由学工号唯一标识，登记姓名、所属课题组和当前有效借用上限（最多可同时占用的 GPU 卡数）。系统设置三个角色：普通研究员负责提交和归还借用单；课题组长负责审批借用单；机房管理员负责设备报修与恢复上线。

## 二、GPU 借用与审批

成员借用 GPU 时创建借用单，借用单由借用单号唯一标识，归属唯一一位申请人，并指向唯一一台 GPU 服务器。借用单记录申请卡数、借用用途、单据状态、创建时间、审批人和审批时间。单据状态依次为待审批、已批准、使用中、已归还和已驳回。

创建借用单时，服务器不能处于故障停机状态，申请卡数必须大于零且不得超过该服务器当前可用卡数。

待审批的借用单由课题组长审批，审批人只能以本人身份审批，且申请人本人不得审批自己的借用单。如果申请卡数超过 4 张，借用单还必须事先取得机房线下签署的供电安全确认表，方可批准。

## 三、上机与归还

只有已批准的借用单可以确认上机，状态变为使用中。使用中的借用单在任务完成后执行归还操作，状态变为已归还，并记录归还时间。`;

  const PRESETS_BY_ONTOLOGY = {
    'trade-orders': [
      { label: '冻结客户拦截 & 改单', goal: '尝试给客户 C-003 创建一笔 5000 元订单 SO-AG-1，如果被规则拦截，请改给正常客户 C-001 创建订单 SO-AG-2 并说明原因。' },
      { label: '大额订单越权拦截', goal: '尝试审批大额订单 SO-SUB-LARGE，看看当前角色是否允许，如果不允许请解释具体拦截条件。' },
      { label: '多跳查询客户订单', goal: '帮我查一下客户 C-001 的基本状态以及名下已经有哪些订单。' },
    ],
    'energy-maintenance': [
      { label: '查看设备与告警', goal: '查看场站 ST-01 下有哪些能源设备，以及设备 AST-WT01 当前有哪些未确认告警。' },
      { label: '试跑抢修工单派发', goal: '预检能否把抢修工单 WO-OPEN-EMERG 派发给初级运维人员 T-L1，并说明原因。' },
      { label: '高危工单提交审批', goal: '为已派发工单 WO-ASSIGNED-1 发起开工提议（需关注高危设备线下双人复核规则）。' },
    ],
  };

  const state = {
    workspaces: [],
    wsId: null,
    ws: null,
    selectedType: null,
    selectedAction: null,
    objectsCache: {},
    ingestedTables: {},
    ingestedSources: [],
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');

  function formatCard(c) {
    return { ONE_TO_ONE: '1:1', ONE_TO_MANY: '1:N', MANY_TO_MANY: 'N:M' }[c] || c;
  }

  function showError(msg) {
    $('error-text').textContent = msg;
    $('error-banner').hidden = !msg;
  }

  async function api(path, body) {
    const res = await fetch(
      path,
      body
        ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
        : undefined
    );
    const data = await res.json();
    if (!res.ok) {
      throw new Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail));
    }
    return data;
  }

  function currentActor() {
    const role = $('actor-role').value;
    return {
      actorId: $('actor-id').value.trim() || 'operator',
      roles: role ? [role] : [],
    };
  }

  function syncCollapseButtons() {
    const sbCollapsed = document.querySelector('.workbench').classList.contains('sidebar-collapsed');
    $('btn-expand-sidebar').hidden = !sbCollapsed;
    const onModel = !$('page-model').hidden;
    const inspCollapsed = $('model-layout').classList.contains('inspector-collapsed');
    $('btn-expand-inspector').hidden = !onModel || !inspCollapsed;
  }

  function switchPage(page) {
    if ($('page-workspaces')) $('page-workspaces').hidden = page !== 'workspaces';
    $('page-model').hidden = page !== 'model';
    $('page-input').hidden = page !== 'input';
    if ($('page-settings')) $('page-settings').hidden = page !== 'settings';
    document.querySelectorAll('.side-nav button').forEach((b) => {
      b.classList.toggle('active', b.dataset.page === page);
    });
    if (page === 'workspaces') {
      $('ws-title').textContent = '工作空间';
      renderWorkspacesGrid();
    } else if (page === 'input') {
      $('ws-title').textContent = '新建本体';
    } else if (page === 'settings') {
      $('ws-title').textContent = '模型设置';
    } else if (state.ws) {
      $('ws-title').textContent = state.ws.title;
    }
    syncCollapseButtons();
  }

  function renderWorkspacesGrid() {
    const grid = $('ws-grid');
    if (!grid) return;
    if (!state.workspaces.length) {
      grid.innerHTML = '<p class="muted">暂无工作空间，请先新建本体。</p>';
      return;
    }
    grid.innerHTML = state.workspaces
      .map((w) => {
        const active = w.id === state.wsId;
        return `<button type="button" class="ws-card ${active ? 'active' : ''}" data-ws-id="${esc(w.id)}">
          <div class="ws-card-head">
            <span class="ws-card-title">${esc(w.title)}</span>
            <span class="badge-pill">${esc(w.mode)}</span>
          </div>
          <div class="ws-card-meta">${w.objectTypes} 对象 · ${w.linkTypes} 关系 · ${w.actionTypes} 动作${active ? ' · 当前已选中' : ''}</div>
        </button>`;
      })
      .join('');
    grid.querySelectorAll('.ws-card').forEach((btn) =>
      btn.addEventListener('click', () =>
        loadWorkspace(btn.dataset.wsId)
          .then(() => switchPage('model'))
          .catch((e) => showError(e.message))
      )
    );
  }

  function switchTab(tab) {
    document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    ['graph', 'explorer', 'actions', 'agent', 'governance', 'audit', 'json'].forEach((t) => {
      $(`tab-${t}`).hidden = t !== tab;
    });
    if (tab === 'explorer') loadExplorer();
    if (tab === 'audit') loadAudit();
    if (tab === 'actions' && state.selectedAction) inspectActionType(state.selectedAction);
    if (tab === 'graph' && state.selectedType) inspectObjectType(state.selectedType);
  }

  async function refreshWorkspaces(selectId) {
    const data = await api('/api/workspaces');
    state.workspaces = data.workspaces;
    const target = selectId || state.wsId || state.workspaces[0]?.id;
    renderWorkspacesGrid();
    if (target) {
      await loadWorkspace(target);
    }
  }

  async function loadWorkspace(wsId) {
    showError('');
    state.wsId = wsId;
    renderWorkspacesGrid();
    state.ws = await api(`/api/workspaces/${encodeURIComponent(wsId)}`);
    const ont = state.ws.ontology;

    $('ws-title').textContent = state.ws.title;
    $('mode-pill').textContent = `${state.ws.mode} · v${ont.version}`;

    const roleSel = $('actor-role');
    roleSel.innerHTML =
      '<option value="">（无角色 / 全部只读预览）</option>' +
      (ont.roles || [])
        .map((r) => `<option value="${esc(r.roleId)}">${esc(r.displayName)} (${esc(r.roleId)})</option>`)
        .join('');
    if (ont.roles?.length) {
      roleSel.value = ont.roles[0].roleId;
      $('actor-id').value = ont.apiName === 'energy-maintenance' ? 'DISP-1' : 'E-SR1';
    }

    const totalCrit = (ont.actionTypes || []).reduce((n, a) => n + (a.submissionCriteria || []).length, 0);
    $('m-sem').textContent = `${(ont.objectTypes || []).length} / ${(ont.linkTypes || []).length}`;
    $('m-kin').textContent = `${(ont.actionTypes || []).length} / ${totalCrit}`;
    $('m-unf').textContent = String((state.ws.unformalizedCriteria || []).length);
    $('m-aud').textContent = `${state.ws.metrics?.calls ?? 0} 次`;

    state.objectsCache = {};
    await Promise.all(
      (ont.objectTypes || []).map(async (ot) => {
        const res = await api(`/api/workspaces/${encodeURIComponent(wsId)}/objects?object_type=${encodeURIComponent(ot.apiName)}`);
        state.objectsCache[ot.apiName] = res.objects;
      })
    );

    state.selectedType = ont.objectTypes?.[0]?.apiName || null;
    state.selectedAction = ont.actionTypes?.[0]?.apiName || null;

    renderGraph();
    renderExplorerTypes();
    renderActionsTab();
    renderAgentPresets();
    renderGovernanceTab();
    $('json-pre').textContent = JSON.stringify(ont, null, 2);
    if (state.selectedType) inspectObjectType(state.selectedType);
    await loadAudit();
  }

  function renderGraph() {
    const ont = state.ws.ontology;
    const ots = ont.objectTypes || [];
    const lts = ont.linkTypes || [];
    const n = ots.length;
    const w = 960;
    const h = n <= 6 ? 480 : 530;
    const pos = {};

    const cx = w / 2;
    const cy = h / 2;
    if (n === 1) {
      pos[ots[0].apiName] = { x: cx, y: cy };
    } else if (n >= 5) {
      // Hub-centered radial layout so high-degree central nodes avoid cross-canvas spaghetti
      const deg = {};
      ots.forEach((o) => { deg[o.apiName] = 0; });
      lts.forEach((l) => {
        deg[l.sourceObjectType] = (deg[l.sourceObjectType] || 0) + 1;
        deg[l.targetObjectType] = (deg[l.targetObjectType] || 0) + 1;
      });
      const hub = [...ots].sort((a, b) => deg[b.apiName] - deg[a.apiName])[0];
      pos[hub.apiName] = { x: cx, y: cy };
      const ring = ots.filter((o) => o.apiName !== hub.apiName);
      const rx = 355;
      const ry = 190;
      ring.forEach((ot, i) => {
        const angle = (2 * Math.PI * i) / ring.length - Math.PI / 2;
        pos[ot.apiName] = {
          x: Math.round(cx + Math.cos(angle) * rx),
          y: Math.round(cy + Math.sin(angle) * ry),
        };
      });
    } else {
      const rx = 260;
      const ry = 140;
      ots.forEach((ot, i) => {
        const angle = (2 * Math.PI * i) / n - Math.PI / 2;
        pos[ot.apiName] = {
          x: Math.round(cx + Math.cos(angle) * rx),
          y: Math.round(cy + Math.sin(angle) * ry),
        };
      });
    }

    const pairCount = {};
    const edgePaths = [];
    const edgePills = [];
    lts.forEach((lt) => {
      const a = pos[lt.sourceObjectType];
      const b = pos[lt.targetObjectType];
      if (!a || !b) return;
      const pairKey = [lt.sourceObjectType, lt.targetObjectType].sort().join('::');
      const idx = pairCount[pairKey] || 0;
      pairCount[pairKey] = idx + 1;
      const curveOffset = idx === 0 ? 0 : (idx % 2 === 1 ? 1 : -1) * Math.ceil(idx / 2) * 42;

      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.hypot(dx, dy) || 1;
      const nx = -dy / dist;
      const ny = dx / dist;
      const ctrlX = (a.x + b.x) / 2 + nx * curveOffset;
      const ctrlY = (a.y + b.y) / 2 + ny * curveOffset;

      // Clip line cleanly at node box boundary
      const sx = a.x + (dx / dist) * 48;
      const sy = a.y + (dy / dist) * 32;
      const ex = b.x - (dx / dist) * 52;
      const ey = b.y - (dy / dist) * 34;

      // Quadratic Bezier midpoint at t=0.5
      const lx = Math.round(0.25 * sx + 0.5 * ctrlX + 0.25 * ex);
      const ly = Math.round(0.25 * sy + 0.5 * ctrlY + 0.25 * ey);

      const hi =
        state.selectedType === lt.sourceObjectType || state.selectedType === lt.targetObjectType
          ? 'highlighted'
          : '';
      const txt = `${lt.forwardName} (${formatCard(lt.cardinality)})`;
      const boxW = Math.max(84, txt.length * 6.5 + 14);

      edgePaths.push(
        `<path d="M ${sx} ${sy} Q ${ctrlX} ${ctrlY} ${ex} ${ey}" class="edge-line ${hi}" marker-end="url(#arrow)"/>`
      );
      edgePills.push(
        `<g><rect x="${lx - boxW / 2}" y="${ly - 10}" width="${boxW}" height="20" rx="6" class="edge-pill"/>` +
        `<text x="${lx}" y="${ly + 3.5}" text-anchor="middle" class="edge-label">${esc(txt)}</text></g>`
      );
    });

    const nodesSvg = ots
      .map((ot) => {
        const p = pos[ot.apiName];
        const sel = state.selectedType === ot.apiName ? 'selected' : '';
        return `<g class="graph-node ${sel}" data-ot="${esc(ot.apiName)}" tabindex="0">
          <rect x="${p.x - 94}" y="${p.y - 30}" width="188" height="60" rx="13"/>
          <circle cx="${p.x - 76}" cy="${p.y - 7}" r="4.5" class="node-dot"/>
          <text x="${p.x - 64}" y="${p.y - 3}" class="node-title">${esc(ot.displayName)}</text>
          <text x="${p.x - 76}" y="${p.y + 15}" class="node-sub">${esc(ot.apiName)} · ${esc(ot.primaryKey)}</text>
        </g>`;
      })
      .join('');

    $('graph-canvas').innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="本体概念关系图">
      <defs>
        <pattern id="dotgrid" width="20" height="20" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="0.9" fill="#d3ddd9"/>
        </pattern>
        <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
          <path d="M0,1 L7,4 L0,7" fill="none" stroke="#6d8a96" stroke-width="1.3"/>
        </marker>
      </defs>
      <rect width="${w}" height="${h}" fill="url(#dotgrid)"/>
      ${edgePaths.join('')}
      ${nodesSvg}
      ${edgePills.join('')}
    </svg>`;

    $('graph-canvas').querySelectorAll('.graph-node').forEach((g) => {
      g.addEventListener('click', () => {
        state.selectedType = g.dataset.ot;
        renderGraph();
        inspectObjectType(g.dataset.ot);
      });
    });
  }

  function relatedActionsForType(apiName) {
    return (state.ws.ontology.actionTypes || []).filter((at) => {
      const paramRefs = Object.values(at.parameters || {}).some((p) =>
        String(p.dataType).includes(`<${apiName}>`)
      );
      const ruleRefs = (at.rules || []).some((r) => r.objectType === apiName);
      return paramRefs || ruleRefs;
    });
  }

  function inspectObjectType(apiName) {
    const ot = (state.ws.ontology.objectTypes || []).find((o) => o.apiName === apiName);
    if (!ot) return;
    const relActions = relatedActionsForType(apiName);
    const propsHtml = Object.entries(ot.properties || {})
      .map(([k, p]) => {
        const badges = [
          p.required ? '<span class="pill">必填</span>' : '',
          ...(p.markingIds || []).map((m) => `<span class="pill warn">${esc(m)}</span>`),
        ].join(' ');
        return `<div class="prop-row"><span><strong>${esc(p.displayName)}</strong> <code>${esc(k)}</code> ${badges}</span><code>${esc(p.dataType)}</code></div>`;
      })
      .join('');
    const evHtml = (ot.evidenceItems || [])
      .map((ei) => `<blockquote class="quote-box"><strong>${esc((ei.evidenceIds || []).join(','))}</strong>：${esc(ei.quote)}</blockquote>`)
      .join('');
    const actionBtns = relActions
      .map((a) => `<button type="button" class="chip-btn jump-action" data-act="${esc(a.apiName)}">⚡ ${esc(a.displayName)}</button>`)
      .join('');

    $('inspector-body').innerHTML = `
      <div><h3>${esc(ot.displayName)}</h3><code>${esc(ot.apiName)}</code></div>
      <div class="muted">主键：<code>${esc(ot.primaryKey)}</code> · 接口：<code>${esc((ot.implementsInterfaces || []).join(', ') || '无')}</code></div>
      <div class="inspector-actions">
        <button type="button" class="btn secondary sm" id="insp-browse-btn">查看实例数据 →</button>
      </div>
      ${actionBtns ? `<h4>关联可执行动作</h4><div class="preset-chips">${actionBtns}</div>` : ''}
      <h4>来源证据</h4>${evHtml || '<p class="muted">无显式段落引用</p>'}
      <h4>属性列表</h4><div>${propsHtml}</div>
    `;

    $('insp-browse-btn').addEventListener('click', () => {
      $('exp-type').value = apiName;
      switchTab('explorer');
    });
    $('inspector-body').querySelectorAll('.jump-action').forEach((btn) => {
      btn.addEventListener('click', () => {
        $('act-select').value = btn.dataset.act;
        renderActionForm();
        switchTab('actions');
      });
    });
  }

  function inspectActionType(apiName) {
    const at = (state.ws.ontology.actionTypes || []).find((a) => a.apiName === apiName);
    if (!at) return;
    const critHtml = (at.submissionCriteria || [])
      .map((sc) => {
        const ev = (sc.evidenceItems || []).map((e) => `[${(e.evidenceIds || []).join(',')}] ${e.quote}`).join('；');
        return `<div class="crit-item"><strong>${esc(sc.criterionId)}</strong>：${esc(sc.failureMessage)}<br><small class="muted">${esc(ev)}</small></div>`;
      })
      .join('');
    const unfHtml = (at.unformalizedCriteria || [])
      .map((u) => `<div class="crit-item fail"><strong>[未形式化]</strong> ${esc(u.text)}<br><small class="muted">${esc(u.reason)}</small></div>`)
      .join('');
    $('inspector-body').innerHTML = `
      <div><h3>${esc(at.displayName)}</h3><code>${esc(at.apiName)}</code></div>
      <h4>提交条件 (Submission Criteria)</h4>${critHtml || '<p class="muted">无</p>'}
      ${unfHtml ? `<h4>无法形式化规则</h4>${unfHtml}` : ''}
    `;
  }

  function renderExplorerTypes() {
    const ots = state.ws.ontology.objectTypes || [];
    $('exp-type').innerHTML = ots.map((o) => `<option value="${esc(o.apiName)}">${esc(o.displayName)} (${esc(o.apiName)})</option>`).join('');
    loadExplorer();
  }

  async function loadExplorer() {
    const otName = $('exp-type').value;
    if (!otName) return;
    const actor = currentActor();
    const roleObj = (state.ws.ontology.roles || []).find((r) => r.roleId === actor.roles[0]);
    $('exp-marking-hint').textContent = roleObj
      ? `持有 Marking：${roleObj.markings?.join(', ') || '无（受限字段自动脱敏）'}`
      : '管理员预览（未脱敏）';

    const params = new URLSearchParams({
      object_type: otName,
      actor_id: actor.actorId,
      roles: actor.roles.join(','),
      q: $('exp-search').value || '',
    });
    const data = await api(`/api/workspaces/${encodeURIComponent(state.wsId)}/objects?${params}`);
    const ot = (state.ws.ontology.objectTypes || []).find((o) => o.apiName === otName);
    const propKeys = Object.keys(ot?.properties || {});
    $('exp-links-wrap').hidden = true;

    if (!data.objects.length) {
      $('exp-table-wrap').innerHTML = '<p class="muted">当前角色无权查看或未匹配到对象。</p>';
      return;
    }

    const header = `<tr><th>PK</th>${propKeys.map((k) => `<th>${esc(ot.properties[k].displayName)}<br><code>${esc(k)}</code></th>`).join('')}<th>导航关系</th></tr>`;
    const rows = data.objects
      .map((obj) => {
        const cells = propKeys
          .map((k) => {
            if (!(k in obj.properties)) return '<td><span class="pill warn">已脱敏</span></td>';
            return `<td>${esc(JSON.stringify(obj.properties[k]).replace(/^"|"$/g, ''))}</td>`;
          })
          .join('');
        const navBtns = (data.navigations || [])
          .map((nav) => `<button type="button" class="btn secondary sm nav-btn" data-pk="${esc(obj.pk)}" data-nav="${esc(nav)}">${esc(nav)}</button>`)
          .join(' ');
        return `<tr><td><code>${esc(obj.pk)}</code><br><small class="muted">v${obj.version}</small></td>${cells}<td>${navBtns}</td></tr>`;
      })
      .join('');
    $('exp-table-wrap').innerHTML = `<table><thead>${header}</thead><tbody>${rows}</tbody></table>`;

    $('exp-table-wrap').querySelectorAll('.nav-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const a = currentActor();
        const lp = new URLSearchParams({ actor_id: a.actorId, roles: a.roles.join(',') });
        const linked = await api(
          `/api/workspaces/${encodeURIComponent(state.wsId)}/objects/${encodeURIComponent(otName)}/${encodeURIComponent(btn.dataset.pk)}/links/${encodeURIComponent(btn.dataset.nav)}?${lp}`
        );
        $('exp-links-wrap').hidden = false;
        $('exp-links-wrap').innerHTML = `<h4>${esc(otName)}(${esc(btn.dataset.pk)}) → ${esc(btn.dataset.nav)}（${linked.objects.length} 条）</h4><pre>${esc(JSON.stringify(linked.objects, null, 2))}</pre>`;
      });
    });
  }

  function renderActionsTab() {
    const actions = state.ws.ontology.actionTypes || [];
    $('act-select').innerHTML = actions.map((a) => `<option value="${esc(a.apiName)}">${esc(a.displayName)} (${esc(a.apiName)})</option>`).join('');
    if (state.selectedAction) $('act-select').value = state.selectedAction;
    renderActionForm();
    loadProposals();
  }

  function renderActionForm() {
    const apiName = $('act-select').value;
    state.selectedAction = apiName;
    const at = (state.ws.ontology.actionTypes || []).find((a) => a.apiName === apiName);
    if (!at) return;
    if (!$('tab-actions').hidden) inspectActionType(apiName);
    $('act-result').hidden = true;

    const fields = Object.entries(at.parameters || {}).map(([pid, p]) => {
      const reqTag = p.required === false ? '（可选）' : ' *';
      const refMatch = /^objectReference<([A-Za-z0-9]+)>$/.exec(p.dataType);
      if (refMatch) {
        const objs = state.objectsCache[refMatch[1]] || [];
        const opts = objs.map((o) => {
          const tp = (state.ws.ontology.objectTypes || []).find((x) => x.apiName === refMatch[1])?.titleProperty;
          const label = tp && o.properties[tp] ? `${o.pk} - ${o.properties[tp]}` : o.pk;
          return `<option value="${esc(o.pk)}">${esc(label)}</option>`;
        }).join('');
        return `<div class="field-group"><label>${esc(p.displayName)} (<code>${esc(pid)}</code>)${reqTag}</label><select data-param="${esc(pid)}" data-type="${esc(p.dataType)}">${opts}</select></div>`;
      }
      if (p.allowedValues?.length) {
        const opts = p.allowedValues.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
        return `<div class="field-group"><label>${esc(p.displayName)} (<code>${esc(pid)}</code>)${reqTag}</label><select data-param="${esc(pid)}" data-type="${esc(p.dataType)}">${opts}</select></div>`;
      }
      return `<div class="field-group"><label>${esc(p.displayName)} (<code>${esc(pid)}: ${esc(p.dataType)}</code>)${reqTag}</label><input type="text" data-param="${esc(pid)}" data-type="${esc(p.dataType)}" value="${esc(p.default ?? '')}"></div>`;
    });
    $('act-form').innerHTML = fields.join('');
  }

  function collectActionParams() {
    const out = {};
    $('act-form').querySelectorAll('[data-param]').forEach((el) => {
      const pid = el.dataset.param;
      const dt = el.dataset.type;
      const raw = el.value;
      if (raw === '') return;
      if (dt === 'integer' || dt === 'long') out[pid] = Number.parseInt(raw, 10);
      else if (dt === 'double') out[pid] = Number.parseFloat(raw);
      else if (dt === 'boolean') out[pid] = raw === 'true';
      else out[pid] = raw;
    });
    return out;
  }

  async function callAction(endpoint) {
    showError('');
    const apiName = $('act-select').value;
    const actor = currentActor();
    const res = await api(
      `/api/workspaces/${encodeURIComponent(state.wsId)}/actions/${encodeURIComponent(apiName)}/${endpoint}`,
      { actorId: actor.actorId, roles: actor.roles, parameters: collectActionParams() }
    );
    if (endpoint === 'propose') {
      renderActionResult(res.validation, `已提交人工审批提议：${res.proposalId}（状态：${res.status}）`);
      await loadProposals();
    } else {
      renderActionResult(res);
      if (endpoint === 'apply' && res.allowed) {
        for (const ot of state.ws.ontology.objectTypes || []) {
          const objRes = await api(`/api/workspaces/${encodeURIComponent(state.wsId)}/objects?object_type=${encodeURIComponent(ot.apiName)}`);
          state.objectsCache[ot.apiName] = objRes.objects;
        }
        await loadAudit();
      }
    }
  }

  function renderActionResult(res, banner) {
    $('act-result').hidden = false;
    const badge = res.allowed ? '<span class="pill ok">通过</span>' : `<span class="pill fail">拦截 (${esc(res.failureKind)})</span>`;
    const crits = (res.criterionResults || [])
      .map((c) => `<div class="crit-item ${c.passed ? 'ok' : 'fail'}">${c.passed ? '✓' : '✗'} <strong>${esc(c.criterionId)}</strong>：${esc(c.failureMessage)}<br><small class="muted">${esc(c.explanation?.summary || '')}</small></div>`)
      .join('');
    const edits = res.edits?.length ? `<h4>状态变更 (${res.edits.length})</h4><pre>${esc(JSON.stringify(res.edits, null, 2))}</pre>` : '';
    const errs = res.errors?.length ? `<p class="muted">错误信息：${esc(res.errors.join('；'))}</p>` : '';
    $('act-result').innerHTML = `${banner ? `<p><strong>${esc(banner)}</strong></p>` : ''}<div>执行模式：<code>${esc(res.mode)}</code> ${badge}</div>${errs}${crits}${edits}`;
  }

  async function loadProposals() {
    const data = await api(`/api/workspaces/${encodeURIComponent(state.wsId)}/proposals`);
    if (!data.proposals.length) {
      $('act-proposals').innerHTML = '<p class="muted">暂无审批提议。</p>';
      return;
    }
    $('act-proposals').innerHTML = data.proposals
      .map((p) => `<div class="crit-item"><strong>${esc(p.proposalId)}</strong> · <code>${esc(p.actionApiName)}</code> · 状态：<span class="pill">${esc(p.status)}</span>
        ${p.status === 'PENDING' ? `<button type="button" class="btn primary sm approve-btn" data-id="${esc(p.proposalId)}">批准执行</button>` : ''}
        <pre>${esc(JSON.stringify(p.parameters))}</pre></div>`)
      .join('');
    $('act-proposals').querySelectorAll('.approve-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const a = currentActor();
        const res = await api(`/api/workspaces/${encodeURIComponent(state.wsId)}/proposals/${encodeURIComponent(btn.dataset.id)}/approve`, {
          approverId: a.actorId, roles: a.roles,
        });
        renderActionResult(res, `提议 ${btn.dataset.id} 已批准并执行`);
        await loadProposals();
        await loadAudit();
      });
    });
  }

  function renderAgentPresets() {
    const ontName = state.ws.ontology.apiName;
    const presets = PRESETS_BY_ONTOLOGY[ontName] || [
      { label: '概览当前本体', goal: '列出当前本体里有哪些对象类型和可执行动作。' },
    ];
    $('agent-presets').innerHTML = presets
      .map((p, i) => `<button type="button" class="chip-btn preset-btn" data-idx="${i}">${esc(p.label)}</button>`)
      .join('');
    $('agent-presets').querySelectorAll('.preset-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        $('agent-goal').value = presets[Number(btn.dataset.idx)].goal;
      });
    });
  }

  function renderGovernanceTab() {
    const unf = state.ws.unformalizedCriteria || [];
    $('gov-unformalized').innerHTML = unf.length
      ? unf.map((u) => `<div class="crit-item fail"><strong>${esc(u.actionDisplayName)} (${esc(u.actionApiName)})</strong>：${esc(u.text)}<br><small class="muted">原因：${esc(u.reason)}</small></div>`).join('')
      : '<p class="muted">无未形式化规则。</p>';

    const mappings = state.ws.mappings || [];
    $('gov-mappings').innerHTML = mappings.length
      ? `<table><thead><tr><th>ObjectType</th><th>源表</th><th>主键列</th><th>字段映射</th></tr></thead><tbody>${mappings
          .map((m) => `<tr><td><code>${esc(m.objectType)}</code></td><td><code>${esc(m.table)}</code></td><td><code>${esc(m.primaryKeyColumn)}</code></td><td><code>${esc(JSON.stringify(m.propertyMappings))}</code></td></tr>`)
          .join('')}</tbody></table>`
      : '<p class="muted">当前工作空间未提供数据表映射。</p>';

    const cqs = state.ws.cqs || [];
    $('gov-cqs').innerHTML = cqs.length
      ? `<table><thead><tr><th>CQ</th><th>类别</th><th>问题</th></tr></thead><tbody>${cqs
          .map((q) => `<tr><td><code>${esc(q.cqId)}</code></td><td><span class="pill">${esc(q.kind)}</span></td><td>${esc(q.question)}</td></tr>`)
          .join('')}</tbody></table>`
      : '<p class="muted">无 CQ。</p>';
  }

  async function loadAudit() {
    if (!state.wsId) return;
    const data = await api(`/api/workspaces/${encodeURIComponent(state.wsId)}/audit`);
    $('audit-chain-badge').className = `pill ${data.chainValid ? 'ok' : 'fail'}`;
    $('audit-chain-badge').textContent = data.chainValid
      ? `SHA-256 审计链完整（${data.records.length} 条）`
      : `审计链异常：${data.chainErrors.join('; ')}`;
    $('m-aud').textContent = `${state.ws?.metrics?.calls ?? 0} / ${data.records.length}`;
    $('audit-list').innerHTML = data.records.length
      ? data.records
          .map((r) => `<div class="audit-item">
            <div><span class="pill ${r.passed ? 'ok' : 'fail'}">${r.passed ? '通过' : '拦截'}</span>
            <strong>${esc(r.actionApiName)}</strong> · 操作人 <code>${esc(r.actorId)}</code> (${esc(r.roles.join(','))}) · <small class="muted">${esc(r.timestamp)}</small></div>
            <div><small class="muted">hash: <code>${esc(r.hash.slice(0, 16))}...</code> · prev: <code>${esc(r.prevHash.slice(0, 16))}</code></small></div>
            ${r.errors?.length ? `<div class="muted">错误：${esc(r.errors.join('；'))}</div>` : ''}
          </div>`)
          .join('')
      : '<p class="muted">尚未执行过动作，暂无审计记录。</p>';
  }

  function renderIngestedSummary() {
    const names = state.ingestedSources || [];
    const tableKeys = Object.keys(state.ingestedTables || {});
    $('btn-clear-files').hidden = !names.length && !tableKeys.length;
    if (!names.length && !tableKeys.length) {
      $('ingested-summary').textContent = '';
      return;
    }
    const tblPart = tableKeys.length ? ` · 识别数据表 ${tableKeys.length} 张（${tableKeys.join(', ')}）` : '';
    $('ingested-summary').textContent = `已解析 ${names.length} 个文件：${names.join(', ')}${tblPart}`;
  }

  function clearIngestedFiles() {
    state.ingestedTables = {};
    state.ingestedSources = [];
    if ($('build-files')) $('build-files').value = '';
    renderIngestedSummary();
  }

  async function ingestSelectedFiles(fileList) {
    if (!fileList || !fileList.length) return;
    showError('');
    const form = new FormData();
    Array.from(fileList).forEach((f) => form.append('files', f));
    form.append('baseText', $('build-text').value || '');
    const res = await fetch('/api/ingest', { method: 'POST', body: form });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail));
    }
    const cur = $('build-text').value.trim();
    const added = (data.text || '').trim();
    $('build-text').value = cur && added ? `${cur}\n\n${added}` : (added || cur);
    state.ingestedTables = { ...state.ingestedTables, ...(data.tables || {}) };
    const seen = new Set(state.ingestedSources || []);
    (data.sources || []).forEach((s) => seen.add(typeof s === 'string' ? s : s.name));
    state.ingestedSources = Array.from(seen);
    if ($('build-files')) $('build-files').value = '';
    renderIngestedSummary();
  }

  async function loadBuildExample() {
    clearIngestedFiles();
    const domain = $('build-domain').value;
    if (domain === 'gpu_lab') {
      $('build-text').value = GPU_SAMPLE_TEXT;
      $('build-api-name').value = 'gpu-cluster-lab';
      $('build-mode').value = 'live';
      return;
    }
    const data = await api(`/api/examples/${encodeURIComponent(domain)}`);
    $('build-text').value = data.text;
    $('build-api-name').value = `${domain.replace(/_/g, '-')}-demo`;
  }

  async function submitBuild() {
    showError('');
    $('btn-run-build').disabled = true;
    try {
      const res = await api('/api/build', {
        apiName: $('build-api-name').value.trim() || 'custom-ontology',
        displayName: $('build-api-name').value.trim() || '新建本体',
        text: $('build-text').value,
        tables: state.ingestedTables || {},
        mode: $('build-mode').value,
        benchmarkDomain: $('build-domain').value === 'gpu_lab' ? 'trade_orders' : $('build-domain').value,
        provider: $('build-provider').value || null,
        model: $('build-model').value.trim() || null,
        apiKey: $('build-api-key').value.trim() || null,
      });
      $('build-api-key').value = '';
      await refreshWorkspaces(res.id);
      switchPage('model');
    } catch (e) {
      showError(e.message);
    } finally {
      $('btn-run-build').disabled = false;
    }
  }

  async function runAgent() {
    showError('');
    const goal = $('agent-goal').value.trim();
    if (!goal) {
      showError('请输入 Agent 任务目标');
      return;
    }
    $('btn-agent-run').disabled = true;
    try {
      const actor = currentActor();
      const res = await api(`/api/workspaces/${encodeURIComponent(state.wsId)}/agent`, {
        goal,
        actorId: actor.actorId,
        roles: actor.roles,
        provider: $('build-provider').value || 'qianwen',
        model: $('build-model').value.trim() || 'deepseek-v4.1-flash',
        apiKey: $('build-api-key').value.trim() || null,
      });
      $('agent-result').hidden = false;
      const stepsHtml = (res.steps || [])
        .map((s) => {
          const calls = (s.toolCalls || [])
            .map((c) => `<div class="crit-item"><code>${esc(c.name)}</code>(${esc(JSON.stringify(c.arguments))})<pre>${esc(JSON.stringify(c.result, null, 2))}</pre></div>`)
            .join('');
          return `<div><strong>Step ${s.step}</strong>${calls}</div>`;
        })
        .join('');
      $('agent-result').innerHTML = `<div><strong>Agent 回答：</strong>${esc(res.answer)}</div><div class="muted" style="margin-top:6px">工具调用 ${res.toolCallsCount} 次 · 执行 ${res.appliedActions.length} 次 · 拦截 ${res.blockedActions.length} 次 · 提议 ${res.proposals.length} 次</div>${stepsHtml}`;
      await loadAudit();
    } catch (e) {
      showError(e.message);
    } finally {
      $('btn-agent-run').disabled = false;
    }
  }

  document.querySelectorAll('.side-nav button').forEach((b) =>
    b.addEventListener('click', () => switchPage(b.dataset.page))
  );
  document.querySelectorAll('#tabs button').forEach((b) =>
    b.addEventListener('click', () => switchTab(b.dataset.tab))
  );
  if ($('btn-ws-new')) $('btn-ws-new').addEventListener('click', () => switchPage('input'));
  $('actor-role').addEventListener('change', () => {
    if (!$('tab-explorer').hidden) loadExplorer();
  });
  $('exp-type').addEventListener('change', loadExplorer);
  $('btn-exp-refresh').addEventListener('click', loadExplorer);
  $('act-select').addEventListener('change', renderActionForm);
  $('btn-act-validate').addEventListener('click', () => callAction('validate').catch((e) => showError(e.message)));
  $('btn-act-apply').addEventListener('click', () => callAction('apply').catch((e) => showError(e.message)));
  $('btn-act-propose').addEventListener('click', () => callAction('propose').catch((e) => showError(e.message)));
  $('btn-audit-refresh').addEventListener('click', () => loadAudit().catch((e) => showError(e.message)));
  $('btn-goto-build').addEventListener('click', () => switchPage('input'));
  $('btn-load-example').addEventListener('click', () => loadBuildExample().catch((e) => showError(e.message)));
  $('build-domain').addEventListener('change', () => loadBuildExample().catch((e) => showError(e.message)));
  if ($('btn-settings-to-model')) $('btn-settings-to-model').addEventListener('click', () => switchPage('model'));
  if ($('btn-settings-to-input')) $('btn-settings-to-input').addEventListener('click', () => switchPage('input'));
  $('btn-run-build').addEventListener('click', submitBuild);
  $('build-files').addEventListener('change', (e) => ingestSelectedFiles(e.target.files).catch((err) => showError(err.message)));
  $('btn-clear-files').addEventListener('click', clearIngestedFiles);
  $('btn-agent-run').addEventListener('click', runAgent);
  $('btn-collapse-sidebar').addEventListener('click', () => {
    document.querySelector('.workbench').classList.add('sidebar-collapsed');
    syncCollapseButtons();
  });
  $('btn-expand-sidebar').addEventListener('click', () => {
    document.querySelector('.workbench').classList.remove('sidebar-collapsed');
    syncCollapseButtons();
  });
  $('btn-toggle-inspector').addEventListener('click', () => {
    $('model-layout').classList.add('inspector-collapsed');
    syncCollapseButtons();
  });
  $('btn-expand-inspector').addEventListener('click', () => {
    $('model-layout').classList.remove('inspector-collapsed');
    syncCollapseButtons();
  });
  $('error-close').addEventListener('click', () => showError(''));
  $('btn-download-json').addEventListener('click', () => {
    if (!state.ws) return;
    const blob = new Blob([JSON.stringify(state.ws.ontology, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${state.ws.ontology.apiName}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  });

  refreshWorkspaces().then(loadBuildExample).catch((e) => showError(e.message));
})();
