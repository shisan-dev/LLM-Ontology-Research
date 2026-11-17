/* OntologyAgent Workbench client (Palantir Objects / Links / Actions / Audit / Evidence). */
(() => {
  const state = {
    workspaces: [],
    wsId: null,
    ws: null,
    selectedType: null,
    selectedAction: null,
    objectsCache: {},
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');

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

  function switchPage(page) {
    $('page-model').hidden = page !== 'model';
    $('page-input').hidden = page !== 'input';
    document.querySelectorAll('.side-nav button').forEach((b) => {
      b.classList.toggle('active', b.dataset.page === page);
    });
    $('topbar-title').textContent = page === 'model' ? '本体运行工作台' : '文档构建新本体';
  }

  function switchTab(tab) {
    document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    ['graph', 'explorer', 'actions', 'agent', 'governance', 'audit', 'json'].forEach((t) => {
      $(`tab-${t}`).hidden = t !== tab;
    });
    if (tab === 'explorer') loadExplorer();
    if (tab === 'audit') loadAudit();
  }

  async function refreshWorkspaces(selectId) {
    const data = await api('/api/workspaces');
    state.workspaces = data.workspaces;
    const sel = $('ws-select');
    sel.innerHTML = state.workspaces
      .map((w) => `<option value="${esc(w.id)}">${esc(w.title)} (${w.objectTypes}类 / ${w.actionTypes}动作)</option>`)
      .join('');
    const target = selectId || state.wsId || state.workspaces[0]?.id;
    if (target) {
      sel.value = target;
      await loadWorkspace(target);
    }
  }

  async function loadWorkspace(wsId) {
    showError('');
    state.wsId = wsId;
    state.ws = await api(`/api/workspaces/${encodeURIComponent(wsId)}`);
    const ont = state.ws.ontology;

    $('ws-title').textContent = state.ws.title;
    $('ws-subtitle').textContent = `${ont.description || ''} · apiName: ${ont.apiName} · v${ont.version}`;
    $('mode-pill').textContent = state.ws.mode;

    // Populate roles selector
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

    // Metrics bar
    const totalCrit = (ont.actionTypes || []).reduce((n, a) => n + (a.submissionCriteria || []).length, 0);
    $('m-sem').textContent = `${(ont.objectTypes || []).length} / ${(ont.linkTypes || []).length}`;
    $('m-kin').textContent = `${(ont.actionTypes || []).length} / ${totalCrit}`;
    $('m-unf').textContent = String((state.ws.unformalizedCriteria || []).length);
    $('m-aud').textContent = `${state.ws.metrics?.calls ?? 0} 次`;

    // Pre-cache object PKs for Action form objectReference dropdowns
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
    renderGovernanceTab();
    $('json-pre').textContent = JSON.stringify(ont, null, 2);
    if (state.selectedType) inspectObjectType(state.selectedType);
    await loadAudit();
  }

  function renderGraph() {
    const ont = state.ws.ontology;
    const ots = ont.objectTypes || [];
    const lts = ont.linkTypes || [];
    const cols = 3;
    const w = 820;
    const rows = Math.max(1, Math.ceil(ots.length / cols));
    const h = Math.max(440, rows * 145 + 70);
    const pos = {};
    ots.forEach((ot, i) => {
      const col = i % cols;
      const row = Math.floor(i / cols);
      pos[ot.apiName] = { x: 145 + col * 265, y: 85 + row * 145 };
    });

    const edgesSvg = lts
      .map((lt) => {
        const a = pos[lt.sourceObjectType];
        const b = pos[lt.targetObjectType];
        if (!a || !b) return '';
        const mx = (a.x + b.x) / 2;
        const my = (a.y + b.y) / 2;
        return `<g>
          <line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="#9db5c0" stroke-width="1.5"/>
          <rect x="${mx - 58}" y="${my - 11}" width="116" height="22" rx="6" fill="#f2f7f5" stroke="#d5e2df"/>
          <text x="${mx}" y="${my + 4}" text-anchor="middle" class="edge-label">${esc(lt.forwardName)} (${esc(lt.cardinality.replace(/_/g, ':').replace('ONE', '1').replace('MANY', 'N'))})</text>
        </g>`;
      })
      .join('');

    const nodesSvg = ots
      .map((ot) => {
        const p = pos[ot.apiName];
        const sel = state.selectedType === ot.apiName ? 'selected' : '';
        return `<g class="graph-node ${sel}" data-ot="${esc(ot.apiName)}" tabindex="0">
          <rect x="${p.x - 95}" y="${p.y - 34}" width="190" height="68" rx="14"/>
          <text x="${p.x - 80}" y="${p.y - 6}" class="node-title">${esc(ot.displayName)}</text>
          <text x="${p.x - 80}" y="${p.y + 15}" class="node-sub">${esc(ot.apiName)} · PK: ${esc(ot.primaryKey)}</text>
        </g>`;
      })
      .join('');

    $('graph-canvas').innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Palantir 本体关系图">${edgesSvg}${nodesSvg}</svg>`;
    $('graph-canvas').querySelectorAll('.graph-node').forEach((g) => {
      g.addEventListener('click', () => {
        state.selectedType = g.dataset.ot;
        renderGraph();
        inspectObjectType(g.dataset.ot);
      });
    });
  }

  function inspectObjectType(apiName) {
    const ot = (state.ws.ontology.objectTypes || []).find((o) => o.apiName === apiName);
    if (!ot) return;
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
    $('inspector-body').innerHTML = `
      <div><h3>${esc(ot.displayName)}</h3><code>${esc(ot.apiName)}</code><p class="muted">${esc(ot.rid || '')}</p></div>
      <div class="muted">主键：<code>${esc(ot.primaryKey)}</code> · 接口：<code>${esc((ot.implementsInterfaces || []).join(', ') || '无')}</code></div>
      <h4>来源证据</h4>${evHtml || '<p class="muted">无显式段落引用</p>'}
      <h4>属性列表</h4><div>${propsHtml}</div>
    `;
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
      <div><h3>${esc(at.displayName)}</h3><code>${esc(at.apiName)}</code><p class="muted">${esc(at.rid || '')}</p></div>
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
          .map((nav) => `<button type="button" class="btn secondary nav-btn" data-pk="${esc(obj.pk)}" data-nav="${esc(nav)}">${esc(nav)}</button>`)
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
    inspectActionType(apiName);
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
        // Refresh cached objects & audit log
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
        ${p.status === 'PENDING' ? `<button type="button" class="btn primary approve-btn" data-id="${esc(p.proposalId)}">批准执行</button>` : ''}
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

  function renderGovernanceTab() {
    const mappings = state.ws.mappings || [];
    $('gov-mappings').innerHTML = mappings.length
      ? `<table><thead><tr><th>ObjectType</th><th>源表</th><th>主键列</th><th>字段映射</th></tr></thead><tbody>${mappings
          .map((m) => `<tr><td><code>${esc(m.objectType)}</code></td><td><code>${esc(m.table)}</code></td><td><code>${esc(m.primaryKeyColumn)}</code></td><td><code>${esc(JSON.stringify(m.propertyMappings))}</code></td></tr>`)
          .join('')}</tbody></table>`
      : '<p class="muted">当前工作空间未提供数据表映射。</p>';

    const unf = state.ws.unformalizedCriteria || [];
    $('gov-unformalized').innerHTML = unf.length
      ? unf.map((u) => `<div class="crit-item fail"><strong>${esc(u.actionDisplayName)} (${esc(u.actionApiName)})</strong>：${esc(u.text)}<br><small class="muted">原因：${esc(u.reason)}</small></div>`).join('')
      : '<p class="muted">无未形式化规则。</p>';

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

  async function loadBuildExample() {
    const domain = $('build-domain').value;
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
        mode: $('build-mode').value,
        benchmarkDomain: $('build-domain').value,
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
        provider: $('build-provider').value || 'aliyun',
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

  // Event bindings
  document.querySelectorAll('.side-nav button').forEach((b) =>
    b.addEventListener('click', () => switchPage(b.dataset.page))
  );
  document.querySelectorAll('#tabs button').forEach((b) =>
    b.addEventListener('click', () => switchTab(b.dataset.tab))
  );
  $('ws-select').addEventListener('change', (e) => loadWorkspace(e.target.value));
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
  $('build-mode').addEventListener('change', () => {
    $('live-key-row').hidden = $('build-mode').value !== 'live';
  });
  $('btn-run-build').addEventListener('click', submitBuild);
  $('btn-agent-run').addEventListener('click', runAgent);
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

  // Initial load
  refreshWorkspaces().then(loadBuildExample).catch((e) => showError(e.message));
})();
