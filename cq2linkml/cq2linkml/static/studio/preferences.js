/* Persist display/provider preferences only; never credentials or task bodies. */
'use strict';
var StudioPreferences = (() => {
  const SETTINGS = 'ontology-studio-ui-v2';
  const CURRENT_RUN = 'ontology-studio-current-run';
  const providerFields = ['id', 'name', 'protocol', 'baseUrl', 'model'];

  function snapshot(prefs) {
    return {
      theme: prefs.theme, sidebar: prefs.sidebar, defaultId: prefs.defaultId,
      cqCount: prefs.cqCount, resultLanguage: prefs.resultLanguage,
      providers: prefs.providers.map(({id, name, protocol, baseUrl, model}) =>
        ({id, name, protocol, baseUrl, model})),
    };
  }

  function createStore(storage) {
    function load(defaults) {
      const prefs = snapshot(defaults);
      try {
        const old = JSON.parse(storage.getItem(SETTINGS)
          || storage.getItem('ontology-claude-demo-v1') || 'null');
        if (!old) return prefs;
        if (['light', 'dark', 'system'].includes(old.theme)) prefs.theme = old.theme;
        if (typeof old.sidebar === 'boolean') prefs.sidebar = old.sidebar;
        if (['zh', 'en'].includes(old.resultLanguage)) prefs.resultLanguage = old.resultLanguage;
        if (Number.isInteger(old.cqCount) && old.cqCount >= 1 && old.cqCount <= 30) prefs.cqCount = old.cqCount;
        if (Array.isArray(old.providers)) {
          const valid = old.providers.filter(p => p && providerFields.every(key => typeof p[key] === 'string'));
          if (valid.length) prefs.providers = snapshot({...prefs, providers: valid}).providers;
        }
        if (prefs.providers.some(p => p.id === old.defaultId)) prefs.defaultId = old.defaultId;
      } catch { /* Corrupt or unavailable storage uses independent defaults. */ }
      return prefs;
    }

    function save(prefs) {
      try { storage.setItem(SETTINGS, JSON.stringify(snapshot(prefs))); } catch { /* Private storage may be unavailable. */ }
    }

    function rememberRun(id) {
      try {
        if (id) storage.setItem(CURRENT_RUN, id);
        else storage.removeItem(CURRENT_RUN);
        storage.removeItem('lastResult');
        storage.removeItem('lastRunId');
      } catch { /* In-memory task navigation still works. */ }
    }

    function lastRunId() {
      try { return storage.getItem(CURRENT_RUN) || storage.getItem('lastRunId'); }
      catch { return null; }
    }
    return {load, save, rememberRun, lastRunId};
  }
  return {createStore};
})();
if (typeof module !== 'undefined') module.exports = StudioPreferences;
