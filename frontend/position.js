// ========== 数值格式化（与主界面统一：价格/金额 3 位小数） ==========
var MONEY_FMT = { minimumFractionDigits: 3, maximumFractionDigits: 3 };
function fmtMoney(v) {
  var n = Number(v);
  return isFinite(n) ? n.toLocaleString('zh-CN', MONEY_FMT) : '0.000';
}

// ========== 仓位管理页面逻辑 ==========
var currentAccountId = 'all';
var accounts = [];

bindEvents();
initPage();

async function initPage() {
  try {
    await loadAccounts();
    await loadPositionSummaryData();
  } catch (e) {
    console.error('初始化失败:', e);
  }
}

async function loadPositionSummaryData() {
  try {
    var accId = currentAccountId === 'all' ? null : currentAccountId;
    var data = await window.api.getPositionSummary(accId);
    renderPositionSummary(data);
  } catch (e) {
    console.error('加载仓位统计失败', e);
  }
}

function bindEvents() {
  document.getElementById('accountList').addEventListener('click', function(e) {
    var li = e.target.closest('.account-item');
    if (!li) return;
    // 编辑输入框时不切换账户
    if (e.target.classList.contains('account-input')) return;
    currentAccountId = li.dataset.id;
    updateActiveItem();
    loadPositionSummaryData();
  });
}

async function loadAccounts() {
  try {
    accounts = await window.api.getAccounts();
    renderAccountList();
  } catch (e) {
    console.error('加载账户失败', e);
  }
}

function renderAccountList() {
  var list = document.getElementById('accountList');
  list.innerHTML = '';

  var allLi = document.createElement('li');
  allLi.className = 'account-item' + (currentAccountId === 'all' ? ' active' : '');
  allLi.dataset.id = 'all';
  allLi.innerHTML = '<span class="account-name">全部账户</span>';
  list.appendChild(allLi);

  for (var i = 0; i < accounts.length; i++) {
    (function(acc) {
      var li = document.createElement('li');
      li.className = 'account-item' + (currentAccountId == acc.id ? ' active' : '');
      li.dataset.id = acc.id;
      li.innerHTML = '<span class="account-name account-editable">' + acc.name + '</span>';
      li.querySelector('.account-editable').addEventListener('dblclick', function(e) {
        e.stopPropagation();
        startEditAccountName(e.target, acc);
      });
      list.appendChild(li);
    })(accounts[i]);
  }
}

// ========== 账户行内编辑 ==========
async function startEditAccountName(el, acc) {
  var li = el.closest('.account-item');
  var input = document.createElement('input');
  input.type = 'text';
  input.className = 'account-input';
  input.value = acc.name;
  input.style.cssText = 'width:100%;padding:2px 4px;border:1px solid #1890ff;border-radius:4px;font-size:14px;outline:none;';
  el.replaceWith(input);
  input.focus();
  input.select();

  async function save() {
    // 保存前先移除自身事件监听，避免 blur→render 后旧监听再次触发
    input.removeEventListener('blur', save);
    input.removeEventListener('keydown', keyHandler);

    var newName = input.value.trim();
    if (!newName || newName === acc.name) {
      renderAccountList();
      return;
    }
    var result = await window.api.updateAccount(acc.id, { name: newName });
    if (result.success) {
      // 重新从后端加载账户列表，确保侧边栏同步更新
      await loadAccounts();
      // 重新加载仓位统计，因为表格中的"所属账户"列来自数据库 JOIN，需要刷新才能显示新名称
      await loadPositionSummaryData();
    } else {
      alert(result.msg || '修改失败');
      renderAccountList();
    }
  }

  var keyHandler = function(e) {
    if (e.key === 'Enter') input.blur();
    if (e.key === 'Escape') { input.value = acc.name; input.blur(); }
  };

  input.addEventListener('blur', save);
  input.addEventListener('keydown', keyHandler);
}

function renderPositionSummary(data) {
  document.getElementById('positionAccountTitle').textContent =
    (data.account_name || '全部账户') + ' - 仓位管理';

  var totalCny = data.total_cny || 0;
  document.getElementById('positionTotalAsset').textContent = '¥ ' + fmtMoney(totalCny);

  var markets = data.markets || {};
  var aMarket = markets.A || { total_cny: 0, percentage: 0, holdings: [] };
  var hkusMarket = markets.HK_US || { total_cny: 0, percentage: 0, holdings: [] };

  document.getElementById('positionACNY').textContent = '¥ ' + fmtMoney(aMarket.total_cny || 0);
  document.getElementById('positionAPct').textContent = ((aMarket.percentage || 0).toFixed(1)) + '%';
  document.getElementById('pctFillA').style.width = (aMarket.percentage || 0) + '%';

  document.getElementById('positionHKUS').textContent = '¥ ' + fmtMoney(hkusMarket.total_cny || 0);
  document.getElementById('positionHKUSPct').textContent = ((hkusMarket.percentage || 0).toFixed(1)) + '%';
  document.getElementById('pctFillHKUS').style.width = (hkusMarket.percentage || 0) + '%';

  renderHoldingsTable('positionBodyA', aMarket.holdings || [], 4);
  renderHoldingsTable('positionBodyHKUS', hkusMarket.holdings || [], 5);
}

function renderHoldingsTable(tbodyId, holdings, colSpan) {
  var tbody = document.getElementById(tbodyId);

  if (!holdings || holdings.length === 0) {
    tbody.innerHTML = '<tr><td colspan="' + colSpan + '" class="empty">暂无持仓</td></tr>';
    return;
  }

  if (tbodyId === 'positionBodyA') {
    var html = '';
    for (var i = 0; i < holdings.length; i++) {
      var h = holdings[i];
      html += '<tr>';
      html += '<td>' + h.stock_code + '</td>';
      html += '<td>' + (h.stock_name || '-') + '</td>';
      html += '<td class="num">¥ ' + fmtMoney(h.market_value_cny || 0) + '</td>';
      html += '<td class="num">' + ((h.percentage || 0).toFixed(1)) + '%</td>';
      html += '</tr>';
    }
    tbody.innerHTML = html;
  } else {
    var html = '';
    for (var i = 0; i < holdings.length; i++) {
      var h = holdings[i];
      var marketLabel = h.currency === 'HKD' ? '港股' : (h.currency === 'USD' ? '美股' : 'A股');
      var marketClass = h.currency === 'HKD' ? 'HK' : (h.currency === 'USD' ? 'US' : 'A');
      html += '<tr>';
      html += '<td>' + h.stock_code + '</td>';
      html += '<td>' + (h.stock_name || '-') + '</td>';
      html += '<td><span class="market-badge market-' + marketClass + '">' + marketLabel + '</span></td>';
      html += '<td class="num">¥ ' + fmtMoney(h.market_value_cny || 0) + '</td>';
      html += '<td class="num">' + ((h.percentage || 0).toFixed(1)) + '%</td>';
      html += '</tr>';
    }
    tbody.innerHTML = html;
  }
}

function updateActiveItem() {
  var items = document.querySelectorAll('.account-item');
  for (var i = 0; i < items.length; i++) {
    var item = items[i];
    if (item.dataset.id == currentAccountId) {
      item.classList.add('active');
    } else {
      item.classList.remove('active');
    }
  }

  var title;
  if (currentAccountId === 'all') {
    title = '全部账户 - 仓位管理';
  } else {
    var el = document.querySelector('[data-id="' + currentAccountId + '"] .account-name');
    title = (el ? el.textContent : '未知') + ' - 仓位管理';
  }
  document.getElementById('positionAccountTitle').textContent = title;
}
