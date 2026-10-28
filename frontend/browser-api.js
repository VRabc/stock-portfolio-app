// Browser polyfill: provides window.api when not running in Electron
// Only loads if window.api is not already defined (Electron preload sets it)
(function() {
  if (typeof window.api !== 'undefined') return;

  var API_BASE = 'http://127.0.0.1:5800/api';

  // 统一 fetch 包装：非 2xx + 非成功标记 → 打印错误
  function apiFetch(url, options) {
    return fetch(url, options).then(function(resp) {
      return resp.json().then(function(data) {
        if (data && data.error) {
          console.error('[API Error]', data.code, data.message);
        }
        return data;
      });
    }).catch(function(e) {
      console.error('[API Connection Error]', e.message);
      return { error: true, code: 'NETWORK_ERROR', message: '无法连接后端服务，请确认后端已启动' };
    });
  }

  function apiGet(url) { return apiFetch(url); }

  function apiPost(url, data) {
    return apiFetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
  }

  function apiPut(url, data) {
    return apiFetch(url, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
  }

  function apiDelete(url) {
    return apiFetch(url, { method: 'DELETE' });
  }

  window.api = {
    getAccounts: function() { return apiGet(API_BASE + '/accounts'); },
    addAccount: function(data) { return apiPost(API_BASE + '/accounts', data); },
    deleteAccount: function(id) { return apiDelete(API_BASE + '/accounts/' + id); },
    updateAccount: function(id, data) { return apiPut(API_BASE + '/accounts/' + id, data); },

    getHoldings: function(accountId) {
      var url = accountId ? API_BASE + '/holdings?account_id=' + accountId : API_BASE + '/holdings';
      return apiGet(url);
    },
    addHolding: function(data) { return apiPost(API_BASE + '/holdings', data); },
    updateHolding: function(id, data) { return apiPut(API_BASE + '/holdings/' + id, data); },
    deleteHolding: function(id) { return apiDelete(API_BASE + '/holdings/' + id); },

    refreshPrices: function() { return apiPost(API_BASE + '/refresh-prices'); },
    getStock: function(code) { return apiGet(API_BASE + '/stock/' + code); },
    searchStock: function(keyword) { return apiGet(API_BASE + '/search?q=' + encodeURIComponent(keyword)); },
    getStockHistory: function(code, date) {
      return apiGet(API_BASE + '/stock/' + encodeURIComponent(code) + '/history-preview?date=' + encodeURIComponent(date));
    },

    getAssetSummary: function(accountId) {
      var url = accountId ? API_BASE + '/asset-summary?account_id=' + accountId : API_BASE + '/asset-summary';
      return apiGet(url);
    },
    getAssetHistory: function(days) {
      return apiGet(API_BASE + '/asset-history?days=' + (days || 30));
    },

    getPositionSummary: function(accountId) {
      var url = accountId ? API_BASE + '/position-summary?account_id=' + accountId : API_BASE + '/position-summary';
      return apiGet(url);
    },

    getCash: function(accountId) {
      var url = accountId ? API_BASE + '/cash?account_id=' + accountId : API_BASE + '/cash';
      return apiGet(url);
    },
    upsertCash: function(data) { return apiPost(API_BASE + '/cash', data); },
    deleteCash: function(accountId, currency) { return apiDelete(API_BASE + '/cash/' + accountId + '/' + currency); },

    // 关注列表
    getWatchlist: function() { return apiGet(API_BASE + '/watchlist'); },
    addWatchlist: function(data) { return apiPost(API_BASE + '/watchlist', data); },
    updateWatchlist: function(id, data) { return apiPut(API_BASE + '/watchlist/' + id, data); },
    deleteWatchlist: function(id) { return apiDelete(API_BASE + '/watchlist/' + id); },

    // 标的跟踪
    getTrackPool: function(accountId) {
      var url = accountId ? API_BASE + '/track/pool?account_id=' + accountId : API_BASE + '/track/pool';
      return apiGet(url);
    },
    addTrackItem: function(data) { return apiPost(API_BASE + '/track/pool', data); },
    updateTrackItem: function(id, data) { return apiPut(API_BASE + '/track/pool/' + id, data); },
    deleteTrackItem: function(id) { return apiDelete(API_BASE + '/track/pool/' + id); },
    refreshTrack: function(data) { return apiPost(API_BASE + '/track/refresh', data || {}); },
    getTrackDetail: function(code, days) {
      return apiGet(API_BASE + '/track/' + encodeURIComponent(code) + '/detail?days=' + (days || 60));
    },
    addTrackThesis: function(code, data) {
      return apiPost(API_BASE + '/track/' + encodeURIComponent(code) + '/thesis', data);
    },
    getTrackRules: function(code, includeDisabled) {
      var q = [];
      if (code) q.push('code=' + encodeURIComponent(code));
      if (includeDisabled) q.push('enabled_only=false');
      return apiGet(API_BASE + '/track/rules' + (q.length ? '?' + q.join('&') : ''));
    },
    addTrackRule: function(data) { return apiPost(API_BASE + '/track/rules', data); },
    updateTrackRule: function(id, data) { return apiPut(API_BASE + '/track/rules/' + id, data); },
    deleteTrackRule: function(id) { return apiDelete(API_BASE + '/track/rules/' + id); },
    getTrackAlerts: function(params) {
      var q = [];
      params = params || {};
      if (params.status) q.push('status=' + encodeURIComponent(params.status));
      if (params.code) q.push('code=' + encodeURIComponent(params.code));
      if (params.limit) q.push('limit=' + params.limit);
      return apiGet(API_BASE + '/track/alerts' + (q.length ? '?' + q.join('&') : ''));
    },
    updateTrackAlert: function(id, data) { return apiPost(API_BASE + '/track/alerts/' + id, data); },
    readAllTrackAlerts: function() { return apiPost(API_BASE + '/track/alerts/read-all'); },
    getTrackRuleMeta: function() { return apiGet(API_BASE + '/track/rule-meta'); },
    // 浏览器模式降级为 Web Notification；未授权时不弹窗（页面内 toast 已提示）
    notify: function(payload) {
      try {
        if (typeof Notification === 'undefined') return Promise.resolve({ ok: false, reason: 'unsupported' });
        var p = payload || {};
        var show = function() { new Notification(p.title || '持仓管家', { body: p.body || '' }); };
        if (Notification.permission === 'granted') { show(); return Promise.resolve({ ok: true }); }
        if (Notification.permission !== 'denied') {
          Notification.requestPermission().then(function(r) { if (r === 'granted') show(); });
        }
      } catch (e) { /* 静默降级 */ }
      return Promise.resolve({ ok: false });
    },
    onNotifyClick: function() { /* 浏览器模式无系统通知点击回传 */ }
  };
})();
