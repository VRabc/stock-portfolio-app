// ========== State Store ==========
var store = (function() {
  var _state = {
    currentAccountId: 'all',
    accounts: [],
    holdings: [],
  };
  var _subscribers = {};
  var _id = 0;

  function setState(path, value) {
    var old = _state[path];
    _state[path] = value;
    if (old !== value) {
      Object.keys(_subscribers).forEach(function(k) {
        if (_subscribers[k].paths.indexOf(path) !== -1) {
          _subscribers[k].fn();
        }
      });
    }
  }

  function subscribe(fn, paths) {
    _id++;
    _subscribers[_id] = { fn: fn, paths: paths };
    return _id;
  }

  function unsubscribe(id) { delete _subscribers[id]; }

  return {
    get state() { return _state; },
    setState: setState,
    subscribe: subscribe,
    unsubscribe: unsubscribe,
  };
})();

// ========== 初始化 ==========
document.addEventListener('DOMContentLoaded', function() {
  loadAccounts();
  loadHoldings();
  loadAssetSummary();
  bindEvents();
});

// ========== 事件绑定 ==========
function bindEvents() {
  // Tab 切换
  document.querySelectorAll('.tab-btn').forEach(function(tab) {
    tab.addEventListener('click', function(e) {
      e.preventDefault();
      switchView(this.dataset.view);
    });
  });

  // 弹窗关闭按钮
  document.querySelectorAll('.close, .btn-cancel').forEach(function(el) {
    el.addEventListener('click', function(e) { closeModal(this.dataset.modal); });
  });

  // 主界面账户列表点击
  var holdingsAccountList = document.getElementById('accountList');
  if (holdingsAccountList) {
    holdingsAccountList.addEventListener('click', function(e) {
      var li = e.target.closest('.account-item');
      if (!li || e.target.classList.contains('account-input')) return;
      switchAccount(li.dataset.id, 'holdings');
    });
  }

  // 仓位管理账户列表点击
  var positionAccountList = document.getElementById('positionAccountList');
  if (positionAccountList) {
    positionAccountList.addEventListener('click', function(e) {
      var li = e.target.closest('.account-item');
      if (!li || e.target.classList.contains('account-input')) return;
      switchAccount(li.dataset.id, 'position');
    });
  }

  // 按钮事件
  document.getElementById('refreshBtn').addEventListener('click', refreshPrices);
  document.getElementById('addAccountBtn').addEventListener('click', function() { openModal('accountModal'); });
  document.getElementById('saveAccountBtn').addEventListener('click', saveAccount);
  document.getElementById('addHoldingBtn').addEventListener('click', function() { prepareHoldingModal(); openModal('holdingModal'); });
  document.getElementById('saveHoldingBtn').addEventListener('click', saveHolding);
  document.getElementById('stockCode').addEventListener('blur', autoFillStockName);
  var stockNameInput = document.getElementById('stockName');
  if (stockNameInput) stockNameInput.addEventListener('blur', autoFillStockCodeForHolding);

  // 隐私锁屏按钮
  document.getElementById('lockUnlockBtn').addEventListener('click', function() { window.lockUnlock(); });
  document.getElementById('lockSetPinBtn').addEventListener('click', function() { window.lockSetupPin(); });

  // 设置相关
  document.getElementById('settingsBtn').addEventListener('click', function() { openSettings(); });
  document.getElementById('changePinBtn').addEventListener('click', function() { openPinModal('change'); });
  document.getElementById('resetPinBtn').addEventListener('click', function() { resetPin(); });
  document.getElementById('savePinBtn').addEventListener('click', savePin);
  document.getElementById('lockEnabled').addEventListener('change', function() { toggleLockEnabled(this.checked); });
  document.getElementById('lockTimeout').addEventListener('change', function() { setLockTimeout(parseInt(this.value)); });

  // 现金管理按钮
  document.getElementById('addCashBtn').addEventListener('click', addCash);
  document.getElementById('cashAmount').addEventListener('keydown', function(e) {
    if (e.key === 'Enter') addCash();
  });

  // 关注列表按钮
  document.getElementById('addWatchlistBtn').addEventListener('click', function() { openModal('watchlistModal'); });
  document.getElementById('saveWatchlistBtn').addEventListener('click', addWatchlist);
  var wlCode = document.getElementById('wlStockCode');
  var wlDate = document.getElementById('wlWatchedAt');
  var wlName = document.getElementById('wlStockName');
  if (wlCode) wlCode.addEventListener('blur', watchlistPreview);
  if (wlDate) wlDate.addEventListener('change', watchlistPreview);
  if (wlName) wlName.addEventListener('blur', autoFillStockCodeForWatchlist);

  // 弹窗内按 Enter 触发保存
  document.getElementById('accountModal').addEventListener('keydown', function(e) {
    if (e.key === 'Enter') saveAccount();
  });
  document.getElementById('holdingModal').addEventListener('keydown', function(e) {
    if (e.key === 'Enter') saveHolding();
  });
}

// ========== 视图切换 ==========
function switchView(view) {
  document.querySelectorAll('.tab-btn').forEach(function(tab) {
    tab.classList.toggle('active', tab.dataset.view === view);
  });

  var holdingsView = document.getElementById('holdingsView');
  var positionView = document.getElementById('positionView');
  var watchlistView = document.getElementById('watchlistView');
  if (holdingsView && positionView) {
    holdingsView.classList.toggle('hidden', view !== 'holdings');
    positionView.classList.toggle('hidden', view !== 'position');
  }
  if (watchlistView) {
    watchlistView.classList.toggle('hidden', view !== 'watchlist');
  }

  if (view === 'position') {
    loadPositionSummaryData();
  } else if (view === 'watchlist') {
    loadWatchlist();
  }
}

// ========== 账户切换（共用） ==========
function switchAccount(accountId, source) {
  store.setState('currentAccountId', accountId);
  updateActiveItem('accountList');
  updateActiveItem('positionAccountList');

  if (source === 'holdings') {
    document.getElementById('currentAccountTitle').textContent =
      accountId === 'all' ? '全部持仓' : (store.state.accounts.find(function(a) { return a.id == accountId; })?.name + ' - 持仓');
    loadHoldings();
    loadAssetSummary();
  } else if (source === 'position') {
    loadPositionSummaryData();
  }
}

function updateActiveItem(listId) {
  var list = document.getElementById(listId);
  if (!list) return;
  list.querySelectorAll('.account-item').forEach(function(item) {
    item.classList.toggle('active', item.dataset.id == store.state.currentAccountId);
  });
}

// ========== 账户相关 ==========
async function loadAccounts() {
  try {
    var data = await window.api.getAccounts();
    store.setState('accounts', data);
    renderAccountList();
  } catch (e) { console.error('加载账户失败', e); }
}

function renderAccountList() {
  renderAccountListView('accountList');
  renderAccountListView('positionAccountList');
}

// ========== 设置面板 ==========
var lockEnabledCheckbox = null;
function openSettings() {
  var enabled = typeof window.getLockEnabled === 'function' ? window.getLockEnabled() : true;
  var timeout = typeof window.getLockTimeout === 'function' ? window.getLockTimeout() : 30000;
  document.getElementById('lockEnabled').checked = enabled;
  document.getElementById('lockTimeout').value = timeout;
  updatePinBadge();
  openModal('settingsModal');
}

function toggleLockEnabled(enabled) {
  localStorage.setItem('app_lock_enabled', enabled ? 'true' : 'false');
  if (!enabled && typeof window.lockNow === 'function') {
    var ls = document.getElementById('lockScreen');
    if (ls && !ls.classList.contains('hidden')) { ls.classList.add('hidden'); }
  }
}

function setLockTimeout(ms) { localStorage.setItem('app_lock_timeout', ms); }

function updatePinBadge() {
  var badge = document.getElementById('pinStatusBadge');
  if (!badge) return;
  var has = !!localStorage.getItem('app_lock_pin');
  badge.textContent = has ? '已设置' : '未设置';
  badge.className = 'pin-badge ' + (has ? 'pin-set' : 'pin-unset');
}

function openPinModal(mode) {
  var title = document.getElementById('pinModalTitle');
  var oldGroup = document.getElementById('oldPinGroup');
  if (mode === 'change' && localStorage.getItem('app_lock_pin')) {
    title.textContent = '修改 PIN';
    oldGroup.style.display = '';
  } else {
    title.textContent = '设置 PIN';
    oldGroup.style.display = 'none';
  }
  document.getElementById('oldPinInput').value = '';
  document.getElementById('newPinInput').value = '';
  document.getElementById('confirmPinInput').value = '';
  document.getElementById('pinModalError').textContent = '';
  openModal('pinModal');
  setTimeout(function() {
    var first = oldGroup.style.display !== 'none' ? 'oldPinInput' : 'newPinInput';
    document.getElementById(first).focus();
  }, 100);
}

async function savePin() {
  var oldGroup = document.getElementById('oldPinGroup');
  var isChange = oldGroup.style.display !== 'none';
  var err = document.getElementById('pinModalError');
  var oldPin = document.getElementById('oldPinInput').value.trim();
  var newPin = document.getElementById('newPinInput').value.trim();
  var confirmPin = document.getElementById('confirmPinInput').value.trim();

  if (isChange) {
    if (!oldPin) { err.textContent = '请输入当前 PIN'; return; }
    var stored = localStorage.getItem('app_lock_pin');
    if (!stored) { err.textContent = '未设置 PIN'; return; }
    var h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(oldPin));
    var oldHash = '';
    new Uint8Array(h).forEach(function(b) { oldHash += b.toString(16).padStart(2, '0'); });
    if (oldHash !== stored) { err.textContent = '当前 PIN 错误'; return; }
  }

  if (!newPin || newPin.length < 4) { err.textContent = '新 PIN 至少 4 位'; return; }
  if (newPin !== confirmPin) { err.textContent = '两次输入不一致'; return; }
  if (newPin.length > 6) { err.textContent = 'PIN 最多 6 位'; return; }

  var h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(newPin));
  var hash = '';
  new Uint8Array(h).forEach(function(b) { hash += b.toString(16).padStart(2, '0'); });
  localStorage.setItem('app_lock_pin', hash);

  closeModal('pinModal');
  showToast('PIN 已更新', 'success');
  updatePinBadge();
}

function resetPin() {
  if (!confirm('确定重置 PIN 码？重置后锁屏保护将关闭。')) return;
  localStorage.removeItem('app_lock_pin');
  localStorage.removeItem('app_lock_cred_id');
  localStorage.setItem('app_lock_enabled', 'false');
  showToast('PIN 已重置', 'success');
  updatePinBadge();
  var ls = document.getElementById('lockScreen');
  if (ls && !ls.classList.contains('hidden')) ls.classList.add('hidden');
}

// ========== 账户列表渲染（含删除按钮） ==========
function renderAccountListView(listId) {
  var list = document.getElementById(listId);
  if (!list) return;

  list.innerHTML = '';

  var allLi = document.createElement('li');
  allLi.className = 'account-item' + (store.state.currentAccountId === 'all' ? ' active' : '');
  allLi.dataset.id = 'all';
  allLi.innerHTML = '<span class="account-name">全部账户</span>';
  list.appendChild(allLi);

  store.state.accounts.forEach(function(acc) {
    var li = document.createElement('li');
    li.className = 'account-item' + (store.state.currentAccountId == acc.id ? ' active' : '');
    li.dataset.id = acc.id;
    li.innerHTML = '<span class="account-name account-editable">' + escHtml(acc.name) + '</span>' +
      '<button class="account-delete-btn" title="删除账户" data-acc-id="' + acc.id + '">×</button>';
    li.querySelector('.account-editable').addEventListener('dblclick', function(e) {
      e.stopPropagation();
      startEditAccountName(e.target, acc, listId);
    });
    li.querySelector('.account-delete-btn').addEventListener('click', function(e) {
      e.stopPropagation();
      deleteAccountAction(acc.id, acc.name);
    });
    list.appendChild(li);
  });

  updateTitleAfterRender(listId);
}

function updateTitleAfterRender(listId) {
  if (listId === 'accountList') {
    if (store.state.currentAccountId !== 'all') {
      var acc = store.state.accounts.find(function(a) { return a.id == store.state.currentAccountId; });
      if (acc) document.getElementById('currentAccountTitle').textContent = acc.name + ' - 持仓';
    } else {
      document.getElementById('currentAccountTitle').textContent = '全部持仓';
    }
  } else if (listId === 'positionAccountList') {
    if (store.state.currentAccountId !== 'all') {
      var acc = store.state.accounts.find(function(a) { return a.id == store.state.currentAccountId; });
      if (acc) document.getElementById('positionAccountTitle').textContent = acc.name + ' - 仓位管理';
    } else {
      document.getElementById('positionAccountTitle').textContent = '全部账户 - 仓位管理';
    }
  }
}

async function deleteAccountAction(id, name) {
  if (!confirm('确定删除账户「' + name + '」及其所有持仓数据？此操作不可撤销。')) return;
  try {
    var result = await window.api.deleteAccount(id);
    if (result && result.success) {
      showToast('账户已删除', 'success');
      if (store.state.currentAccountId == id) {
        store.setState('currentAccountId', 'all');
      }
      await loadAccounts();
      loadHoldings();
      loadAssetSummary();
      loadPositionSummaryData();
    } else {
      showToast(result?.msg || '删除失败', 'error');
    }
  } catch (e) {
    showToast('删除失败', 'error');
  }
}

// ========== 账户行内编辑 ==========
async function startEditAccountName(el, acc, listId) {
  var input = document.createElement('input');
  input.type = 'text';
  input.className = 'account-input';
  input.value = escHtml(acc.name);
  input.style.cssText = 'width:100%;padding:2px 4px;border:1px solid #1890ff;border-radius:4px;font-size:14px;outline:none;';
  el.replaceWith(input);
  input.focus();
  input.select();

  var keyHandler = function(e) {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') { input.value = acc.name; input.blur(); }
  };

  async function save() {
    input.removeEventListener('blur', save);
    input.removeEventListener('keydown', keyHandler);
    var newName = input.value.trim();
    if (!newName || newName === acc.name) {
      renderAccountList();
      return;
    }
    var result = await window.api.updateAccount(acc.id, { name: newName });
    if (result.success) {
      showToast('账户已重命名', 'success');
      await loadAccounts();
      if (store.state.currentAccountId == acc.id) {
        loadHoldings();
        loadPositionSummaryData();
      }
    } else {
      showToast(result.msg || '修改失败', 'error');
      renderAccountList();
    }
  }

  input.addEventListener('blur', save);
  input.addEventListener('keydown', keyHandler);
}

function prepareHoldingModal() {
  var group = document.getElementById('holdingAccountGroup');
  var select = document.getElementById('holdingAccount');
  if (store.state.currentAccountId !== 'all') {
    group.style.display = 'none';
    select.innerHTML = '';
    if (store.state.accounts.length) {
      store.state.accounts.forEach(function(acc) {
        var opt = document.createElement('option');
        opt.value = acc.id;
        opt.textContent = escHtml(acc.name);
        select.appendChild(opt);
      });
    } else {
      var opt = document.createElement('option');
      opt.value = store.state.currentAccountId;
      opt.textContent = '';
      select.appendChild(opt);
    }
    select.value = store.state.currentAccountId;
  } else {
    group.style.display = '';
    select.innerHTML = '<option value="">请选择账户</option>';
    store.state.accounts.forEach(function(acc) {
      select.innerHTML += '<option value="' + acc.id + '">' + escHtml(acc.name) + '</option>';
    });
  }
}

async function saveAccount() {
  var name = document.getElementById('accountName').value.trim();
  var broker = document.getElementById('accountBroker').value.trim();
  if (!name) { showToast('请输入账户名称', 'error'); return; }
  var result = await window.api.addAccount({ name: name, broker: broker });
  if (result.success) {
    closeModal('accountModal');
    document.getElementById('accountName').value = '';
    document.getElementById('accountBroker').value = '';
    showToast('账户添加成功', 'success');
    loadAccounts();
    loadHoldings();
    loadAssetSummary();
  } else {
    showToast(result.msg || '添加失败', 'error');
  }
}

// ========== 持仓相关 ==========
async function loadHoldings() {
  try {
    var accId = store.state.currentAccountId === 'all' ? null : store.state.currentAccountId;
    var data = await window.api.getHoldings(accId);
    store.setState('holdings', data);
    renderHoldings();
  } catch (e) { console.error('加载持仓失败', e); }
}

function escHtml(str) {
  if (!str) return '';
  return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function renderHoldings() {
  var st = store.state;
  var isAll = st.currentAccountId === 'all';
  var chartContainer = document.getElementById('holdingsChartContainer');
  var tableContainer = document.getElementById('holdingsTableContainer');

  if (isAll) {
    chartContainer.classList.remove('hidden');
    tableContainer.classList.add('hidden');
    renderDonutCharts();
  } else {
    chartContainer.classList.add('hidden');
    tableContainer.classList.remove('hidden');
    var accountColHeader = document.getElementById('accountColHeader');
    if (accountColHeader) accountColHeader.style.display = 'none';
    renderHoldingsDetailTable();
  }
}

// ========== 全部账户 → 每账户一张环形图 ==========
function renderDonutCharts() {
  var holdings = store.state.holdings;
  var MARKET_COLORS = { A: '#1890ff', HK: '#fa8c16', US: '#52c41a' };

  var accGroups = {};
  holdings.forEach(function(h) {
    var name = h.account_name;
    if (!accGroups[name]) accGroups[name] = {};
    if (!accGroups[name][h.market]) accGroups[name][h.market] = 0;
    accGroups[name][h.market] += h.market_value_cny || 0;
  });

  var names = Object.keys(accGroups);
  if (!names.length) {
    document.getElementById('holdingsChartContainer').innerHTML =
      '<div style="text-align:center;color:#999;padding:60px 0">暂无持仓数据</div>';
    return;
  }

  var s = 240, cx = 120, cy = 120, r = 90, ir = 45;
  var html = '';

  names.forEach(function(accName) {
    var mkts = accGroups[accName];
    var total = 0;
    var keys = ['A', 'HK', 'US'];
    keys.forEach(function(k) { total += mkts[k] || 0; });
    if (!total) return;

    var startA = -Math.PI / 2;
    var segs = '';

    keys.forEach(function(k) {
      var val = mkts[k] || 0;
      if (val <= 0) return;
      var a = (val / total) * Math.PI * 2;
      var endA = startA + a;
      var x1 = cx + r * Math.cos(startA), y1 = cy + r * Math.sin(startA);
      var x2 = cx + r * Math.cos(endA), y2 = cy + r * Math.sin(endA);
      var ix1 = cx + ir * Math.cos(startA), iy1 = cy + ir * Math.sin(startA);
      var ix2 = cx + ir * Math.cos(endA), iy2 = cy + ir * Math.sin(endA);
      var la = a > Math.PI ? 1 : 0;
      segs += '<path d="M' + x1 + ',' + y1 + ' A' + r + ',' + r + ' 0 ' + la + ',1 ' + x2 + ',' + y2 +
              ' L' + ix2 + ',' + iy2 + ' A' + ir + ',' + ir + ' 0 ' + la + ',0 ' + ix1 + ',' + iy1 +
              ' Z" fill="' + MARKET_COLORS[k] + '" stroke="#fff" stroke-width="2"/>';
      startA = endA;
    });

    function pct(k) { return mkts[k] ? (mkts[k] / total * 100).toFixed(1) : '0'; }

    html += '<div class="chart-card">';
    html += '<h4 class="chart-card-title">' + escHtml(accName) + '</h4>';
    html += '<div class="chart-card-body">';
    html += '<svg width="' + s + '" height="' + s + '" viewBox="0 0 ' + s + ' ' + s + '">';
    html += segs;
    html += '<text x="120" y="115" text-anchor="middle" font-size="12" font-weight="600" fill="#666">总资产</text>';
    html += '<text x="120" y="136" text-anchor="middle" font-size="14" font-weight="700" fill="#1a1a1a">¥' + total.toLocaleString() + '</text>';
    html += '</svg>';
    html += '<div class="chart-card-legend">';
    html += '<div class="chart-card-legend-item"><span class="legend-dot" style="background:#1890ff"></span>A 股 <span class="legend-pct">' + pct('A') + '%</span></div>';
    html += '<div class="chart-card-legend-item"><span class="legend-dot" style="background:#fa8c16"></span>港股 <span class="legend-pct">' + pct('HK') + '%</span></div>';
    html += '<div class="chart-card-legend-item"><span class="legend-dot" style="background:#52c41a"></span>美股 <span class="legend-pct">' + pct('US') + '%</span></div>';
    html += '</div></div></div>';
  });

  document.getElementById('holdingsChartContainer').innerHTML = html;
}

// ========== 具体账户 → 持仓明细表 ==========
function renderHoldingsDetailTable() {
  var holdings = store.state.holdings;
  var tbody = document.getElementById('holdingsBody');
  if (!holdings.length) {
    tbody.innerHTML = '<tr><td colspan="12" class="empty">暂无持仓数据，点击右上角添加</td></tr>';
    return;
  }

  tbody.innerHTML = holdings.map(function(h, idx) {
    var profitClass = h.profit >= 0 ? 'profit-positive' : 'profit-negative';
    var price = h.current_price || '-';
    var marketLabel = { A: 'A股', HK: '港股', US: '美股' }[h.market] || 'A股';
    var currencySymbol = { A: '¥', HK: 'HK$', US: 'US$' }[h.market] || '¥';
    var cnyMarket = h.market_value_cny !== undefined ? h.market_value_cny.toLocaleString() : '-';
    var cnyProfit = h.profit_cny !== undefined ? (h.profit_cny >= 0 ? '+' : '') + h.profit_cny.toFixed(2) : '-';
    var profitRate = h.profit_rate >= 0 ? '+' + h.profit_rate.toFixed(2) : h.profit_rate.toFixed(2);
    return '<tr>' +
      '<td class="num row-index">' + (idx + 1) + '</td>' +
      '<td contenteditable="true" data-field="stock_code" data-id="' + h.id + '">' + escHtml(h.stock_code) + '</td>' +
      '<td>' + escHtml(h.stock_name || '-') + '</td>' +
      '<td style="display:none"></td>' +
      '<td><span class="market-badge market-' + h.market + '">' + marketLabel + '</span></td>' +
      '<td contenteditable="true" data-field="quantity" data-id="' + h.id + '" class="num">' + h.quantity + '</td>' +
      '<td class="num cost-cell">' +
        '<span class="cost-currency">' + currencySymbol + '</span>' +
        '<span contenteditable="true" data-field="cost_price" data-id="' + h.id + '" class="cost-edit-value">' + h.cost_price.toFixed(2) + '</span>' +
      '</td>' +
      '<td class="num">' + (typeof price === 'number' ? currencySymbol + price.toFixed(2) : price) + '</td>' +
      '<td class="num">¥ ' + cnyMarket + '</td>' +
      '<td class="num ' + profitClass + '">¥ ' + cnyProfit + '</td>' +
      '<td class="num ' + profitClass + '">' + profitRate + '%</td>' +
      '<td style="white-space:nowrap;"><button class="action-btn delete" onclick="deleteHolding(' + h.id + ')">删除</button></td>' +
      '</tr>';
  }).join('');

  bindInlineEdit();
}

// ========== 表格内联编辑 ==========
function bindInlineEdit() {
  var editableCells = document.querySelectorAll('[contenteditable="true"]');
  editableCells.forEach(function(cell) {
    cell.addEventListener('blur', async function() {
      var id = parseInt(this.dataset.id);
      var field = this.dataset.field;
      var newValue = this.textContent.trim();
      var oldHolding = store.state.holdings.find(function(h) { return h.id === id; });
      if (!oldHolding) return;

      if (field === 'quantity' || field === 'cost_price') {
        var parsed = parseFloat(newValue);
        if (isNaN(parsed) || parsed <= 0) {
          this.textContent = oldHolding[field];
          showToast('请输入有效数值', 'error');
          return;
        }
        if (parsed === oldHolding[field]) {
          this.classList.remove('cell-saved', 'cell-error');
          return;
        }
        var payload = {};
        payload[field] = parsed;
        await saveInlineField(id, payload, this, oldHolding);
        return;
      }

      if (newValue === String(oldHolding.stock_code)) {
        this.classList.remove('cell-saved', 'cell-error');
        return;
      }
      await saveInlineField(id, { stock_code: newValue }, this, oldHolding);
    });

    cell.addEventListener('keydown', function(e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        this.blur();
      }
      if (e.key === 'Escape') {
        var id = parseInt(this.dataset.id);
        var field = this.dataset.field;
        var oldHolding = store.state.holdings.find(function(h) { return h.id === id; });
        this.textContent = oldHolding ? oldHolding[field] : '';
        this.blur();
      }
    });
  });
}

async function saveInlineField(id, payload, cell, oldHolding) {
  try {
    var result = await window.api.updateHolding(id, payload);
    if (result && result.success) {
      cell.classList.add('cell-saved');
      showToast('已保存', 'success');
      setTimeout(function() { cell.classList.remove('cell-saved'); }, 1500);
      loadHoldings();
      loadAssetSummary();
    } else {
      cell.classList.add('cell-error');
      showToast(result?.msg || '保存失败', 'error');
      var field = Object.keys(payload)[0];
      cell.textContent = oldHolding ? oldHolding[field] : '';
    }
  } catch (e) {
    cell.classList.add('cell-error');
    showToast('保存失败', 'error');
    var field = Object.keys(payload)[0];
    cell.textContent = oldHolding ? oldHolding[field] : '';
  }
}

// ========== 所属账户行内编辑（下拉选择）==========
function bindAccountEdit() {
  var accountCells = document.querySelectorAll('.account-edit-cell');
  accountCells.forEach(function(cell) {
    cell.addEventListener('click', function() {
      if (this.querySelector('select')) return;
      var id = parseInt(this.dataset.id);
      var oldHolding = store.state.holdings.find(function(h) { return h.id === id; });
      if (!oldHolding) return;

      var select = document.createElement('select');
      select.className = 'account-select';
      store.state.accounts.forEach(function(acc) {
        var opt = document.createElement('option');
        opt.value = acc.id;
        opt.textContent = acc.name;
        if (acc.id === oldHolding.account_id) opt.selected = true;
        select.appendChild(opt);
      });
      this.innerHTML = '';
      this.appendChild(select);
      select.focus();

      function saveAccountChange() {
        var newAccountId = parseInt(select.value);
        if (newAccountId === oldHolding.account_id) {
          cell.innerHTML = '<span class="account-name-text">' + escHtml(oldHolding.account_name) + '</span>';
          return;
        }
        window.api.updateHolding(id, { account_id: newAccountId }).then(function(result) {
          if (result && result.success) {
            showToast('所属账户已更新', 'success');
            loadHoldings();
            loadAssetSummary();
          } else {
            showToast(result?.msg || '保存失败', 'error');
            cell.innerHTML = '<span class="account-name-text">' + escHtml(oldHolding.account_name) + '</span>';
          }
        }).catch(function() {
          showToast('保存失败', 'error');
          cell.innerHTML = '<span class="account-name-text">' + escHtml(oldHolding.account_name) + '</span>';
        });
      }

      select.addEventListener('change', saveAccountChange);
      select.addEventListener('blur', function() {});
    });
  });
}

// ========== Toast 通知系统 ==========
function showToast(message, type) {
  type = type || 'info';
  var toast = document.createElement('div');
  toast.className = 'toast toast-' + type;
  toast.textContent = message;
  document.body.appendChild(toast);
  requestAnimationFrame(function() { toast.classList.add('toast-show'); });
  setTimeout(function() {
    toast.classList.remove('toast-show');
    setTimeout(function() { toast.remove(); }, 300);
  }, 2500);
}

// ========== 隐私锁屏系统 ==========
(function() {
  var LOCK_ENABLED_KEY = 'app_lock_enabled';
  var LOCK_TIMEOUT_KEY = 'app_lock_timeout';
  var PIN_KEY = 'app_lock_pin';
  var CRED_ID_KEY = 'app_lock_cred_id';
  var locked = false;
  var timer = null;

  function getLockEnabled() {
    var v = localStorage.getItem(LOCK_ENABLED_KEY);
    return v === null ? true : v === 'true';
  }

  function getLockTimeout() {
    return parseInt(localStorage.getItem(LOCK_TIMEOUT_KEY)) || 30000;
  }

  function hasPin() { return !!localStorage.getItem(PIN_KEY); }

  function supportsBiometric() {
    return window.PublicKeyCredential && typeof window.PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable === 'function';
  }
  var _biometricAvailable = false;
  (async function() {
    try {
      if (supportsBiometric()) {
        _biometricAvailable = await window.PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
      }
    } catch (e) { /* 不支持 */ }
  })();

  async function hashPin(pin) {
    var enc = new TextEncoder();
    var buf = await crypto.subtle.digest('SHA-256', enc.encode(pin));
    var hash = '';
    new Uint8Array(buf).forEach(function(b) { hash += b.toString(16).padStart(2, '0'); });
    return hash;
  }

  function resetIdleTimer() {
    if (locked) return;
    if (timer) clearTimeout(timer);
    if (!getLockEnabled()) return;
    timer = setTimeout(lockScreen, getLockTimeout());
  }

  /* 监听用户活动 */
  document.addEventListener('mousemove', resetIdleTimer);
  document.addEventListener('mousedown', resetIdleTimer);
  document.addEventListener('keydown', resetIdleTimer);
  document.addEventListener('scroll', resetIdleTimer, true);
  document.addEventListener('touchstart', resetIdleTimer);

  function lockScreen() {
    if (locked) return;
    locked = true;
    var ls = document.getElementById('lockScreen');
    var pinForm = document.getElementById('lockPinForm');
    var setupForm = document.getElementById('lockSetupForm');
    var hint = document.getElementById('lockHint');
    var desc = document.getElementById('lockDesc');

    ls.classList.remove('hidden');

    if (_biometricAvailable && hasPin()) {
      pinForm.style.display = '';
      setupForm.style.display = 'none';
      hint.textContent = '长时间未操作，内容已隐藏';
      desc.textContent = '验证指纹或输入 PIN 码解锁';
      document.getElementById('lockPinInput').value = '';
      document.getElementById('lockError').textContent = '';
      setTimeout(function() { tryBiometricUnlock(); }, 300);
      setTimeout(function() { document.getElementById('lockPinInput').focus(); }, 400);
    } else if (hasPin()) {
      pinForm.style.display = '';
      setupForm.style.display = 'none';
      hint.textContent = '长时间未操作，内容已隐藏';
      desc.textContent = '输入 PIN 码解锁';
      document.getElementById('lockPinInput').value = '';
      document.getElementById('lockError').textContent = '';
      setTimeout(function() { document.getElementById('lockPinInput').focus(); }, 100);
    } else {
      pinForm.style.display = 'none';
      setupForm.style.display = '';
      hint.textContent = '隐私保护已开启';
      document.getElementById('lockNewPinInput').value = '';
      document.getElementById('lockConfirmPinInput').value = '';
      document.getElementById('lockSetupError').textContent = '';
      setTimeout(function() { document.getElementById('lockNewPinInput').focus(); }, 100);
    }
  }

  async function tryBiometricUnlock() {
    try {
      var challenge = new Uint8Array(32);
      crypto.getRandomValues(challenge);
      var credential = await navigator.credentials.get({
        publicKey: {
          challenge: challenge,
          timeout: 15000,
          userVerification: 'required',
          rpId: window.location.hostname || 'localhost',
        }
      });
      if (credential) doUnlock();
    } catch (e) { /* 用户取消或失败 → 让用户用 PIN */ }
  }

  async function unlock() {
    var input = document.getElementById('lockPinInput');
    var err = document.getElementById('lockError');
    var pin = input.value.trim();
    if (!pin) { err.textContent = '请输入 PIN 码'; return; }
    var stored = localStorage.getItem(PIN_KEY);
    if (!stored) { err.textContent = '未设置 PIN 码'; return; }
    var h = await hashPin(pin);
    if (h !== stored) { err.textContent = 'PIN 码错误'; input.value = ''; input.focus(); return; }
    doUnlock();
  }

  async function setupPin() {
    var newPin = document.getElementById('lockNewPinInput').value.trim();
    var confirmPin = document.getElementById('lockConfirmPinInput').value.trim();
    var err = document.getElementById('lockSetupError');
    if (!newPin || newPin.length < 4) { err.textContent = 'PIN 码至少 4 位'; return; }
    if (newPin !== confirmPin) { err.textContent = '两次输入不一致'; return; }
    localStorage.setItem(PIN_KEY, await hashPin(newPin));
    doUnlock();
  }

  function doUnlock() {
    locked = false;
    document.getElementById('lockScreen').classList.add('hidden');
    resetIdleTimer();
  }

  document.addEventListener('keydown', function(e) {
    var ls = document.getElementById('lockScreen');
    if (ls && !ls.classList.contains('hidden')) {
      if (e.key === 'Enter') {
        if (hasPin()) { unlock(); } else { setupPin(); }
      }
    }
  });

  window.lockUnlock = unlock;
  window.lockSetupPin = setupPin;
  window.lockNow = lockScreen;
  window.getLockEnabled = getLockEnabled;
  window.getLockTimeout = getLockTimeout;

  resetIdleTimer();
})();

// 锁屏按钮绑定
(function() {
  function bind() {
    var btn = document.getElementById('lockNowBtn');
    if (btn) btn.addEventListener('click', function(e) { e.preventDefault(); window.lockNow(); });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bind);
  } else {
    bind();
  }
})();

// ========== 全局快捷键 ==========
document.addEventListener('keydown', function(e) {
  var meta = e.metaKey || e.ctrlKey;
  if (!meta) return;
  var ls = document.getElementById('lockScreen');
  var isLocked = ls && !ls.classList.contains('hidden');

  if (e.key === 'r') {
    if (isLocked) return;
    e.preventDefault();
    var refreshBtn = document.getElementById('refreshBtn');
    if (refreshBtn && !refreshBtn.disabled) refreshBtn.click();
  }
  if (e.key === 'l') {
    if (isLocked) return;
    e.preventDefault();
    if (typeof window.lockNow === 'function') window.lockNow();
  }
});

// ========== 持仓增删改 ==========
async function saveHolding() {
  var accountId = document.getElementById('holdingAccount').value;
  var stockCode = document.getElementById('stockCode').value.trim();
  var stockName = document.getElementById('stockName').value.trim();
  var quantity = document.getElementById('stockQty').value;
  var costPrice = document.getElementById('stockCost').value;

  if (!accountId) { showToast('请选择所属账户', 'error'); return; }
  if (!stockCode) { showToast('请输入股票代码', 'error'); return; }
  if (!quantity || parseFloat(quantity) <= 0) { showToast('请输入有效持仓数量', 'error'); return; }
  if (!costPrice || parseFloat(costPrice) <= 0) { showToast('请输入有效成本价', 'error'); return; }

try {
      var result = await window.api.addHolding({
        account_id: parseInt(accountId),
        stock_code: stockCode,
        stock_name: stockName,
        quantity: parseFloat(quantity),
        cost_price: parseFloat(costPrice)
      });
      if (result.success) {
        closeModal('holdingModal');
        document.getElementById('stockCode').value = '';
        document.getElementById('stockName').value = '';
        document.getElementById('stockQty').value = '';
        document.getElementById('stockCost').value = '';
        var savedName = result.stock_name ? '「' + result.stock_name + '」' : '';
        var savedPrice = result.current_price ? ' 现价 ' + result.current_price : '';
        showToast('添加持仓成功' + savedName + savedPrice, 'success');
        await loadHoldings();
        await loadAssetSummary();
        loadPositionSummaryData();
      } else {
        showToast(result.msg || '添加失败', 'error');
      }
    } catch (e) {
      showToast('添加持仓失败', 'error');
    }
}

async function deleteHolding(id) {
  if (!confirm('确定删除这条持仓吗？')) return;
  try {
    await window.api.deleteHolding(id);
    showToast('删除成功', 'success');
    await loadHoldings();
    await loadAssetSummary();
    loadPositionSummaryData();
  } catch (e) {
    showToast('删除失败', 'error');
  }
}

async function autoFillStockName() {
  var code = document.getElementById('stockCode').value.trim();
  var nameInput = document.getElementById('stockName');
  if (!code) return;
  // 名称已被用户手动填写时不再覆盖；若为空则自动获取
  if (nameInput.value) return;
  var minLength = 6;
  var upper = code.toUpperCase();
  if (upper.length >= 4 && /^\d{4,5}$/.test(upper)) minLength = 4;
  else if (upper.length >= 3 && /^[A-Z]+$/.test(upper)) minLength = 3;
  if (code.length >= minLength) {
    try {
      var result = await window.api.getStock(code);
      if (result.success && result.data && !nameInput.value) nameInput.value = result.data.name;
    } catch (e) { /* silent */ }
  }
}

// 名称 → 代码补全（持仓弹窗）
async function autoFillStockCodeForHolding() {
  var nameInput = document.getElementById('stockName');
  var codeInput = document.getElementById('stockCode');
  if (!codeInput || !nameInput) return;
  if (codeInput.value.trim()) return; // 代码已填则无需反查
  var name = nameInput.value.trim();
  if (!name) { hideStockSuggest('holdingSuggest'); return; }
  await searchAndSuggest(name, 'holdingSuggest', function(item) {
    codeInput.value = item.code;
    nameInput.value = item.name;
  });
}

// 名称 → 代码补全（关注弹窗）
async function autoFillStockCodeForWatchlist() {
  var nameInput = document.getElementById('wlStockName');
  var codeInput = document.getElementById('wlStockCode');
  if (!codeInput || !nameInput) return;
  if (codeInput.value.trim()) return;
  var name = nameInput.value.trim();
  if (!name) { hideStockSuggest('watchlistSuggest'); return; }
  await searchAndSuggest(name, 'watchlistSuggest', function(item) {
    codeInput.value = item.code;
    nameInput.value = item.name;
    watchlistPreview();
  });
}

// 搜索并展示候选；命中唯一时直接回填，多个时展示下拉供选择
async function searchAndSuggest(keyword, suggestId, onPick) {
  var box = document.getElementById(suggestId);
  try {
    var res = await window.api.searchStock(keyword);
    var items = (res && res.success && res.data) ? res.data : [];
    if (!items.length) { hideStockSuggest(suggestId); return; }
    if (items.length === 1) {
      onPick(items[0]);
      hideStockSuggest(suggestId);
      return;
    }
    if (!box) return;
    var marketLabel = { A: 'A股', HK: '港股', US: '美股' };
    box.innerHTML = items.slice(0, 8).map(function(item, i) {
      var label = marketLabel[item.market] || item.market;
      return '<div class="search-suggest-item" data-idx="' + i + '">' +
        '<span class="ss-code">' + escHtml(item.code) + '</span>' +
        '<span class="ss-name">' + escHtml(item.name) + '</span>' +
        '<span class="ss-market">' + label + '</span></div>';
    }).join('');
    box.classList.remove('hidden');
    box.querySelectorAll('.search-suggest-item').forEach(function(el) {
      el.addEventListener('click', function() {
        onPick(items[parseInt(this.dataset.idx)]);
        hideStockSuggest(suggestId);
      });
    });
  } catch (e) {
    hideStockSuggest(suggestId);
  }
}

function hideStockSuggest(suggestId) {
  var box = document.getElementById(suggestId);
  if (box) { box.innerHTML = ''; box.classList.add('hidden'); }
}

// ========== 行情刷新 ==========
async function refreshPrices() {
  var btn = document.getElementById('refreshBtn');
  btn.disabled = true;
  btn.textContent = '刷新中...';
  try {
    var result = await window.api.refreshPrices();
    await loadHoldings();
    await loadAssetSummary();
    loadPositionSummaryData();
    loadWatchlist();
    var now = new Date();
    document.getElementById('updateTime').textContent =
      now.getHours().toString().padStart(2, '0') + ':' + now.getMinutes().toString().padStart(2, '0') + ':' + now.getSeconds().toString().padStart(2, '0');
    var updated = result.updated || 0;
    var total = result.total || 0;
    var wlUpdated = result.wl_updated || 0;
    var wlTotal = result.wl_total || 0;
    var msg = '行情刷新完成';
    if (total > 0) msg += ' 持仓(' + updated + '/' + total + ')';
    if (wlTotal > 0) msg += ' 关注(' + wlUpdated + '/' + wlTotal + ')';
    showToast(msg, 'success');
  } catch (e) {
    console.error('刷新行情失败', e);
    showToast('刷新行情失败，请检查网络', 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '🔄 刷新行情';
  }
}

// ========== 资产统计 ==========
async function loadAssetSummary() {
  try {
    var accId = store.state.currentAccountId === 'all' ? null : store.state.currentAccountId;
    var data = await window.api.getAssetSummary(accId);
    document.getElementById('totalAsset').textContent = '¥ ' + data.total_asset.toLocaleString();
    document.getElementById('totalCost').textContent = '¥ ' + data.total_cost.toLocaleString();

    var profitEl = document.getElementById('totalProfit');
    var rateEl = document.getElementById('profitRate');
    var profitClass = data.total_profit >= 0 ? 'positive' : 'negative';
    profitEl.className = 'summary-value profit ' + profitClass;
    rateEl.className = 'summary-value profit ' + profitClass;
    profitEl.textContent = (data.total_profit >= 0 ? '¥ +' : '¥ ') + data.total_profit.toLocaleString();
    rateEl.textContent = (data.profit_rate >= 0 ? '+' : '') + data.profit_rate.toFixed(2) + '%';

    var rates = data.exchange_rates || {};
    var rateParts = [];
    if (rates.HKD_CNY) rateParts.push('HKD/CNY=' + rates.HKD_CNY);
    if (rates.USD_CNY) rateParts.push('USD/CNY=' + rates.USD_CNY);
    if (rateParts.length) {
      document.getElementById('updateTime').textContent =
        new Date().toLocaleTimeString('zh-CN', {hour:'2-digit',minute:'2-digit'}) + ' | 汇率: ' + rateParts.join(', ');
    }
  } catch (e) { console.error('加载资产统计失败', e); }
}

// ========== 弹窗工具 ==========
function openModal(id) { document.getElementById(id).classList.remove('hidden'); }
function closeModal(id) {
  document.getElementById(id).classList.add('hidden');
}

// ========== 仓位管理页面逻辑 ==========
async function loadPositionSummaryData() {
  _wlbPosData = null; // 账户/数据切换后重置建仓测算基准
  try {
    var accId = store.state.currentAccountId === 'all' ? null : store.state.currentAccountId;
    var data = await window.api.getPositionSummary(accId);
    renderPositionSummary(data);
  } catch (e) {
    console.error('加载仓位统计失败', e);
  }
}

function renderPositionSummary(data) {
  document.getElementById('positionAccountTitle').textContent =
    (data.account_name || '全部账户') + ' - 仓位管理';

  var totalCny = data.total_cny || 0;
  document.getElementById('positionTotalAsset').textContent = '¥ ' + totalCny.toLocaleString();

  var markets = data.markets || {};
  var aMarket = markets.A || { total_cny: 0, percentage: 0, holdings: [], categories: {} };
  var hkusMarket = markets.HK_US || { total_cny: 0, percentage: 0, holdings: [], categories: {} };

  var aBase = aMarket.total_with_cash_cny || aMarket.total_cny || 0;
  var hBase = hkusMarket.total_with_cash_cny || hkusMarket.total_cny || 0;

  document.getElementById('positionACNY').textContent = '¥ ' + aBase.toLocaleString();
  document.getElementById('positionHKUS').textContent = '¥ ' + hBase.toLocaleString();

  // 总资产卡分段条：A股 / 港美股 各占（持仓+对应现金）占总资产比例，两者合计应为 100%
  var totalAll = data.total_cny || 0;
  var aPct = totalAll > 0 ? (aBase / totalAll) * 100 : 0;
  var hPct = totalAll > 0 ? (hBase / totalAll) * 100 : 0;
  document.getElementById('pctFillA').style.width = aPct + '%';
  document.getElementById('pctFillHKUS').style.width = hPct + '%';
  document.getElementById('positionAPct').textContent = aPct.toFixed(1) + '%';
  document.getElementById('positionHKUSPct').textContent = hPct.toFixed(1) + '%';

  document.getElementById('positionCatA').innerHTML = renderCategorySummary(aMarket.categories || {});
  document.getElementById('positionCatHKUS').innerHTML = renderCategorySummary(hkusMarket.categories || {});

  renderHoldingsTable('positionBodyA', aMarket.holdings || [], 7);
  renderHoldingsTable('positionBodyHKUS', hkusMarket.holdings || [], 7);
  var cashMarket = markets.CASH || { holdings: [] };
  renderCashTable(cashMarket.holdings || []);
}

// 卡片内的类别汇总行（股权类/债权类/现金类，各自金额+占比）
function renderCategorySummary(categories) {
  var keys = ['股权类', '债权类', '现金类', '未分类'];
  var html = '';
  keys.forEach(function(k) {
    var item = categories[k];
    if (!item) return;
    var cls = k === '股权类' ? 'cat-equity' : (k === '债权类' ? 'cat-debt' : (k === '现金类' ? 'cat-cash' : 'cat-other'));
    html += '<div class="position-cat-row"><span class="cat-dot ' + cls + '"></span>' +
      '<span class="cat-name">' + k + '</span>' +
      '<span class="cat-amount">¥ ' + item.total_cny.toLocaleString() + '</span>' +
      '<span class="cat-pct">' + (item.pct || 0).toFixed(1) + '%</span></div>';
  });
  return html || '<div class="position-cat-empty">暂无分类数据</div>';
}

// ========== 建仓测算（关注列表页） ==========

// 复用关注弹窗的双向补全与取价：名称→代码用 searchAndSuggest，代码→名称/现价用 getStock
function bindWatchlistBuildCalc() {
  var codeInput = document.getElementById('wlbStockCode');
  var nameInput = document.getElementById('wlbStockName');
  if (codeInput) codeInput.addEventListener('blur', function() { wlbLookupByCode(); });
  if (nameInput) nameInput.addEventListener('blur', wlbLookupByName);
  ['wlbMarket', 'wlbMarketPct', 'wlbStockPct', 'wlbQty'].forEach(function(id) {
    var el = document.getElementById(id);
    if (el) el.addEventListener('input', wlbCalcRun);
  });
  // 切换市场保持现有标的，直接重算
  var marketEl = document.getElementById('wlbMarket');
  if (marketEl) marketEl.addEventListener('change', wlbCalcRun);
  // 切换账户时重置数据基准并重算
  var accEl = document.getElementById('wlbAccount');
  if (accEl) accEl.addEventListener('change', function() {
    _wlbPosData = null;
    wlbCalcRun();
  });
  // 切换计算口径：现金型隐藏"市场目标仓位%"
  var modeEl = document.getElementById('wlbMode');
  if (modeEl) modeEl.addEventListener('change', function() {
    var pctWrap = document.getElementById('wlbPctWrap');
    if (pctWrap) pctWrap.style.display = modeEl.value === 'plan' ? '' : 'none';
    wlbCalcRun();
  });
  // 初始化账户下拉（复用账户列表数据）
  if (accEl) wlbLoadAccounts();
}

var _wlbPosData = null;
var _wlbPrice = null;

async function wlbLoadAccounts() {
  var accEl = document.getElementById('wlbAccount');
  if (!accEl) return;
  var accounts = store.state.accounts;
  if (!accounts || !accounts.length) {
    try {
      var d = await window.api.getAccounts();
      store.setState('accounts', d);
      accounts = d;
    } catch (e) {}
  }
  accEl.innerHTML = '';
  (accounts || []).forEach(function(a) {
    var opt = document.createElement('option');
    opt.value = a.id;
    opt.textContent = a.name;
    accEl.appendChild(opt);
  });
  if (accEl.options.length) wlbCalcRun();
}

async function wlbEnsureData() {
  if (_wlbPosData) return;
  var accEl = document.getElementById('wlbAccount');
  var accountId = accEl && accEl.value ? parseInt(accEl.value, 10) : null;
  try {
    _wlbPosData = await window.api.getPositionSummary(accountId);
  } catch (e) { _wlbPosData = null; }
}

// 代码 → 名称 + 现价
async function wlbLookupByCode() {
  var codeInput = document.getElementById('wlbStockCode');
  var nameInput = document.getElementById('wlbStockName');
  var code = codeInput.value.trim();
  if (!code) return;
  try {
    var res = await window.api.getStock(code);
    if (res && res.success && res.data) {
      var d = res.data;
      if (d.name) nameInput.value = d.name;
      _wlbPrice = d.price || null;
    } else {
      _wlbPrice = null;
    }
  } catch (e) { _wlbPrice = null; }
  wlbCalcRun();
}

// 名称 → 代码（复用 searchAndSuggest）
async function wlbLookupByName() {
  var codeInput = document.getElementById('wlbStockCode');
  var nameInput = document.getElementById('wlbStockName');
  if (!codeInput || !nameInput) return;
  if (codeInput.value.trim()) return;
  var name = nameInput.value.trim();
  if (!name) { hideStockSuggest('wlbSuggest'); return; }
  await searchAndSuggest(name, 'wlbSuggest', async function(item) {
    codeInput.value = item.code;
    nameInput.value = item.name;
    try {
      var res = await window.api.getStock(item.code);
      _wlbPrice = (res && res.success && res.data && res.data.price) ? res.data.price : null;
    } catch (e) { _wlbPrice = null; }
    wlbCalcRun();
  });
}

// 计算：市场目标市值 = 总资产×市场%；个股目标 = 市场目标×个股占市场%；买入量 = ⌊(个股目标−已有市值)/现价⌋
function wlbCalcRun() {
  wlbEnsureData().then(function() {
    var marketEl = document.getElementById('wlbMarket');
    var modeEl = document.getElementById('wlbMode');
    var marketPctEl = document.getElementById('wlbMarketPct');
    var stockPctEl = document.getElementById('wlbStockPct');
    var qtyEl = document.getElementById('wlbQty');
    var resultEl = document.getElementById('wlbResult');
    if (!resultEl) return;

    var mode = modeEl ? modeEl.value : 'plan';
    var market = marketEl.value;
    var marketPct = parseFloat(marketPctEl.value);
    var stockPct = parseFloat(stockPctEl.value);
    var qty = parseFloat(qtyEl.value) || 0;
    var price = _wlbPrice;

    // 规划型必须有市场目标仓位%；现金型无需
    if (mode === 'plan' && (isNaN(marketPct) || marketPct <= 0)) { resultEl.innerHTML = ''; return; }
    if (isNaN(stockPct) || stockPct <= 0) { resultEl.innerHTML = ''; return; }
    if (!price || price <= 0) { resultEl.innerHTML = '<div class="bc-hint">请输入股票代码以获取现价</div>'; return; }

    var pos = _wlbPosData;
    var totalCny = pos && pos.total_cny ? pos.total_cny : 0;
    if (!totalCny) { resultEl.innerHTML = '<div class="bc-hint">未获取到总资产</div>'; return; }

    var m = pos.markets[market];
    // 该市场资金量 = 持仓 + 现金（个股占比的分母基准）
    var marketBaseCny = m ? (m.total_with_cash_cny || m.total_cny || 0) : 0;
    // 该市场可用现金（现金型约束）
    var marketCashCny = 0;
    if (m && m.categories && m.categories['现金类']) marketCashCny = m.categories['现金类'].total_cny || 0;
    if (!marketCashCny && m) marketCashCny = Math.max(0, marketBaseCny - (m.total_cny || 0));

    // 个股目标市值 = 该市场资金量 × 个股占市场%（建仓后个股占该市场资金量的比例）
    var stockTargetCny = marketBaseCny * stockPct / 100;
    var existingCny = price * qty;
    var buyCny = stockTargetCny - existingCny;
    var buyQty = buyCny > 0 ? Math.floor(buyCny / price) : 0;
    var actualCny = buyQty * price;

    // 口径差异：规划型用"市场目标仓位%"约束补仓空间；现金型用"可用现金"约束
    var marketTargetCny = 0;
    var marketRoom = 0;
    var basisLabel = marketLabelName(market) + '资金量';
    if (mode === 'plan') {
      marketTargetCny = totalCny * marketPct / 100;
      marketRoom = marketTargetCny - marketBaseCny;
      basisLabel = marketLabelName(market) + '资金量';
    } else {
      marketTargetCny = marketCashCny;
      basisLabel = marketLabelName(market) + '资金量';
    }

    var marketLabel = marketLabelName(market);
    var lines = [];
    lines.push('<div class="bc-line"><span>账户总资产</span><b>¥ ' + totalCny.toLocaleString() + '</b></div>');
    lines.push('<div class="bc-line"><span>' + basisLabel + '（持仓+现金）</span><b>¥ ' + marketBaseCny.toLocaleString() + '</b></div>');
    if (mode === 'plan') {
      lines.push('<div class="bc-line"><span>' + marketLabel + '目标市值（' + marketPct + '%）</span><b>¥ ' + marketTargetCny.toLocaleString() + '</b></div>');
      lines.push('<div class="bc-line' + (marketRoom < 0 ? ' bc-warn' : '') + '"><span>' + marketLabel + '补仓空间</span><b>¥ ' + marketRoom.toLocaleString() + '</b></div>');
    } else {
      lines.push('<div class="bc-line"><span>' + marketLabel + '可用现金</span><b>¥ ' + marketCashCny.toLocaleString() + '</b></div>');
    }
    lines.push('<div class="bc-line"><span>个股目标市值（建仓后占' + marketLabel + '资金量' + stockPct + '%）</span><b>¥ ' + stockTargetCny.toLocaleString() + '</b></div>');
    lines.push('<div class="bc-line"><span>已有市值（现价×' + qty + '股）</span><b>¥ ' + existingCny.toLocaleString() + '</b></div>');
    lines.push('<div class="bc-line"><span>建议买入金额</span><b>¥ ' + buyCny.toLocaleString() + '</b></div>');
    var qtyWarn = (mode === 'plan' && marketRoom > 0 && buyCny > marketRoom) ? ' bc-warn' : '';
    lines.push('<div class="bc-line' + qtyWarn + '"><span>建议买入数量（整数股）</span><b>' + buyQty + ' 股</b></div>');
    lines.push('<div class="bc-line"><span>实际花费</span><b>¥ ' + actualCny.toLocaleString() + '</b></div>');

    if (mode === 'plan') {
      if (marketRoom < 0) {
        lines.push('<div class="bc-note bc-warn">⚠️ ' + marketLabel + '已有资产已超过目标仓位，建议减仓后再建仓</div>');
      } else if (buyCny > marketRoom) {
        lines.push('<div class="bc-note bc-warn">⚠️ 建议买入金额超过' + marketLabel + '补仓空间，最多可买 ¥ ' + marketRoom.toLocaleString() + '（' + Math.floor(marketRoom / price) + ' 股）</div>');
      }
    } else if (buyCny > marketCashCny) {
      lines.push('<div class="bc-note bc-warn">⚠️ 建议买入金额超过' + marketLabel + '可用现金，最多可买 ¥ ' + marketCashCny.toLocaleString() + '（' + Math.floor(marketCashCny / price) + ' 股）</div>');
    }
    resultEl.innerHTML = lines.join('');
  });
}

function marketLabelName(market) {
  return market === 'A' ? 'A股' : '港美股';
}

document.addEventListener('DOMContentLoaded', function() {
  bindWatchlistBuildCalc();
});


// 持仓类别下拉（股权类 / 债权类）
function renderCategorySelect(holdingId, current) {
  var opts = ['股权类', '债权类'].map(function(c) {
    return '<option value="' + c + '"' + (current === c ? ' selected' : '') + '>' + c + '</option>';
  }).join('');
  return '<select class="category-select" data-id="' + holdingId + '" data-field="category">' +
    '<option value="">未分类</option>' + opts + '</select>';
}

function bindCategorySelect() {
  var selects = document.querySelectorAll('#positionBodyA .category-select, #positionBodyHKUS .category-select');
  selects.forEach(function(sel) {
    sel.addEventListener('change', async function() {
      var id = parseInt(this.dataset.id);
      var value = this.value;
      try {
        var res = await window.api.updateHolding(id, { category: value });
        if (res.success) showToast('类别已更新：' + (value || '未分类'), 'success');
        else showToast(res.msg || '更新失败', 'error');
      } catch (e) { showToast('更新失败', 'error'); }
    });
  });
}

function renderHoldingsTable(tbodyId, holdingsList, colSpan) {
  var tbody = document.getElementById(tbodyId);
  if (!tbody) return;

  if (!holdingsList || holdingsList.length === 0) {
    tbody.innerHTML = '<tr><td colspan="' + colSpan + '" class="empty">暂无持仓</td></tr>';
    return;
  }

  var html = '';
  for (var i = 0; i < holdingsList.length; i++) {
    var h = holdingsList[i];
    var pr = h.profit_rate;
    var prClass = pr >= 0 ? 'profit-positive' : 'profit-negative';
    var prText = pr >= 0 ? '+' + pr.toFixed(2) + '%' : pr.toFixed(2) + '%';
    if (tbodyId === 'positionBodyA') {
      html += '<tr>' +
        '<td class="num row-index">' + (i + 1) + '</td>' +
        '<td>' + escHtml(h.stock_code) + '</td>' +
        '<td>' + escHtml(h.stock_name || '-') + '</td>' +
        '<td>' + renderCategorySelect(h.holding_id, h.category) + '</td>' +
        '<td class="num">¥ ' + ((h.market_value_cny || 0).toLocaleString()) + '</td>' +
        '<td class="num ' + prClass + '">' + prText + '</td>' +
        '<td class="num">' + (h.percentage || 0).toFixed(1) + '%</td>' +
        '</tr>';
    } else {
      var marketLabel = h.currency === 'HKD' ? '港股' : (h.currency === 'USD' ? '美股' : 'A股');
      var marketClass = h.currency === 'HKD' ? 'HK' : (h.currency === 'USD' ? 'US' : 'A');
      html += '<tr>' +
        '<td class="num row-index">' + (i + 1) + '</td>' +
        '<td>' + escHtml(h.stock_code) + '</td>' +
        '<td>' + escHtml(h.stock_name || '-') + '</td>' +
        '<td>' + renderCategorySelect(h.holding_id, h.category) + '</td>' +
        '<td class="num">¥ ' + ((h.market_value_cny || 0).toLocaleString()) + '</td>' +
        '<td class="num ' + prClass + '">' + prText + '</td>' +
        '<td class="num">' + (h.percentage || 0).toFixed(1) + '%</td>' +
        '</tr>';
    }
  }
  tbody.innerHTML = html;
  bindCategorySelect();
}

// ========== 现金表格渲染 ==========
function renderCashTable(cashList) {
  var tbody = document.getElementById('positionBodyCash');
  if (!tbody) return;

  if (!cashList || cashList.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty">暂无现金记录</td></tr>';
    return;
  }

  var html = '';
  for (var i = 0; i < cashList.length; i++) {
    var c = cashList[i];
    html += '<tr>' +
      '<td class="num row-index">' + (i + 1) + '</td>' +
      '<td>' + escHtml(c.currency || c.name) + '</td>' +
      '<td>' + escHtml(c.category || '现金类') + '</td>' +
      '<td contenteditable="true" data-field="cash_amount" data-currency="' + escHtml(c.currency) + '" class="num">' + (c.amount || 0) + '</td>' +
      '<td class="num">¥ ' + ((c.market_value_cny || 0).toLocaleString()) + '</td>' +
      '<td class="num">' + (c.percentage || 0).toFixed(1) + '%</td>' +
      '<td><button class="action-btn delete" onclick="deleteCash(\'' + c.currency + '\')">删除</button></td>' +
      '</tr>';
  }
  tbody.innerHTML = html;
  bindCashInlineEdit();
}

function bindCashInlineEdit() {
  var cells = document.querySelectorAll('[data-field="cash_amount"]');
  cells.forEach(function(cell) {
    cell.addEventListener('blur', async function() {
      var currency = this.dataset.currency;
      var newVal = parseFloat(this.textContent.trim());
      if (isNaN(newVal) || newVal < 0) {
        showToast('请输入有效金额', 'error');
        loadPositionSummaryData(); // 重新渲染恢复原值
        return;
      }
      var accountId = store.state.currentAccountId;
      try {
        var result = await window.api.upsertCash({
          account_id: parseInt(accountId),
          currency: currency,
          amount: newVal
        });
        if (result.success) {
          showToast(currency + ' 已更新', 'success');
          loadPositionSummaryData();
        } else {
          showToast(result.msg || '更新失败', 'error');
          loadPositionSummaryData();
        }
      } catch (e) {
        showToast('更新失败', 'error');
        loadPositionSummaryData();
      }
    });
    cell.addEventListener('keydown', function(e) {
      if (e.key === 'Enter') { e.preventDefault(); this.blur(); }
      if (e.key === 'Escape') {
        e.preventDefault();
        loadPositionSummaryData(); // 恢复原值
      }
    });
  });
}

// ========== 现金管理 ==========
async function addCash() {
  var accountId = store.state.currentAccountId;
  if (accountId === 'all') { showToast('请选择一个具体账户', 'error'); return; }
  var currency = document.getElementById('cashCurrency').value;
  var amount = parseFloat(document.getElementById('cashAmount').value);
  if (isNaN(amount) || amount <= 0) { showToast('请输入有效金额', 'error'); return; }
  try {
    var result = await window.api.upsertCash({
      account_id: parseInt(accountId),
      currency: currency,
      amount: amount
    });
    if (result.success) {
      document.getElementById('cashAmount').value = '';
      showToast(currency + ' 现金已保存', 'success');
      loadPositionSummaryData();
    }
  } catch (e) {
    showToast('保存失败', 'error');
  }
}

async function deleteCash(currency) {
  var accountId = store.state.currentAccountId;
  if (accountId === 'all') return;
  if (!confirm('删除 ' + currency + ' 现金记录？')) return;
  try {
    await window.api.deleteCash(parseInt(accountId), currency);
    showToast(currency + ' 已删除', 'success');
    loadPositionSummaryData();
  } catch (e) {
    showToast('删除失败', 'error');
  }
}

// ========== 关注列表 ==========
var watchlist = [];

// 添加关注弹窗：根据股票代码 + 关注日期 回溯历史价并预览
async function watchlistPreview() {
  var code = document.getElementById('wlStockCode').value.trim();
  var watchedAt = document.getElementById('wlWatchedAt').value;
  var preview = document.getElementById('wlHistoryPreview');
  var priceField = document.getElementById('wlWatchedPrice');
  if (!code) {
    if (preview) preview.textContent = '';
    if (priceField) priceField.value = '';
    return;
  }
  if (!watchedAt) {
    if (preview) preview.textContent = '请选择关注日期，将回溯该日期的历史收盘价';
    if (priceField) priceField.value = '';
    return;
  }
  try {
    var res = await window.api.getStockHistory(code, watchedAt);
    if (res && res.success && res.data) {
      var d = res.data;
      if (preview) {
        preview.textContent = d.name
          ? d.name + ' ' + d.history_date + ' 收盘 ' + d.history_price.toFixed(2) + '（当前 ' + d.price.toFixed(2) + '）'
          : '历史价：' + d.history_date + ' 收盘 ' + d.history_price.toFixed(2);
        preview.className = 'preview-hint';
      }
      if (priceField) priceField.value = d.history_price;
    } else {
      if (preview) { preview.textContent = res && res.msg ? res.msg : '未获取到历史价格'; preview.className = 'preview-hint preview-error'; }
      if (priceField) priceField.value = '';
    }
  } catch (e) {
    if (preview) { preview.textContent = '获取历史价格失败'; preview.className = 'preview-hint preview-error'; }
    if (priceField) priceField.value = '';
  }
}

async function loadWatchlist() {
  try {
    watchlist = await window.api.getWatchlist();
    renderWatchlist();
  } catch (e) { console.error('加载关注列表失败', e); }
}

function renderWatchlist() {
  var tbody = document.getElementById('watchlistBody');
  if (!tbody) return;
  if (!watchlist.length) {
    tbody.innerHTML = '<tr><td colspan="12" class="empty">暂无关注股票</td></tr>';
    return;
  }
  tbody.innerHTML = watchlist.map(function(w, idx) {
    var changePct = w.change_pct || 0;
    var changeClass = changePct >= 0 ? 'profit-positive' : 'profit-negative';
    var changeSign = changePct >= 0 ? '+' : '';
    var marketLabel = { A: 'A股', HK: '港股', US: '美股' }[w.market] || 'A股';
    var currencySymbol = { A: '¥', HK: 'HK$', US: 'US$' }[w.market] || '¥';
    var divYield = (w.dividend_yield !== null && w.dividend_yield !== undefined) ? w.dividend_yield.toFixed(2) + '%' : '-';
    return '<tr>' +
      '<td class="num row-index">' + (idx + 1) + '</td>' +
      '<td>' + escHtml(w.stock_code) + '</td>' +
      '<td>' + escHtml(w.stock_name || '-') + '</td>' +
      '<td><span class="market-badge market-' + w.market + '">' + marketLabel + '</span></td>' +
      '<td data-id="' + w.id + '" data-field="watched_at" class="date-cell" title="点击修改关注日期">' + escHtml(w.watched_at || '-') + '</td>' +
      '<td class="num">' + currencySymbol + ((w.watched_price || 0).toFixed(2)) + '</td>' +
      '<td class="num">' + currencySymbol + ((w.current_price || 0).toFixed(2)) + '</td>' +
      '<td class="num ' + changeClass + '">' + changeSign + changePct.toFixed(2) + '%</td>' +
      '<td class="num div-yield">' + divYield + '</td>' +
      '<td contenteditable="true" data-field="note" data-id="' + w.id + '">' + escHtml(w.note || '') + '</td>' +
      '<td><select class="rating-select" data-id="' + w.id + '" data-field="rating">' +
        ['A+','A','A-','B+','B','B-','C'].map(function(r) {
          return '<option value="' + r + '"' + (w.rating === r ? ' selected' : '') + '>' + r + '</option>';
        }).join('') +
      '</select></td>' +
      '<td><button class="action-btn delete" onclick="deleteWatchlist(' + w.id + ')">删除</button></td>' +
      '</tr>';
  }).join('');

  bindWatchlistInlineEdit();
  bindWatchlistRating();
  bindWatchlistDateEdit();
}

function bindWatchlistInlineEdit() {
  var cells = document.querySelectorAll('#watchlistBody [contenteditable="true"]');
  cells.forEach(function(cell) {
    cell.addEventListener('blur', async function() {
      var id = parseInt(this.dataset.id);
      var field = this.dataset.field;
      var newVal = this.textContent.trim();
      try {
        var payload = {};
        payload[field] = newVal;
        var res = await window.api.updateWatchlist(id, payload);
        if (res.success) { showToast('已保存', 'success'); loadWatchlist(); }
        else { showToast(res.msg || '保存失败', 'error'); loadWatchlist(); }
      } catch (e) { showToast('保存失败', 'error'); loadWatchlist(); }
    });
    cell.addEventListener('keydown', function(e) {
      if (e.key === 'Enter') { e.preventDefault(); this.blur(); }
    });
  });
}

function bindWatchlistRating() {
  var selects = document.querySelectorAll('#watchlistBody .rating-select');
  selects.forEach(function(sel) {
    sel.addEventListener('change', async function() {
      var id = parseInt(this.dataset.id);
      var rating = this.value;
      try {
        var res = await window.api.updateWatchlist(id, { rating: rating });
        if (res.success) showToast('评级已更新', 'success');
        else showToast(res.msg || '更新失败', 'error');
      } catch (e) { showToast('更新失败', 'error'); }
    });
  });
}

// 关注日期：点击单元格弹出日历选择；修改日期后自动回溯该日期历史价作为关注价
function bindWatchlistDateEdit() {
  var cells = document.querySelectorAll('#watchlistBody .date-cell');
  cells.forEach(function(cell) {
    cell.addEventListener('click', function() {
      if (this.querySelector('input')) return;
      var id = parseInt(this.dataset.id);
      var oldDate = this.textContent.trim();
      var input = document.createElement('input');
      input.type = 'date';
      input.value = oldDate && oldDate !== '-' ? oldDate : '';
      input.style.cssText = 'width:100%;padding:2px 4px;border:1px solid #1890ff;border-radius:4px;font-size:13px;outline:none;';
      this.textContent = '';
      this.appendChild(input);
      input.focus();

      async function save() {
        input.removeEventListener('blur', save);
        input.removeEventListener('keydown', keyHandler);
        var newDate = input.value;
        if (!newDate) {
          loadWatchlist();
          return;
        }
        if (newDate === oldDate) {
          loadWatchlist();
          return;
        }
        try {
          var res = await window.api.updateWatchlist(id, { watched_at: newDate });
          if (res.success) {
            showToast('关注日期已更新，关注价已回溯', 'success');
          } else {
            showToast(res.msg || '更新失败', 'error');
          }
        } catch (e) {
          showToast('更新失败', 'error');
        }
        loadWatchlist();
      }

      var keyHandler = function(e) {
        if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
        if (e.key === 'Escape') { e.preventDefault(); input.value = oldDate; input.blur(); }
      };

      input.addEventListener('change', function() { setTimeout(function() { input.blur(); }, 50); });
      input.addEventListener('blur', save);
      input.addEventListener('keydown', keyHandler);
    });
  });
}

async function addWatchlist() {
  var code = document.getElementById('wlStockCode').value.trim();
  var name = document.getElementById('wlStockName').value.trim();
  var watchedAt = document.getElementById('wlWatchedAt').value;
  var note = document.getElementById('wlNote').value.trim();
  var rating = document.getElementById('wlRating').value;

  if (!code) { showToast('请输入股票代码', 'error'); return; }
  try {
    var res = await window.api.addWatchlist({
      stock_code: code,
      stock_name: name,
      watched_at: watchedAt,
      note: note,
      rating: rating
    });
    if (res.success) {
      closeModal('watchlistModal');
      document.getElementById('wlStockCode').value = '';
      document.getElementById('wlStockName').value = '';
      document.getElementById('wlWatchedAt').value = '';
      document.getElementById('wlNote').value = '';
      var preview = document.getElementById('wlHistoryPreview');
      if (preview) preview.textContent = '';
      var priceField = document.getElementById('wlWatchedPrice');
      if (priceField) priceField.value = '';
      var msg = '已添加关注';
      if (res.watched_price) msg += '（关注价 ¥' + res.watched_price + '）';
      showToast(msg, 'success');
      loadWatchlist();
    } else {
      showToast(res.msg || '添加失败', 'error');
    }
  } catch (e) {
    showToast('添加失败', 'error');
  }
}

async function deleteWatchlist(id) {
  if (!confirm('确定移出关注列表？')) return;
  try {
    await window.api.deleteWatchlist(id);
    showToast('已移除', 'success');
    loadWatchlist();
  } catch (e) { showToast('删除失败', 'error'); }
}
