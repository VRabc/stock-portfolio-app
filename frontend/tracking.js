// ========== 标的跟踪模块（独立文件，不侵入 renderer.js） ==========
// 组成：跟踪池表格 / 态势总览 / 四维诊断灯 / 详情抽屉 / 预警中心 / 规则设置
// 依赖：window.api（preload.js 或 browser-api.js）与 renderer.js 的 fmtNum/fmtMoney/escHtml/showToast
// 约定：本文件所有网络请求均走 window.api；不引入任何外部 CDN 资源（Electron 离线可用）
(function () {
  'use strict';

  var TK = {
    items: [],
    stats: {},
    loaded: false,
    filter: 'all',
    keyword: '',
    sortKey: 'score_total',
    sortDir: 'desc',
    alertStatus: 'new',
    alerts: [],
    rules: [],
    currentCode: null,
    detail: null,
    meta: {},
    busy: false
  };

  // 七维顺序的唯一来源是后端 tracker.DIM_ORDER，这里只是首屏/接口未返回时的兜底
  var DIM_KEYS = ['fundamental', 'valuation', 'technical', 'capital', 'news', 'risk', 'position'];
  var DIM_FALLBACK = {
    fundamental: '基本面', valuation: '估值', technical: '技术面', capital: '资金流向',
    news: '消息面', risk: '风险', position: '持仓适配'
  };
  var MARKET_LABEL = { A: 'A股', HK: '港股', US: '美股' };
  var SOURCE_LABEL = { holding: '持仓', watchlist: '关注', watch: '关注', manual: '手动' };
  var SOURCE_CLASS = { holding: 'tk-src-holding', watchlist: 'tk-src-watch', watch: 'tk-src-watch', manual: 'tk-src-manual' };
  var HORIZON_LABEL = { long: '长线', mid: '中线', short: '短线' };
  var KIND_LABEL = { thesis: '论点', check: '复核', action: '操作', note: '备注' };
  var VERDICT_LABEL = { valid: '逻辑有效', weakened: '逻辑弱化', broken: '逻辑破坏' };
  var VERDICT_CLASS = { valid: 'tk-v-valid', weakened: 'tk-v-weakened', broken: 'tk-v-broken' };
  var ALERT_STATUS_LABEL = { new: '未读', read: '已读', handled: '已处理', ignored: '已忽略' };
  var RULE_TYPE_LABEL = {
    price: '价格相对成本', pct_change: '单日涨跌幅',
    ma_break: '均线突破', macd_cross: 'MACD 金叉死叉', rsi: 'RSI 超买超卖',
    valuation: '估值分位', capital: '资金流向', event: '公告事件', weight: '持仓权重'
  };
  var EVENT_KIND_LABEL = { announcement: '公告', alert: '预警', thesis: '论点' };
  var SENTI_LABEL = { 1: '利好', 0: '中性', '-1': '利空' };
  var SENTI_CLASS = { 1: 'tk-senti-good', 0: 'tk-senti-mid', '-1': 'tk-senti-bad' };
  var TONE_CLASS = { red: 'tk-tone-red', green: 'tk-tone-green', amber: 'tk-tone-amber', gray: 'tk-tone-gray', none: 'tk-tone-none' };
  var QUALITY_LABEL = { ok: '', partial: '部分维度缺失', stale: '数据陈旧', none: '无有效数据' };

  // ==================== 基础工具 ====================

  function $(id) { return document.getElementById(id); }

  function setText(id, text) {
    var el = $(id);
    if (el) el.textContent = text == null ? '' : String(text);
  }

  function esc(s) {
    if (typeof escHtml === 'function') return escHtml(s);
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function toast(msg, type) {
    if (typeof showToast === 'function') showToast(msg, type || 'info');
  }

  // 后端统一封装：{success, data} / {success:true, ...}（无 data 层）/ {error, code, message}
  function unwrap(res) {
    if (!res || res.error) return null;
    if (Object.prototype.hasOwnProperty.call(res, 'data')) return res.data;
    return res;
  }

  function errMsg(res, fallback) {
    if (!res) return fallback || '请求失败';
    return res.message || res.msg || fallback || '请求失败';
  }

  function isNil(v) { return v === null || v === undefined || v === ''; }

  function toNum(v) {
    if (isNil(v)) return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }

  // 数值 3 位小数（与全站 fmtNum 一致）
  function tn(v) {
    var n = toNum(v);
    if (n === null) return '--';
    return (typeof fmtNum === 'function') ? fmtNum(n) : n.toFixed(3);
  }

  // 百分比 2 位
  function tp(v) {
    var n = toNum(v);
    return n === null ? '--' : n.toFixed(2) + '%';
  }

  // 带符号百分比 2 位
  function tsp(v) {
    var n = toNum(v);
    if (n === null) return '--';
    return (n > 0 ? '+' : '') + n.toFixed(2) + '%';
  }

  // 分数 2 位
  function tscore(v) {
    var n = toNum(v);
    return n === null ? '--' : n.toFixed(2);
  }

  // 比值型指标（PE / PB / RSI / 量比）：2 位小数，不带百分号
  function tn2(v) {
    var n = toNum(v);
    return n === null ? '--' : n.toFixed(2);
  }

  // 元 → 亿元（3 位小数，保持金额精度口径）
  function tyi(v) {
    var n = toNum(v);
    if (n === null) return '--';
    return (n > 0 ? '+' : '') + (n / 1e8).toFixed(3) + '亿';
  }

  // 涨跌色（涨红跌绿）
  function signClass(v) {
    var n = toNum(v);
    if (n === null || n === 0) return '';
    return n > 0 ? 'profit-positive' : 'profit-negative';
  }

  // 分值色阶：好=红（涨色）、中=琥珀、差=绿
  function scoreBand(v) {
    var n = toNum(v);
    if (n === null) return 'tk-s-na';
    if (n >= 70) return 'tk-s-hi';
    if (n >= 40) return 'tk-s-mid';
    return 'tk-s-lo';
  }

  function toneClass(tone) { return TONE_CLASS[tone] || 'tk-tone-none'; }

  // 分值 -> 具体颜色（SVG 内联属性无法用 CSS class，只能取色值）
  // 与 style.css 的 --st-hi / --st-mid / --st-lo 同口径：红=好、绿=差
  function scoreColor(v) {
    var n = toNum(v);
    if (n === null) return '#9aa4b2';
    if (n >= 70) return '#f5222d';
    if (n >= 40) return '#fa8c16';
    return '#52c41a';
  }

  // 七维雷达图（纯内联 SVG，项目零外链，不引任何图表库）
  function radarSvg(dims, labels, size) {
    dims = dims || {};
    var n = DIM_KEYS.length;
    var S = size || 232;
    var cx = S / 2, cy = S / 2, R = S / 2 - 40;
    var axes = [];
    for (var i = 0; i < n; i++) {
      var a = -Math.PI / 2 + i * 2 * Math.PI / n;
      var k = DIM_KEYS[i];
      var v = toNum((dims[k] || {}).score);
      var d = dims[k] || {};
      var tip = ((labels && labels[k]) || DIM_FALLBACK[k]) + '：' +
        (v === null ? '数据缺失（已按剩余权重归一化）' : tscore(v));
      if (d.basis) tip += '｜依据：' + d.basis;
      if (d.note) tip += '｜' + d.note;
      axes.push({ a: a, k: k, v: v, tip: tip, label: (labels && labels[k]) || DIM_FALLBACK[k] });
    }

    var grid = '';
    for (var g = 1; g <= 4; g++) {
      var rr = R * g / 4, pts = [];
      for (var j = 0; j < n; j++) {
        var aj = -Math.PI / 2 + j * 2 * Math.PI / n;
        pts.push((cx + rr * Math.cos(aj)).toFixed(1) + ',' + (cy + rr * Math.sin(aj)).toFixed(1));
      }
      grid += '<polygon points="' + pts.join(' ') + '" fill="none" stroke="#e8ebf0" stroke-width="1"/>';
    }
    axes.forEach(function (ax) {
      grid += '<line x1="' + cx + '" y1="' + cy + '" x2="' +
        (cx + R * Math.cos(ax.a)).toFixed(1) + '" y2="' + (cy + R * Math.sin(ax.a)).toFixed(1) +
        '" stroke="#eef1f5" stroke-width="1"/>';
    });

    var shape = axes.map(function (ax) {
      var rr = R * (ax.v === null ? 0 : Math.max(0, Math.min(100, ax.v)) / 100);
      return (cx + rr * Math.cos(ax.a)).toFixed(1) + ',' + (cy + rr * Math.sin(ax.a)).toFixed(1);
    }).join(' ');

    var dots = axes.map(function (ax) {
      if (ax.v === null) return '';
      var rr = R * Math.max(0, Math.min(100, ax.v)) / 100;
      return '<circle cx="' + (cx + rr * Math.cos(ax.a)).toFixed(1) + '" cy="' +
        (cy + rr * Math.sin(ax.a)).toFixed(1) + '" r="2.6" fill="' + scoreColor(ax.v) + '"/>';
    }).join('');

    var texts = axes.map(function (ax) {
      var lx = cx + (R + 22) * Math.cos(ax.a);
      var ly = cy + (R + 22) * Math.sin(ax.a);
      var cos = Math.cos(ax.a);
      var anchor = Math.abs(cos) < 0.25 ? 'middle' : (cos > 0 ? 'start' : 'end');
      var dy = Math.abs(Math.sin(ax.a)) < 0.25 ? 4 : (Math.sin(ax.a) > 0 ? 12 : 0);
      return '<g><title>' + esc(ax.tip) + '</title>' +
        '<text x="' + lx.toFixed(1) + '" y="' + (ly + dy).toFixed(1) + '" text-anchor="' + anchor +
          '" font-size="10" fill="#6b7280">' + esc(ax.label) + '</text>' +
        '<text x="' + lx.toFixed(1) + '" y="' + (ly + dy + 11).toFixed(1) + '" text-anchor="' + anchor +
          '" font-size="10.5" font-weight="600" fill="' + scoreColor(ax.v) + '">' +
          (ax.v === null ? '--' : tscore(ax.v)) + '</text></g>';
    }).join('');

    return '<svg class="tk-radar" width="' + S + '" height="' + S + '" viewBox="0 0 ' + S + ' ' + S + '">' +
      grid +
      '<polygon points="' + shape + '" fill="rgba(24,144,255,0.16)" stroke="#1890ff" stroke-width="1.6" stroke-linejoin="round"/>' +
      dots + texts + '</svg>';
  }

  // 事件时间线：公告 / 预警 / 论点复核三类合并，按日期倒序
  function timelineHtml(timeline) {
    var list = timeline || [];
    if (!list.length) return '<div class="tk-empty-line">暂无事件。加入公告源后，公告 / 预警 / 论点会汇聚到这里</div>';
    return '<div class="tk-timeline">' + list.map(function (t) {
      var sCls = SENTI_CLASS[t.sentiment] || SENTI_CLASS[0];
      var title = t.title || '';
      var body = esc(title);
      if (t.url) {
        body = '<a class="tk-tl-link" href="' + esc(t.url) + '" target="_blank" rel="noopener">' + esc(title) + '</a>';
      }
      return '<div class="tk-tl-item tk-tl-' + esc(t.kind) + '">' +
        '<div class="tk-tl-date">' + esc(t.date || '--') + '</div>' +
        '<div class="tk-tl-body">' +
          '<div class="tk-tl-head">' +
            '<span class="tk-tl-kind">' + esc(EVENT_KIND_LABEL[t.kind] || t.kind) + '</span>' +
            '<span class="tk-lv tk-lv-' + esc((t.level || 'P1').toLowerCase()) + '">' + esc(t.level || 'P1') + '</span>' +
            (t.kind === 'announcement' ? '<span class="tk-senti ' + sCls + '">' +
              esc(SENTI_LABEL[t.sentiment] || '中性') + '</span>' : '') +
            (t.status && t.status !== 'new' ? '<span class="tk-tl-status">' + esc(ALERT_STATUS_LABEL[t.status] || t.status) + '</span>' : '') +
          '</div>' +
          '<div class="tk-tl-title">' + body + '</div>' +
          (t.detail ? '<div class="tk-tl-detail">' + esc(t.detail) + '</div>' : '') +
        '</div>' +
      '</div>';
    }).join('') + '</div>';
  }

  // 列表「近期事件」列：最近一条公告的标签 + 重要性色
  function eventBadge(it) {
    var e = it.latest_event;
    if (!e || !e.event_date) return '<span class="tk-na">--</span>';
    var imp = parseInt(e.importance, 10);
    if (isNaN(imp)) imp = 0;
    var senti = parseInt(e.sentiment, 10);
    if (isNaN(senti)) senti = 0;
    var cls = imp >= 3 ? (senti < 0 ? 'tk-ev-bad' : 'tk-ev-good') : (imp >= 2 ? 'tk-ev-mid' : 'tk-ev-low');
    var days = '';
    try {
      var d = new Date(String(e.event_date).slice(0, 10) + 'T00:00:00');
      var diff = Math.floor((new Date().setHours(0, 0, 0, 0) - d.getTime()) / 86400000);
      days = diff <= 0 ? '今天' : (diff === 1 ? '昨天' : diff + ' 天前');
    } catch (err) { days = ''; }
    return '<span class="tk-ev ' + cls + '" title="' + esc(e.title || '') + '">' +
      esc(e.summary || e.event_type || '公告') + '　' + esc(days) + '</span>';
  }

  function marketLabel(m) { return MARKET_LABEL[m] || m || '--'; }

  // 00:00:00 后缀裁剪，用于预警/日志时间显示
  function shortTime(s) { return s ? String(s).replace('T', ' ').slice(0, 16) : '--'; }

  function findItem(code) {
    for (var i = 0; i < TK.items.length; i++) {
      if (TK.items[i].stock_code === code) return TK.items[i];
    }
    return null;
  }

  // ==================== 概览与徽标 ====================

  function updateBadges(unread) {
    var n = Number(unread) || 0;
    ['tkTabBadge', 'tkAlertBadge'].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.textContent = n > 99 ? '99+' : String(n);
      el.classList.toggle('hidden', n <= 0);
    });
  }

  function renderOverview() {
    var st = TK.stats || {};
    var items = TK.items;
    var avg = toNum(st.avg_score);
    var improves = 0, weakens = 0;
    items.forEach(function (it) {
      var d = toNum(it.score_delta);
      if (d === null) return;
      if (d > 2) improves += 1;
      else if (d < -2) weakens += 1;
    });

    setText('tkStatCount', items.length);
    setText('tkStatHolding', st.holding_count ? '其中持仓 ' + st.holding_count + ' 只' : '暂无持仓标的');
    setText('tkStatAvg', avg === null ? '--' : avg.toFixed(2));
    setText('tkStatDelta', improves + '↑ / ' + weakens + '↓');
    setText('tkStatAlerts', Number(st.unread_alerts) || 0);
    setText('tkStatAlertsSub', (Number(st.unread_alerts) || 0) > 0 ? '点击右上「预警」查看' : '暂无待处理');
    setText('tkLastDate', st.last_trade_date ? '数据日期 ' + st.last_trade_date : '');
    setText('tkUpdatedAt', '更新于 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false }));
    updateBadges(st.unread_alerts);
  }

  // ==================== 列表渲染 ====================

  function sourceBadge(it) {
    var s = it.source || 'manual';
    var cls = SOURCE_CLASS[s] || 'tk-src-manual';
    var txt = SOURCE_LABEL[s] || s;
    return '<span class="tk-src ' + cls + '">' + esc(txt) + '</span>' +
      '<span class="tk-horizon">' + esc(HORIZON_LABEL[it.horizon] || '长线') + '</span>';
  }

  function qualityMark(q) {
    var label = QUALITY_LABEL[q];
    if (!label) return '';
    return '<span class="tk-dq tk-dq-' + esc(q) + '" title="' + esc(label) + '">!</span>';
  }

  function situationPill(score) {
    score = score || {};
    if (!score.label) return '<span class="tk-pill tk-tone-none">无数据</span>';
    return '<span class="tk-pill ' + toneClass(score.tone) + '">' + esc(score.label) + '</span>';
  }

  function dimsHtml(dims, labels) {
    dims = dims || {};
    return '<div class="tk-dims">' + DIM_KEYS.map(function (k) {
      var d = dims[k] || {};
      var v = toNum(d.score);
      var label = (labels && labels[k]) || DIM_FALLBACK[k];
      var tip = label + '：' + (v === null ? '数据缺失' : tscore(v));
      if (d.basis) tip += '｜依据：' + d.basis;
      if (d.note) tip += '｜' + d.note;
      return '<span class="tk-dim ' + scoreBand(v) + '" title="' + esc(tip) + '">' +
        '<i>' + esc(label.slice(0, 2)) + '</i>' +
        '<b>' + (v === null ? '--' : String(Math.round(v))) + '</b>' +
        '</span>';
    }).join('') + '</div>';
  }

  function rowHtml(it) {
    var delta = toNum(it.score_delta);
    var alertBadge = it.alert_count
      ? '<span class="tk-row-alert" title="未读预警 ' + it.alert_count + ' 条">' + it.alert_count + '</span>'
      : '';
    return '<tr class="tk-row" data-code="' + esc(it.stock_code) + '">' +
      '<td class="tk-col-name">' +
        '<div class="tk-name">' + esc(it.stock_name || it.stock_code) + alertBadge + qualityMark(it.data_quality) + '</div>' +
        '<div class="tk-code">' + esc(it.stock_code) + ' · ' + esc(marketLabel(it.market)) +
          (it.tags ? ' · ' + esc(it.tags) : '') + '</div>' +
      '</td>' +
      '<td>' + sourceBadge(it) + '</td>' +
      '<td class="num">' + tn(it.price) + '</td>' +
      '<td class="num ' + signClass(it.change_pct) + '">' + tsp(it.change_pct) + '</td>' +
      '<td class="num"><span class="tk-score ' + scoreBand(it.score_total) + '">' + tscore(it.score_total) + '</span></td>' +
      '<td class="num ' + signClass(delta) + '">' + (delta === null ? '--' : tsp(delta)) + '</td>' +
      '<td>' + situationPill(it.score) + '</td>' +
      '<td>' + dimsHtml(it.dims, it.dim_labels) + '</td>' +
      '<td class="num">' + (isNil(it.pe_pct_5y) ? '--' : tp(it.pe_pct_5y)) + '</td>' +
      '<td class="num ' + signClass(it.mf_net_5d) + '">' + tyi(it.mf_net_5d) + '</td>' +
      '<td class="num">' + (isNil(it.vol_annual) ? '<span class="tk-na">--</span>' : tp(it.vol_annual)) +
        (isNil(it.beta) ? '' : '<span class="tk-beta">β' + tn2(it.beta) + '</span>') + '</td>' +
      '<td class="tk-col-event">' + eventBadge(it) + '</td>' +
      '<td class="num">' + (isNil(it.weight_pct) ? '--' : tp(it.weight_pct)) + '</td>' +
      '<td class="num ' + signClass(it.profit_pct) + '">' + (isNil(it.profit_pct) ? '--' : tsp(it.profit_pct)) + '</td>' +
      '<td class="tk-col-ops">' +
        '<span class="bc-link tk-op" data-act="detail">详情</span>' +
        '<span class="bc-link tk-op tk-op-danger" data-act="remove">移除</span>' +
      '</td>' +
    '</tr>';
  }

  function filteredItems() {
    var kw = (TK.keyword || '').trim().toLowerCase();
    var list = TK.items.filter(function (it) {
      if (TK.filter === 'holding' && !it.holding) return false;
      if (TK.filter === 'watch' && SOURCE_CLASS[it.source] !== 'tk-src-watch') return false;
      if (TK.filter === 'manual' && it.source !== 'manual') return false;
      if (TK.filter === 'alert' && !it.alert_count) return false;
      if (kw) {
        var hay = [it.stock_code, it.stock_name, it.tags, it.thesis].join(' ').toLowerCase();
        if (hay.indexOf(kw) < 0) return false;
      }
      return true;
    });

    var key = TK.sortKey, dir = TK.sortDir === 'asc' ? 1 : -1;
    list.sort(function (a, b) {
      var av = toNum(a[key]), bv = toNum(b[key]);
      if (av === null && bv === null) return 0;
      if (av === null) return 1;            // 缺失值恒排最后
      if (bv === null) return -1;
      return (av - bv) * dir;
    });
    return list;
  }

  function renderTable() {
    var tbody = $('tkBody');
    if (!tbody) return;

    if (!TK.items.length) {
      tbody.innerHTML = '<tr><td colspan="15" class="empty">跟踪池为空，点击右上「加入跟踪」添加标的</td></tr>';
      return;
    }

    var list = filteredItems();
    if (!list.length) {
      tbody.innerHTML = '<tr><td colspan="15" class="empty">没有符合条件的标的</td></tr>';
      return;
    }

    tbody.innerHTML = list.map(rowHtml).join('');

    // 排序标记
    var marks = document.querySelectorAll('.tk-table .tk-sort-mark');
    for (var i = 0; i < marks.length; i++) {
      marks[i].textContent = (TK.sortKey === 'score_total') ? (TK.sortDir === 'asc' ? '↑' : '↓') : '';
    }
  }

  function renderAll() {
    renderOverview();
    renderTable();
  }

  // ==================== 数据加载 ====================

  function loadTrackPool(opts) {
    opts = opts || {};
    if (TK.busy && !opts.force) return Promise.resolve();
    return window.api.getTrackPool().then(function (res) {
      var data = unwrap(res);
      if (!data) {
        toast(errMsg(res, '加载跟踪池失败'), 'error');
        renderTable();
        return;
      }
      TK.items = data.items || [];
      TK.stats = data.stats || {};
      TK.loaded = true;
      renderAll();
      // 抽屉开着时同步刷新抽屉内容
      if (TK.currentCode && !$('tkDrawerMask').classList.contains('hidden')) openDrawer(TK.currentCode, true);
    }).catch(function (e) {
      console.error('[track] 加载跟踪池失败', e);
      toast('加载跟踪池失败：无法连接后端服务', 'error');
      renderTable();
    });
  }

  function refreshPool(depth) {
    if (TK.busy) return;
    TK.busy = true;
    var btn = depth === 'full' ? $('tkRefreshFullBtn') : $('tkRefreshBtn');
    var oldText = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = '刷新中…'; }
    toast(depth === 'full' ? '全量刷新中（首次含 5 年估值历史，可能较慢）…' : '快速刷新中…', 'info');

    window.api.refreshTrack({ depth: depth || 'light' }).then(function (res) {
      var data = unwrap(res);
      if (!data) { toast(errMsg(res, '刷新失败'), 'error'); return; }
      var msg = '已刷新 ' + data.succeeded + '/' + data.total + ' 只';
      if (data.failed) msg += '，失败 ' + data.failed + ' 只';
      if (data.alerts_fired) msg += '，新增预警 ' + data.alerts_fired + ' 条';
      toast(msg + '（' + data.elapsed_sec + 's）', data.failed ? 'error' : 'success');
      pushSystemNotifications(data.notifications, data.p0_cap);
      return loadTrackPool({ force: true });
    }).catch(function (e) {
      console.error('[track] 刷新失败', e);
      toast('刷新失败：无法连接后端服务', 'error');
    }).then(function () {
      TK.busy = false;
      if (btn) { btn.disabled = false; btn.textContent = oldText; }
    });
  }

  // P0 预警的系统通知（设计稿 4.2：P0 = 应用内横幅 + 系统通知）
  // 后端已按「同规则 4 小时冷却 + 每日 5 条上限」筛过一遍，这里只负责弹窗，
  // 不再做二次节流，否则两边规则叠加会让用户完全收不到通知。
  function pushSystemNotifications(list, cap) {
    list = list || [];
    if (!list.length) return;
    if (!window.api.notify) return;
    list.forEach(function (n, i) {
      // 同时弹出多条会互相覆盖，间隔 350ms 依次弹出
      setTimeout(function () {
        window.api.notify({
          title: '【' + (n.level || 'P0') + '】' + (n.name || n.code) + ' · 持仓管家',
          body: n.title + (n.detail ? '\n' + n.detail : ''),
          code: n.code
        });
      }, i * 350);
    });
    if (cap && list.length >= cap) {
      toast('今日 P0 通知已达上限 ' + cap + ' 条，其余预警请在预警中心查看', 'info');
    }
  }

  // ==================== 详情抽屉 ====================

  function sparkline(values, color) {
    var vals = (values || []).map(function (v) { return toNum(v); });
    var idx = [], data = [];
    vals.forEach(function (v, i) { if (v !== null) { idx.push(i); data.push(v); } });
    if (data.length < 2) return '<div class="tk-spark-empty">数据积累中（至少 2 个交易日）</div>';

    var w = 300, h = 60, pad = 6;
    var xs = (vals.length - 1) || 1;
    var min = Math.min.apply(null, data), max = Math.max.apply(null, data);
    if (max === min) max = min + 1;
    function sx(i) { return pad + (w - pad * 2) * (i / xs); }
    function sy(v) { return h - pad - (h - pad * 2) * ((v - min) / (max - min)); }

    var line = '';
    for (var i = 0; i < data.length; i++) {
      line += (i === 0 ? 'M' : 'L') + sx(idx[i]).toFixed(2) + ' ' + sy(data[i]).toFixed(2);
    }
    var area = line + 'L' + sx(idx[idx.length - 1]).toFixed(2) + ' ' + (h - pad) +
      'L' + sx(idx[0]).toFixed(2) + ' ' + (h - pad) + 'Z';

    return '<svg class="tk-spark" viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none">' +
      '<path d="' + area + '" fill="' + color + '" opacity="0.12"/>' +
      '<path d="' + line + '" fill="none" stroke="' + color + '" stroke-width="1.6" ' +
      'stroke-linejoin="round" stroke-linecap="round"/>' +
      '</svg>' +
      '<div class="tk-spark-meta"><span>最低 ' + tn(min) + '</span><span>最高 ' + tn(max) + '</span></div>';
  }

  function dimDetailRows(scoreDetail) {
    var dims = (scoreDetail && scoreDetail.dims) || {};
    var labels = (scoreDetail && scoreDetail.labels) || {};
    return DIM_KEYS.map(function (k) {
      var d = dims[k] || {};
      var v = toNum(d.score);
      var label = labels[k] || DIM_FALLBACK[k];
      return '<tr>' +
        '<td>' + esc(label) + '</td>' +
        '<td class="num"><span class="tk-score ' + scoreBand(v) + '">' + (v === null ? '--' : tscore(v)) + '</span></td>' +
        '<td>' + esc(d.basis || '--') + '</td>' +
        '<td class="tk-note-cell">' + esc(d.note || '') + '</td>' +
      '</tr>';
    }).join('');
  }

  function metricRows(it, extras) {
    extras = extras || {};
    var rows = [
      ['现价', tn(it.price)],
      ['涨跌幅', tsp(it.change_pct)],
      ['PE(TTM)', tn2(it.pe_ttm)],
      ['PE 五年分位', isNil(it.pe_pct_5y) ? '--' : tp(it.pe_pct_5y)],
      ['PB', tn2(it.pb)],
      ['MA20', tn(it.ma20)],
      ['MA60', tn(it.ma60)],
      ['MA250', tn(it.ma250)],
      ['RSI14', tn2(it.rsi14)],
      ['主力净额 5 日', tyi(it.mf_net_5d)],
      ['主力净占比 5 日', isNil(it.mf_ratio) ? '--' : tp(it.mf_ratio)],
      ['量比', tn2(extras.volume_ratio_5d)],
      ['52 周高 / 低', (isNil(extras.high_52w) ? '--' : tn(extras.high_52w)) + ' / ' + (isNil(extras.low_52w) ? '--' : tn(extras.low_52w))],
      ['K 线样本', extras.bars ? extras.bars + ' 根' : '--']
    ];

    // ---- P1：风险 ----
    var rk = extras.risk || {};
    if (rk.available) {
      rows.push(['年化波动率', isNil(it.vol_annual) ? '--' : tp(it.vol_annual)]);
      rows.push(['下行波动率', isNil(rk.downside_vol) ? '--' : tp(rk.downside_vol)]);
      rows.push(['最大回撤', isNil(it.max_drawdown) ? '--' : tp(it.max_drawdown)]);
      rows.push(['回撤持续', isNil(rk.max_dd_days) ? '--' : rk.max_dd_days + ' 个交易日']);
      rows.push(['Beta / 相关', (isNil(it.beta) ? '--' : tn2(it.beta)) + ' / ' +
        (isNil(rk.corr) ? '--' : tn2(rk.corr)) + (rk.bench_name ? '（' + rk.bench_name + '）' : '')]);
      rows.push(['缩量比 20/60', isNil(rk.vol_ratio_20_60) ? '--' : tn2(rk.vol_ratio_20_60)]);
      rows.push(['ATR14 / 现价', isNil(rk.atr_pct) ? '--' : tp(rk.atr_pct)]);
      rows.push(['52 周位置', isNil(extras.position_52w) ? '--' : tp(extras.position_52w)]);
    }

    // ---- P1：基本面 ----
    var fd = extras.fundamental || {};
    if (fd.available) {
      rows.push(['报告期', fd.report_name || fd.report_date || '--']);
      rows.push(['营收同比', isNil(it.rev_yoy) ? '--' : tsp(it.rev_yoy)]);
      rows.push(['单季营收同比', isNil(fd.q_revenue_yoy) ? '--' : tsp(fd.q_revenue_yoy)]);
      rows.push(['净利同比', isNil(it.profit_yoy) ? '--' : tsp(it.profit_yoy)]);
      rows.push(['单季净利同比', isNil(fd.q_profit_yoy) ? '--' : tsp(fd.q_profit_yoy)]);
      rows.push(['毛利率', isNil(it.gross_margin) ? '--' : tp(it.gross_margin)]);
      rows.push(['加权 ROE', isNil(it.roe) ? '--' : tp(it.roe)]);
      rows.push(['资产负债率', isNil(fd.debt_ratio) ? '--' : tp(fd.debt_ratio)]);
      if (!isNil(fd.ocf)) {
        rows.push(['经营现金流', (typeof fmtMoney === 'function' ? fmtMoney(fd.ocf) : tyi(fd.ocf))]);
      }
    }

    // ---- P1：消息面 ----
    var ns = extras.news || {};
    rows.push(['公告数据源', ns.available ? '可用' : '该市场无覆盖']);
    if (ns.available) {
      rows.push(['近 90 日公告', (ns.count || 0) + ' 条（利好 ' + (ns.positive || 0) +
        ' / 利空 ' + (ns.negative || 0) + '）']);
    }
    return rows.map(function (r) {
      return '<tr><td class="tk-metric-k">' + esc(r[0]) + '</td><td class="tk-metric-v">' + esc(r[1]) + '</td></tr>';
    }).join('');
  }

  function drawerView(detail) {
    var it = detail.item || {};
    var snap = detail.snapshot || {};
    var sd = detail.score_detail || {};
    var sit = sd.situation || {};
    var extras = {};
    try { extras = JSON.parse(snap.extras || '{}') || {}; } catch (e) { extras = {}; }
    var code = it.stock_code || TK.currentCode;
    var series = detail.series || [];
    var holding = detail.holding;

    var head =
      '<div class="tk-detail-top">' +
        '<div class="tk-detail-score ' + scoreBand(sit.total) + '">' +
          '<b>' + tscore(sit.total) + '</b><span>态势分</span>' +
        '</div>' +
        '<div class="tk-detail-sum">' +
          '<div>' + situationPill(sit) +
            '<span class="tk-detail-delta ' + signClass(sit.delta) + '">' +
              (isNil(sit.delta) ? '较上期 --' : '较上期 ' + tsp(sit.delta)) + '</span>' +
          '</div>' +
          '<div class="tk-detail-sub">' +
            esc(it.stock_code) + ' · ' + esc(marketLabel(it.market)) + ' · ' +
            esc(HORIZON_LABEL[it.horizon] || '长线') + ' · ' + esc(SOURCE_LABEL[it.source] || it.source || '') +
            (it.tags ? ' · ' + esc(it.tags) : '') +
          '</div>' +
          (it.thesis ? '<div class="tk-detail-thesis">' + esc(it.thesis) + '</div>' : '') +
          '<div class="tk-detail-sub">缺失维度：' +
            esc((sit.missing_dims || []).map(function (k) { return DIM_FALLBACK[k] || k; }).join('、') || '无') +
            '｜权重按剩余维度归一化</div>' +
        '</div>' +
      '</div>';

    var holdBlock = '';
    if (holding) {
      holdBlock = '<div class="tk-section"><h5>持仓适配</h5>' +
        '<div class="tk-kv">' +
          '<div><span>持仓数量</span><b>' + tn(holding.quantity) + '</b></div>' +
          '<div><span>成本价</span><b>' + tn(holding.cost_price) + '</b></div>' +
          '<div><span>现价</span><b>' + tn(holding.current_price) + '</b></div>' +
          '<div><span>持仓权重</span><b>' + (isNil(holding.weight_pct) ? '--' : tp(holding.weight_pct)) + '</b></div>' +
          '<div><span>浮动盈亏</span><b class="' + signClass(holding.profit_pct) + '">' +
            (isNil(holding.profit_pct) ? '--' : tsp(holding.profit_pct)) + '</b></div>' +
          '<div><span>市值(CNY)</span><b>' + (typeof fmtMoney === 'function' ? fmtMoney(holding.market_value_cny) : tn(holding.market_value_cny)) + '</b></div>' +
        '</div></div>';
    }

    var dimBlock = '<div class="tk-section"><h5>七维诊断</h5>' +
      '<div class="tk-radar-wrap">' +
        '<div class="tk-radar-box">' + radarSvg(sd.dims, sd.labels) +
          '<div class="tk-radar-cap">雷达面积越大越健康；缺失维度不参与面积，仅按剩余权重归一化</div>' +
        '</div>' +
        '<div class="tk-radar-table">' +
          '<table class="tk-mini-table"><thead><tr><th>维度</th><th class="num">分值</th><th>判定依据</th><th>备注</th></tr></thead>' +
          '<tbody>' + dimDetailRows(sd) + '</tbody></table>' +
        '</div>' +
      '</div></div>';

    var timelineBlock = '<div class="tk-section"><h5>事件时间线</h5>' +
      timelineHtml(detail.timeline) + '</div>';

    var trendBlock = '<div class="tk-section"><h5>趋势（近 ' + series.length + ' 个快照）</h5>' +
      '<div class="tk-trends">' +
        '<div class="tk-trend"><span class="tk-trend-label">价格</span>' + sparkline(series.map(function (s) { return s.price; }), '#1890ff') + '</div>' +
        '<div class="tk-trend"><span class="tk-trend-label">态势分</span>' + sparkline(series.map(function (s) { return s.score_total; }), '#722ed1') + '</div>' +
        '<div class="tk-trend"><span class="tk-trend-label">PE 分位</span>' + sparkline(series.map(function (s) { return s.pe_pct_5y; }), '#fa8c16') + '</div>' +
      '</div></div>';

    var metricBlock = '<div class="tk-section"><h5>关键指标</h5>' +
      '<table class="tk-mini-table tk-kv-table"><tbody>' + metricRows(snap, extras) + '</tbody></table></div>';

    var ruleBlock = '<div class="tk-section"><h5>适用规则</h5>' +
      ((detail.rules || []).length ? '<div class="tk-rule-chips">' + detail.rules.map(function (r) {
        return '<span class="tk-rule-chip ' + (r.enabled ? '' : 'tk-rule-off') + '">' +
          '<b class="tk-lv tk-lv-' + esc((r.level || 'P1').toLowerCase()) + '">' + esc(r.level || 'P1') + '</b>' +
          esc(RULE_TYPE_LABEL[r.rule_type] || r.rule_type) + '　' + esc(ruleDesc(r)) +
          (r.code ? '' : '（通用）') + '</span>';
      }).join('') + '</div>' : '<div class="tk-empty-line">暂无适用规则</div>') +
      '</div>';

    var alertBlock = '<div class="tk-section"><h5>预警记录</h5>' +
      ((detail.alerts || []).length ? '<div class="tk-alert-list">' + detail.alerts.map(function (a) {
        return alertItemHtml(a, false);
      }).join('') + '</div>' : '<div class="tk-empty-line">暂无预警记录</div>') +
      '</div>';

    var thesisBlock = '<div class="tk-section"><h5>论点与跟踪日志</h5>' +
      '<div class="tk-thesis-form">' +
        '<select id="tkThesisKind">' +
          '<option value="check">复核</option>' +
          '<option value="thesis">论点</option>' +
          '<option value="action">操作</option>' +
          '<option value="note">备注</option>' +
        '</select>' +
        '<select id="tkThesisVerdict">' +
          '<option value="">（不判定）</option>' +
          '<option value="valid">逻辑有效</option>' +
          '<option value="weakened">逻辑弱化</option>' +
          '<option value="broken">逻辑破坏</option>' +
        '</select>' +
        '<input type="text" id="tkThesisContent" placeholder="记录本次复核结论 / 操作">' +
        '<button class="btn btn-primary btn-sm" id="tkThesisSaveBtn">记录</button>' +
      '</div>' +
      ((detail.thesis_logs || []).length ? '<div class="tk-thesis-list">' + detail.thesis_logs.map(function (l) {
        return '<div class="tk-thesis-item">' +
          '<div class="tk-thesis-head">' +
            '<span class="tk-kind">' + esc(KIND_LABEL[l.kind] || l.kind) + '</span>' +
            (l.verdict ? '<span class="tk-verdict ' + (VERDICT_CLASS[l.verdict] || '') + '">' + esc(VERDICT_LABEL[l.verdict] || l.verdict) + '</span>' : '') +
            '<span class="tk-time">' + esc(shortTime(l.created_at)) + '</span>' +
            (isNil(l.score_at_log) ? '' : '<span class="tk-time">当时态势分 ' + tscore(l.score_at_log) + '</span>') +
          '</div>' +
          '<div class="tk-thesis-text">' + esc(l.content || '') + '</div>' +
        '</div>';
      }).join('') + '</div>' : '<div class="tk-empty-line">暂无记录，建议定期写复核结论以形成决策留痕</div>') +
      '</div>';

    return head + dimBlock + timelineBlock + trendBlock + holdBlock + metricBlock +
      ruleBlock + alertBlock + thesisBlock;
  }

  function openDrawer(code, silent) {
    TK.currentCode = code;
    var mask = $('tkDrawerMask');
    if (!mask) return;
    if (!silent) {
      mask.classList.remove('hidden');
      var it = findItem(code);
      setText('tkDrawerTitle', (it && it.stock_name) || code);
      setText('tkDrawerSub', (it ? (marketLabel(it.market) + ' · ' + (HORIZON_LABEL[it.horizon] || '长线')) : ''));
      $('tkDrawerBody').innerHTML = '<div class="tk-loading">加载中…</div>';
    }

    window.api.getTrackDetail(code, 60).then(function (res) {
      var data = unwrap(res);
      if (!data) {
        $('tkDrawerBody').innerHTML = '<div class="tk-empty-line">' + esc(errMsg(res, '加载详情失败')) + '</div>';
        return;
      }
      TK.detail = data;
      var it = data.item || {};
      setText('tkDrawerTitle', it.stock_name || code);
      setText('tkDrawerSub', marketLabel(it.market) + ' · ' + (HORIZON_LABEL[it.horizon] || '长线'));
      $('tkDrawerBody').innerHTML = drawerView(data);
    }).catch(function (e) {
      console.error('[track] 详情加载失败', e);
      $('tkDrawerBody').innerHTML = '<div class="tk-empty-line">加载失败：无法连接后端服务</div>';
    });
  }

  function closeDrawer() {
    var mask = $('tkDrawerMask');
    if (mask) mask.classList.add('hidden');
    TK.currentCode = null;
    TK.detail = null;
  }

  // ==================== 预警中心 ====================

  function attributionHtml(a) {
    var items = a && a.attribution;
    if (!items) return '';
    if (!Array.isArray(items)) items = items.items || [];
    if (!items.length) return '';
    return '<div class="tk-alert-attr">' + items.map(function (x) {
      return '<span class="tk-attr-chip tk-attr-' + esc(x.kind || 'other') + '">' + esc(x.text || '') + '</span>';
    }).join('') + '</div>';
  }

  function alertItemHtml(a, withActions) {
    var level = (a.level || 'P1').toLowerCase();
    return '<div class="tk-alert-item tk-lv-border-' + esc(level) + '" data-alert-id="' + esc(a.id) + '">' +
      '<div class="tk-alert-head">' +
        '<span class="tk-lv tk-lv-' + esc(level) + '">' + esc(a.level || 'P1') + '</span>' +
        '<span class="tk-alert-title">' + esc(a.title || '') + '</span>' +
        '<span class="tk-time">' + esc(shortTime(a.triggered_at)) + '</span>' +
        '<span class="tk-alert-status tk-st-' + esc(a.status || 'new') + '">' + esc(ALERT_STATUS_LABEL[a.status] || a.status || '') + '</span>' +
      '</div>' +
      (a.detail ? '<div class="tk-alert-detail">' + esc(a.detail) + '</div>' : '') +
      attributionHtml(a) +
      (withActions ? '<div class="tk-alert-actions">' +
        '<span class="bc-link tk-op" data-aact="read">标记已读</span>' +
        '<span class="bc-link tk-op" data-aact="handled">已处理</span>' +
        '<span class="bc-link tk-op" data-aact="ignored">忽略</span>' +
        '<span class="bc-link tk-op" data-aact="detail">查看标的</span>' +
      '</div>' : '') +
    '</div>';
  }

  function loadAlerts(status) {
    if (status !== undefined) TK.alertStatus = status;
    var q = TK.alertStatus ? { status: TK.alertStatus, limit: 150 } : { limit: 150 };
    return window.api.getTrackAlerts(q).then(function (res) {
      var data = unwrap(res);
      var body = $('tkAlertsBody');
      if (!data) { if (body) body.innerHTML = '<div class="tk-empty-line">加载预警失败</div>'; return; }
      TK.alerts = data.items || [];
      updateBadges(data.unread);
      if (!body) return;
      if (!TK.alerts.length) {
        body.innerHTML = '<div class="tk-empty-line">暂无预警记录</div>';
        return;
      }
      body.innerHTML = TK.alerts.map(function (a) { return alertItemHtml(a, true); }).join('');
    }).catch(function (e) {
      console.error('[track] 预警加载失败', e);
      var body = $('tkAlertsBody');
      if (body) body.innerHTML = '<div class="tk-empty-line">加载失败：无法连接后端服务</div>';
    });
  }

  function updateAlertStatus(alertId, status) {
    window.api.updateTrackAlert(alertId, { status: status }).then(function (res) {
      if (res && res.error) { toast(errMsg(res, '操作失败'), 'error'); return; }
      toast('已标记为' + (ALERT_STATUS_LABEL[status] || status), 'success');
      loadAlerts();
      syncPoolSilently();
    });
  }

  function syncPoolSilently() {
    window.api.getTrackPool().then(function (res) {
      var data = unwrap(res);
      if (!data) return;
      TK.items = data.items || [];
      TK.stats = data.stats || {};
      renderAll();
    });
  }

  // ==================== 规则设置 ====================

  // 规则参数模板：优先用后端下发的 meta.templates（唯一语义来源），
  // 后端未重启时退化为这份内置副本，保证界面不至于整块不可用。
  var RULE_TEMPLATES_FALLBACK = {
    price: [['op', '方向', [['<=', '跌破'], ['>=', '突破']], '<='],
            ['value_pct', '距成本 %', null, -8]],
    pct_change: [['op', '方向', [['<=', '跌幅超过'], ['>=', '涨幅超过']], '<='],
                 ['value', '幅度 %', null, -5]],
    ma_break: [['op', '判定', [['cross_down', '跌破（边沿）'], ['cross_up', '站上（边沿）'],
                              ['below', '持续在下方'], ['above', '持续在上方']], 'cross_down'],
               ['ma', '均线', [[5, 'MA5'], [20, 'MA20'], [60, 'MA60'], [250, 'MA250']], 60]],
    macd_cross: [['op', '形态', [['dead', '死叉'], ['golden', '金叉']], 'dead']],
    rsi: [['op', '方向', [['>=', '高于'], ['<=', '低于']], '>='],
          ['value', 'RSI 值', [[70, '70'], [80, '80'], [20, '20'], [30, '30']], 80]],
    valuation: [['metric', '指标', [['pe_pct_5y', 'PE 五年分位'], ['pb_pct_5y', 'PB 五年分位'],
                                    ['dy', '股息率'], ['pe_ttm', 'PE(TTM)']], 'pe_pct_5y'],
                ['op', '方向', [['>=', '高于'], ['<=', '低于']], '>='],
                ['value', '阈值', null, 80]],
    capital: [['metric', '指标', [['streak_out', '连续净流出天数'], ['net_1d', '单日主力净额(元)'],
                                  ['net_5d', '5 日主力净额(元)']], 'streak_out'],
              ['op', '方向', [['>=', '大于'], ['<=', '小于']], '>='],
              ['value', '阈值', null, 3]],
    event: [['sentiment', '方向', [['bad', '负面'], ['good', '正面'], ['any', '全部']], 'bad'],
            ['min_importance', '最低重要性', [[3, '高'], [2, '中'], [0, '不限']], 3],
            ['window_days', '回看天数', [[7, '7 日'], [30, '30 日'], [90, '90 日']], 7]],
    weight: [['scope', '口径', [['single', '单一标的'], ['portfolio', '前三大合计']], 'single'],
             ['op', '方向', [['>=', '大于'], ['<=', '小于']], '>='],
             ['value', '阈值 %', null, 25]]
  };
  // 这几个键必须保留原样交给后端，不能 parseFloat/parseInt
  var RULE_STRING_KEYS = { op: 1, ref: 1, metric: 1, sentiment: 1, scope: 1 };
  // 这几个键在后端是数值语义（比较 / int()），即使是下拉控件也必须转成数字。
  // 反例：RSI 阈值的下拉选项是 70/80/20/30，若按字符串回传，
  // 后端 `rsi <= "30"` 会直接抛 TypeError，把整轮刷新带崩。
  var RULE_NUM_KEYS = { value: 1, value_pct: 1, ma: 1, min_importance: 1, window_days: 1 };

  function ruleTemplates() {
    var t = (TK.meta && TK.meta.templates) || null;
    return (t && Object.keys(t).length) ? t : RULE_TEMPLATES_FALLBACK;
  }

  function ruleParamInputs(type) {
    var tpl = ruleTemplates()[type];
    if (!tpl) return '';
    return tpl.map(function (item) {
      var k = item[0], label = item[1], opts = item[2], def = item[3];
      if (opts) {
        return '<select class="tk-rp" data-k="' + esc(k) + '" title="' + esc(label) + '">' +
          opts.map(function (o) {
            return '<option value="' + esc(o[0]) + '"' +
              (String(o[0]) === String(def) ? ' selected' : '') + '>' + esc(o[1]) + '</option>';
          }).join('') + '</select>';
      }
      return '<input class="tk-rp" data-k="' + esc(k) + '" type="number" step="any" value="' +
        esc(def) + '" title="' + esc(label) + '">';
    }).join('') + '<span class="tk-rp-unit">' + esc(typeLabelOf(type)) + '</span>';
  }

  function typeLabelOf(type) {
    if (type === 'price') return '% 成本';
    if (type === 'pct_change') return '% 单日';
    if (type === 'weight') return '% 权重';
    if (type === 'valuation') return '分位 / 倍数';
    if (type === 'capital') return '值';
    return '';
  }

  function collectRuleParams() {
    var type = $('tkRuleType').value;
    var params = {};
    var nodes = document.querySelectorAll('#tkRuleParamHint .tk-rp');
    for (var i = 0; i < nodes.length; i++) {
      var k = nodes[i].getAttribute('data-k');
      var v = nodes[i].value;
      if (RULE_STRING_KEYS[k]) params[k] = v;
      else if (RULE_NUM_KEYS[k]) {
        var num = parseFloat(v);
        params[k] = isNaN(num) ? v : num;
      } else params[k] = v;
    }
    if (type === 'price') params.ref = 'cost';
    return { rule_type: type, params: params };
  }

  // 规则参数 → 人类可读描述
  function ruleDesc(rule) {
    var p = (rule && rule.params) || {};
    var op = p.op;
    var cmp = op === '<=' ? '≤' : (op === '>=' ? '≥' : (op === '<' ? '<' : (op === '>' ? '>' : op)));
    if (rule.rule_type === 'price') {
      return '现价距成本 ' + cmp + ' ' + p.value_pct + '%';
    }
    if (rule.rule_type === 'pct_change') {
      return '单日涨跌幅 ' + cmp + ' ' + p.value + '%';
    }
    if (rule.rule_type === 'ma_break') {
      var maOp = { cross_down: '跌破', cross_up: '站上', below: '持续在下方', above: '持续在上方' };
      return (maOp[op] || op) + ' MA' + (p.ma || 60);
    }
    if (rule.rule_type === 'macd_cross') {
      return 'MACD ' + (op === 'golden' ? '金叉' : '死叉');
    }
    if (rule.rule_type === 'rsi') {
      return 'RSI14 ' + cmp + ' ' + p.value;
    }
    if (rule.rule_type === 'valuation') {
      var vm = { pe_pct_5y: 'PE 五年分位', pb_pct_5y: 'PB 五年分位', dy: '股息率', pe_ttm: 'PE(TTM)' };
      return (vm[p.metric] || p.metric) + ' ' + cmp + ' ' + p.value;
    }
    if (rule.rule_type === 'capital') {
      var cm = { streak_out: '主力连续净流出', net_1d: '单日主力净额', net_5d: '5 日主力净额',
                 net_10d: '10 日主力净额', net_20d: '20 日主力净额' };
      if (p.metric === 'streak_out') return cm.streak_out + ' ' + cmp + ' ' + p.value + ' 日';
      return (cm[p.metric] || p.metric) + ' ' + cmp + ' ' + tyi(p.value);
    }
    if (rule.rule_type === 'event') {
      var sm = { bad: '负面', good: '正面', any: '任意' };
      var im = { 3: '高', 2: '中', 0: '不限' };
      return (sm[p.sentiment] || '任意') + '公告（重要性≥' + (im[p.min_importance] || p.min_importance) +
        '，近 ' + (p.window_days || 7) + ' 日）';
    }
    if (rule.rule_type === 'weight') {
      var scope = p.scope === 'portfolio' ? '前三大合计权重' : '单一标的权重';
      return scope + ' ' + cmp + ' ' + p.value + '%';
    }
    return JSON.stringify(p);
  }

  function ruleCodeSelect() {
    var sel = $('tkRuleCode');
    if (!sel) return;
    var cur = sel.value;
    var opts = ['<option value="">通用（所有标的）</option>'];
    TK.items.forEach(function (it) {
      opts.push('<option value="' + esc(it.stock_code) + '">' + esc(it.stock_name || it.stock_code) +
        '（' + esc(it.stock_code) + '）</option>');
    });
    sel.innerHTML = opts.join('');
    if (cur) sel.value = cur;
  }

  function loadRules() {
    // 规则管理面板需要列出已停用的规则，才能再次启用
    return loadRuleMeta().then(function () {
      return window.api.getTrackRules(null, true);
    }).then(function (res) {
      var data = unwrap(res);
      TK.rules = Array.isArray(data) ? data : [];
      renderRules();
    }).catch(function (e) {
      console.error('[track] 规则加载失败', e);
      var box = $('tkRulesList');
      if (box) box.innerHTML = '<div class="tk-empty-line">加载失败：无法连接后端服务</div>';
    });
  }

  function renderRules() {
    var box = $('tkRulesList');
    if (!box) return;
    ruleCodeSelect();
    if (!TK.rules.length) {
      box.innerHTML = '<div class="tk-empty-line">暂无规则，可在上方新增</div>';
      return;
    }
    box.innerHTML = TK.rules.map(function (r) {
      return '<div class="tk-rule-item' + (r.enabled ? '' : ' tk-rule-item-off') + '" data-rule-id="' + esc(r.id) + '">' +
        '<span class="tk-lv tk-lv-' + esc((r.level || 'P1').toLowerCase()) + '">' + esc(r.level || 'P1') + '</span>' +
        '<span class="tk-rule-name">' + esc(RULE_TYPE_LABEL[r.rule_type] || r.rule_type) + '</span>' +
        '<span class="tk-rule-params">' + esc(ruleDesc(r)) + '</span>' +
        '<span class="tk-rule-scope">' + (r.code ? esc(r.code) : '通用') + '</span>' +
        '<span class="tk-rule-note">' + esc(r.note || '') + '</span>' +
        '<span class="tk-rule-cd">冷却 ' + (r.cooldown_min || 0) + ' 分</span>' +
        '<span class="bc-link tk-op" data-ract="toggle">' + (r.enabled ? '停用' : '启用') + '</span>' +
        '<span class="bc-link tk-op tk-op-danger" data-ract="del">删除</span>' +
      '</div>';
    }).join('');
  }

  function loadRuleMeta() {
    if (!window.api.getTrackRuleMeta) return Promise.resolve(TK.meta);
    return window.api.getTrackRuleMeta().then(function (res) {
      var m = unwrap(res);
      if (m && m.templates && Object.keys(m.templates).length) {
        TK.meta = m;
        renderRuleTypeOptions();
      }
    }).catch(function (e) {
      console.warn('[track] 规则元数据加载失败，使用内置模板', e);
    });
  }

  // 规则类型下拉：按后端下发的分类分组渲染（唯一来源在后端 RULE_CATEGORY）
  function renderRuleTypeOptions() {
    var sel = $('tkRuleType');
    if (!sel) return;
    var types = (TK.meta && TK.meta.types) || Object.keys(RULE_TEMPLATES_FALLBACK);
    var cat = (TK.meta && TK.meta.category) || {};
    var cur = sel.value;
    var groups = {};
    types.forEach(function (t) {
      var c = cat[t] || '其他';
      (groups[c] = groups[c] || []).push(t);
    });
    var html = '';
    Object.keys(groups).forEach(function (c) {
      html += '<optgroup label="' + esc(c) + '">' + groups[c].map(function (t) {
        return '<option value="' + esc(t) + '">' + esc(RULE_TYPE_LABEL[t] || t) + '</option>';
      }).join('') + '</optgroup>';
    });
    sel.innerHTML = html;
    if (cur) sel.value = cur;
    var hint = $('tkRuleParamHint');
    if (hint) hint.innerHTML = ruleParamInputs(sel.value);
  }

  // ==================== 事件绑定 ====================

  function bindEvents() {
    // 工具栏
    var addBtn = $('tkAddBtn');
    if (addBtn) addBtn.addEventListener('click', function () { openAddModal(); });
    var rBtn = $('tkRefreshBtn');
    if (rBtn) rBtn.addEventListener('click', function () { refreshPool('light'); });
    var rfBtn = $('tkRefreshFullBtn');
    if (rfBtn) rfBtn.addEventListener('click', function () { refreshPool('full'); });
    var alBtn = $('tkAlertsBtn');
    if (alBtn) alBtn.addEventListener('click', function () {
      openModalSafe('tkAlertsModal');
      loadAlerts();
    });
    var ruBtn = $('tkRulesBtn');
    if (ruBtn) ruBtn.addEventListener('click', function () {
      openModalSafe('tkRulesModal');
      loadRules();
    });
    var raBtn = $('tkReadAllBtn');
    if (raBtn) raBtn.addEventListener('click', function () {
      window.api.readAllTrackAlerts().then(function () {
        toast('已全部标记为已读', 'success');
        loadAlerts();
        syncPoolSilently();
      });
    });

    // 过滤与搜索
    var filters = $('tkFilters');
    if (filters) {
      filters.addEventListener('click', function (e) {
        var chip = e.target.closest('.tk-chip');
        if (!chip) return;
        TK.filter = chip.getAttribute('data-filter');
        Array.prototype.forEach.call(filters.querySelectorAll('.tk-chip'), function (c) {
          c.classList.toggle('active', c === chip);
        });
        renderTable();
      });
    }
    var search = $('tkSearch');
    if (search) {
      search.addEventListener('input', function () {
        TK.keyword = this.value;
        renderTable();
      });
    }

    // 排序
    var table = document.querySelector('.tk-table');
    if (table) {
      table.querySelectorAll('.tk-th-sortable').forEach(function (th) {
        th.addEventListener('click', function () {
          var key = th.getAttribute('data-sort');
          if (TK.sortKey === key) TK.sortDir = (TK.sortDir === 'desc' ? 'asc' : 'desc');
          else { TK.sortKey = key; TK.sortDir = 'desc'; }
          renderTable();
        });
      });
    }

    // 表格行操作（委托）
    var tbody = $('tkBody');
    if (tbody) {
      tbody.addEventListener('click', function (e) {
        var tr = e.target.closest('tr.tk-row');
        if (!tr) return;
        var code = tr.getAttribute('data-code');
        var act = e.target.getAttribute('data-act');
        if (act === 'detail') { openDrawer(code); return; }
        if (act === 'remove') {
          var it = findItem(code);
          removeItem(it, code);
          return;
        }
        openDrawer(code);
      });
    }

    // 抽屉
    var dClose = $('tkDrawerClose');
    if (dClose) dClose.addEventListener('click', closeDrawer);
    var dMask = $('tkDrawerMask');
    if (dMask) {
      dMask.addEventListener('click', function (e) { if (e.target === dMask) closeDrawer(); });
    }
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        var mask = $('tkDrawerMask');
        if (mask && !mask.classList.contains('hidden')) closeDrawer();
      }
    });

    // 抽屉内动作（委托）
    var dBody = $('tkDrawerBody');
    if (dBody) {
      dBody.addEventListener('click', function (e) {
        if (e.target.id === 'tkThesisSaveBtn') { saveThesis(); return; }
        var chip = e.target.closest('.tk-chip');
        if (chip && chip.hasAttribute('data-astatus')) { loadAlerts(chip.getAttribute('data-astatus')); return; }
      });
    }

    // 加入跟踪弹窗
    var save = $('tkAddSaveBtn');
    if (save) save.addEventListener('click', saveNewItem);

    // 预警弹窗状态筛选与操作
    var am = $('tkAlertsModal');
    if (am) {
      am.addEventListener('click', function (e) {
        var chip = e.target.closest('.tk-chip[data-astatus]');
        if (chip) {
          Array.prototype.forEach.call(am.querySelectorAll('.tk-chip[data-astatus]'), function (c) {
            c.classList.toggle('active', c === chip);
          });
          loadAlerts(chip.getAttribute('data-astatus'));
          return;
        }
        var act = e.target.getAttribute('data-aact');
        if (!act) return;
        var item = e.target.closest('.tk-alert-item');
        if (!item) return;
        var id = item.getAttribute('data-alert-id');
        if (act === 'detail') { closeModalSafe('tkAlertsModal'); openDrawerItem(item); return; }
        updateAlertStatus(id, act);
      });
    }

    // 规则弹窗
    var rt = $('tkRuleType');
    if (rt) {
      var syncParams = function () {
        var hint = $('tkRuleParamHint');
        if (hint) hint.innerHTML = ruleParamInputs(rt.value);
      };
      rt.addEventListener('change', syncParams);
      syncParams();
    }
    var ra = $('tkRuleAddBtn');
    if (ra) ra.addEventListener('click', function () {
      var payload = collectRuleParams();
      payload.level = $('tkRuleLevel').value;
      var codeVal = $('tkRuleCode') ? $('tkRuleCode').value : '';
      if (codeVal) payload.code = codeVal;
      window.api.addTrackRule(payload).then(function (res) {
        if (res && res.error) { toast(errMsg(res, '新增规则失败'), 'error'); return; }
        toast('规则已新增', 'success');
        loadRules();
      });
    });
    var rl = $('tkRulesList');
    if (rl) {
      rl.addEventListener('click', function (e) {
        var act = e.target.getAttribute('data-ract');
        if (!act) return;
        var item = e.target.closest('.tk-rule-item');
        if (!item) return;
        var id = parseInt(item.getAttribute('data-rule-id'), 10);
        var rule = TK.rules.filter(function (r) { return r.id === id; })[0];
        if (act === 'del') {
          if (!window.confirm('确定删除该规则？历史预警记录会保留。')) return;
          window.api.deleteTrackRule(id).then(function () { toast('规则已删除', 'success'); loadRules(); });
        } else if (act === 'toggle' && rule) {
          window.api.updateTrackRule(id, { enabled: rule.enabled ? 0 : 1 }).then(function () {
            toast(rule.enabled ? '规则已停用' : '规则已启用', 'success');
            loadRules();
          });
        }
      });
    }
  }

  function openDrawerItem(alertEl) {
    var titleEl = alertEl.querySelector('.tk-alert-title');
    if (!titleEl) return;
    var text = titleEl.textContent || '';
    var m = text.match(/[A-Z]{0,2}\d{4,6}|[A-Z]{1,5}\b/);
    var found = null;
    for (var i = 0; i < TK.items.length; i++) {
      var it = TK.items[i];
      if (text.indexOf(it.stock_code) >= 0 || (it.stock_name && text.indexOf(it.stock_name) >= 0)) {
        found = it; break;
      }
    }
    if (found) openDrawer(found.stock_code);
    else if (m) openDrawer(m[0]);
    else toast('无法从预警标题定位标的', 'error');
  }

  function openModalSafe(id) {
    var el = $(id);
    if (!el) return;
    el.classList.remove('hidden');
  }

  function closeModalSafe(id) {
    var el = $(id);
    if (!el) return;
    el.classList.add('hidden');
  }

  function openAddModal() {
    setText('tkAddCode', '');
    setText('tkAddName', '');
    var codeEl = $('tkAddCode');
    if (codeEl) codeEl.value = '';
    var nameEl = $('tkAddName');
    if (nameEl) nameEl.value = '';
    var tagsEl = $('tkAddTags');
    if (tagsEl) tagsEl.value = '';
    var thEl = $('tkAddThesis');
    if (thEl) thEl.value = '';
    openModalSafe('tkAddModal');
    if (codeEl) codeEl.focus();
  }

  function saveNewItem() {
    var code = ($('tkAddCode').value || '').trim();
    if (!code) { toast('请填写股票代码', 'error'); return; }
    var payload = {
      code: code,
      name: ($('tkAddName').value || '').trim() || undefined,
      tags: ($('tkAddTags').value || '').trim(),
      thesis: ($('tkAddThesis').value || '').trim(),
      horizon: $('tkAddHorizon').value,
      source: 'manual'
    };
    window.api.addTrackItem(payload).then(function (res) {
      if (res && res.error) { toast(errMsg(res, '加入失败'), 'error'); return; }
      toast('已加入跟踪池', 'success');
      closeModalSafe('tkAddModal');
      return loadTrackPool({ force: true });
    });
  }

  function removeItem(it, code) {
    if (!it) return;
    var extra = (it.source === 'holding')
      ? '\n注意：该标的来自持仓，移除后不会被持仓同步自动加回。'
      : '';
    if (!window.confirm('确定将 ' + (it.stock_name || code) + ' 移出跟踪池？\n历史快照与论点日志会保留。' + extra)) return;
    window.api.deleteTrackItem(it.id).then(function (res) {
      if (res && res.error) { toast(errMsg(res, '移除失败'), 'error'); return; }
      toast('已移出跟踪池', 'success');
      if (TK.currentCode === code) closeDrawer();
      return loadTrackPool({ force: true });
    });
  }

  function saveThesis() {
    var code = TK.currentCode;
    if (!code) return;
    var content = ($('tkThesisContent').value || '').trim();
    if (!content) { toast('请填写复核内容', 'error'); return; }
    var payload = {
      kind: $('tkThesisKind').value,
      verdict: $('tkThesisVerdict').value || undefined,
      content: content
    };
    var sit = (TK.detail && TK.detail.score_detail && TK.detail.score_detail.situation) || {};
    if (sit.total != null) payload.score_at_log = sit.total;
    window.api.addTrackThesis(code, payload).then(function (res) {
      if (res && res.error) { toast(errMsg(res, '记录失败'), 'error'); return; }
      toast('已记录', 'success');
      openDrawer(code, true);
    });
  }

  // ==================== 对外接口 ====================

  window.tkRefresh = function (depth) { refreshPool(depth || 'light'); };
  window.loadTrackPool = loadTrackPool;
  window.tkOpenDrawer = openDrawer;
  window.isTrackingViewVisible = function () {
    var v = $('trackingView');
    return !!v && !v.classList.contains('hidden');
  };

  // 启动后静默同步未读预警数（不弹 toast；后端未就绪时静默失败）
  window.tkSyncBadge = function () {
    window.api.getTrackAlerts({ status: 'new', limit: 1 }).then(function (res) {
      var data = unwrap(res);
      if (data) updateBadges(data.unread);
    }).catch(function () { /* 静默 */ });
  };

  function init() {
    // 点击系统通知 -> 切到跟踪页并打开对应标的抽屉
    if (window.api.onNotifyClick) {
      window.api.onNotifyClick(function (payload) {
        if (!payload || !payload.code) return;
        if (typeof window.switchView === 'function') window.switchView('tracking');
        setTimeout(function () {
          if (findItem(payload.code)) openDrawer(payload.code);
        }, 260);
      });
    }
    // 只绑定事件。数据在切到「标的跟踪」页时按需加载，避免应用启动即发请求。
    bindEvents();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
