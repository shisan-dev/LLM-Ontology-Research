/* Shared JSON transport. Keys remain in the caller's request memory. */
'use strict';
var StudioAPI = (() => {
  function createClient(fetchImpl) {
    async function request(url, options = {}) {
      const response = await fetchImpl(url, options);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof data.detail === 'string'
          ? data.detail : `请求失败（${response.status}）`;
        const error = new Error(detail);
        error.status = response.status;
        throw error;
      }
      return data;
    }
    return {request};
  }
  return {createClient};
})();
if (typeof module !== 'undefined') module.exports = StudioAPI;
