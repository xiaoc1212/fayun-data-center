/* 筛选、计数、勾选和整行点击的纯计算，不碰页面和网络。浏览器里是 window.VM，测试里用 node 直接加载。 */
(function (root, make) {
  if (typeof module === "object" && module.exports) module.exports = make();
  else root.VM = make();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  /* ==================== 统一列模型 ====================
     安得普通中心、芜湖清水、恒安、敏思达共用这一套列：顺序、宽度、位置都在这里定，各页只填内容。
     宽度按微软雅黑下的最长内容定：11 位手机号、8 位新能源车牌、19 位 CP 单号、4 个字的平台状态都放得下。
     cap 是表头下的小字；空名称由各页给出（依据、单位、单号）。收货地宽度为 0，吃掉剩余宽度，长地址一律省略号。
     敏思达的待发计划还没有车，用同一套列去掉车牌、司机和目标群，时间列写计划日期，宽度不变。
     账号和目标群平时写在「发货地」第二行，表格够宽时才拆成独立列（见 workbench.css 的三档列宽）。 */
  var COLS = [
    { key: "pick", name: "", width: 34 },
    { key: "code", name: "能不能发", cap: "系统判断", width: 94 },
    { key: "time", name: "发车时间", width: 92 },
    { key: "status", name: "平台状态", cap: "平台原文", width: 72 },
    { key: "whole", name: "齐套", cap: "已发车/总单", width: 74 },
    { key: "plate", name: "车牌", cap: "写进群消息", width: 88 },
    { key: "basis", name: "", width: 80, own: true },
    { key: "driver", name: "司机", cap: "电话", width: 92 },
    { key: "from", name: "发货地", cap: "账号 · 目标群", width: 124 },
    { key: "account", name: "账号", width: 68, wide: true },
    { key: "group", name: "目标群", width: 112, wide: true },
    { key: "to", name: "收货地", width: 0 },
    { key: "qty", name: "", cap: "合计", width: 56, num: true },
    { key: "volume", name: "方", cap: "合计", width: 76, num: true },
    { key: "gross", name: "吨", cap: "合计", width: 54, num: true },
    { key: "no", name: "", width: 162 }
  ];
  // 提醒标签：筛选项和表格里的标签都从这里取，保证一字不差
  var TAGS = { edited: "消息已手改", old: "含已发旧单", partial: "部分发车", manual: "要人工发", transit: "在途车牌不同", nomatch: "未匹配仓库",
    plateDiff: "车牌录入不同", driverDiff: "司机录入不同", suspect: "疑似同车" };
  function tagsOf(u, edited) {
    return [u.hasSent && TAGS.old, u.manual && TAGS.manual, u.partial && TAGS.partial, transitDiffers(u) && TAGS.transit,
      u.fallbackName && TAGS.nomatch, u.plateDiff && TAGS.plateDiff, u.driverDiff && TAGS.driverDiff, u.suspect && TAGS.suspect, edited && TAGS.edited].filter(Boolean);
  }
  function transitDiffers(u) { return !!(u.transitPlate && u.plate && u.transitPlate !== u.plate); }
  function statusText(x) { return x === "30" ? "未发车" : x; }
  // 表格里只放得下几个字，完整原因在右侧详情里
  function brief(u) {
    var n = (u.pendingList || []).length;
    switch (u.code) {
      case "ready": return "";
      case "held": return n ? "还差 " + n + " 张" : "还有单没发车";
      case "sent": return u.reason;
      case "departed": return u.manualDeparted ? "人工确认" : "只可预览";
      case "before14": return u.refetch ? "请重新获取" : "到点后再看";
      default: return { unverified: "等下一轮再查", mixed: "先核对再发", repost: "发后改过车牌", uncertain: "去群里核对", stale: "请重新获取",
        corrupt: "记录读不出来", pending: "只可导出", confirm: "要人工确认", unmatched: "请重新获取", departure: "还没离场", wait22: "无司机未发车", expired: "无司机未发车",
        signed: "已签收不补发" }[u.code] || u.reason || "";
    }
  }

  function words(text) { return String(text || "").toLowerCase().split(/[,，、;；\s]+/).filter(Boolean); }

  function textOf(u) {
    var parts = [u.plate, u.transitPlate, u.fixedPlate, u.driver, u.phone, u.site, u.account, u.destination, u.address,
      u.warehouses, u.customers, u.orderNos];
    (u.lines || []).forEach(function (x) { parts.push(x.cp, x.plate, x.ocr, x.address, x.dest); });
    return parts.flat(Infinity).filter(Boolean).join(" ").toLowerCase();
  }

  // 同一组里命中任一项即可，不同组要同时符合；一项都没勾等于不限。多个搜索词命中任一个即可。
  function passes(u, groups, picked, terms, skip) {
    if (terms.length) {
      if (u._text == null) u._text = textOf(u);
      if (!terms.some(function (t) { return u._text.indexOf(t) >= 0; })) return false;
    }
    return groups.every(function (g) {
      var want = picked[g.key] || [];
      return g.key === skip || !want.length || g.values(u).some(function (v) { return want.indexOf(v) >= 0; });
    });
  }
  function filter(units, groups, picked, query) {
    var terms = words(query);
    return units.filter(function (u) { return passes(u, groups, picked, terms); });
  }

  // 每个选项的数量按「其他组的筛选」计算。固定选项数量为 0 也保留，位置不跳；数据里的新选项排在后面。
  function facets(units, groups, picked, query) {
    var terms = words(query);
    return groups.map(function (g) {
      var count = {}, order = (g.options || []).slice(), want = picked[g.key] || [];
      units.forEach(function (u) {
        var ok = passes(u, groups, picked, terms, g.key);
        g.values(u).forEach(function (v) {
          if (order.indexOf(v) < 0) order.push(v);
          if (ok) count[v] = (count[v] || 0) + 1;
        });
      });
      want.forEach(function (v) { if (order.indexOf(v) < 0) order.push(v); });
      var opts = order.map(function (v) {
        return g.fixed
          ? { value: v, count: count[v] || 0, on: true, fixed: true }
          : { value: v, count: count[v] || 0, on: want.indexOf(v) >= 0 };
      });
      if (g.hideZero && !g.fixed) opts = opts.filter(function (o) { return o.count > 0 || o.on; });
      return { key: g.key, label: g.label, alert: !!g.alert, fixed: !!g.fixed, fixedTip: g.fixedTip || "", line: g.line || 3, options: opts };
    });
  }
  function toggle(picked, group, value) {
    var next = Object.assign({}, picked), list = (picked[group] || []).slice(), i = list.indexOf(value);
    if (i >= 0) list.splice(i, 1); else list.push(value);
    if (list.length) next[group] = list; else delete next[group];
    return next;
  }

  // 要二次确认的车（未齐套、未核实、重发、含已发旧单），必须在详情里确认过才能进入群发预览
  function ready(u, confirmed) { return !!u.canSend && (!u.ack || confirmed[u.id] === u.ack); }

  /* 勾选袋：两个分页共用，切分页、改筛选都不清空。
     被所在分页的筛选挡住的车只计数提醒，不导出也不发群；onlyPage 有值时只操作那一个分页。 */
  function bag(units, selected, shown, confirmed, onlyPage) {
    var out = { usable: [], hidden: [], elsewhere: [], send: [], blocked: [], pages: {} };
    units.forEach(function (u) {
      if (!selected[u.id]) return;
      if (!shown[u.id]) { out.hidden.push(u); return; }
      if (onlyPage && u.page !== onlyPage) { out.elsewhere.push(u); return; }
      out.usable.push(u);
      out.pages[u.page] = (out.pages[u.page] || 0) + 1;
      (ready(u, confirmed) ? out.send : out.blocked).push(u);
    });
    return out;
  }
  function exportKeys(units) {
    return units.reduce(function (a, u) { return a.concat(u.keys, u.pendingKeys || []); }, []);
  }

  // 整行点击：勾选格、按钮链接输入框、正在选中文字，都不打开详情
  function rowClick(hit) {
    return hit.pickCell || hit.control || String(hit.selection || "").trim() ? "" : "open";
  }
  // 右侧该显示哪一辆：并排放得下时默认带出本页第一辆；手动关掉后不再自动打开；窄屏详情会盖住表格，只在点击后打开
  function autoOpen(ids, open, opt) {
    if (!opt.wide) return opt.auto ? "" : open;
    if (opt.shut) return "";
    return ids.indexOf(open) >= 0 ? open : ids[0] || "";
  }
  function step(ids, current, by) {
    var i = ids.indexOf(current);
    return i < 0 ? ids[0] || "" : ids[Math.max(0, Math.min(ids.length - 1, i + by))];
  }

  // 清水子行：异常车默认展开，正常车默认收起；单独点过的以点的为准，「全部展开/收起」覆盖全部
  function unfolded(u, fold) {
    if (fold.one && fold.one[u.id] != null) return fold.one[u.id];
    if (fold.all != null) return fold.all;
    return ["ready", "sent", "repost", "departed", "signed"].indexOf(u.code) < 0;
  }

  // 重新获取后：原文没变就保留手改，原文变了就收起来提示重新核对，不直接套用
  function reconcileDrafts(drafts, units) {
    var by = {}, keep = {}, lost = {};
    units.forEach(function (u) { by[u.id] = u; });
    Object.keys(drafts).forEach(function (id) {
      if (by[id] && by[id].message === drafts[id].base) keep[id] = drafts[id];
      else if (by[id]) lost[id] = drafts[id].text;
    });
    return { keep: keep, lost: lost };
  }

  function sum(units, key) { return units.reduce(function (a, u) { return a + Number(u[key] || 0); }, 0); }

  // ==================== 分群唯一归属与模拟发群 ====================
  var BASE_SITES = {
    annto: [
      { key: "无锡", label: "无锡基干中心", full: "无锡基干中心" },
      { key: "芜湖基干", label: "芜湖基干中心", full: "芜湖基干中心" },
      { key: "芜湖清水", label: "芜湖清水基干中心", full: "芜湖清水基干中心" },
      { key: "合肥", label: "合肥基干中心", full: "合肥基干中心" },
      { key: "滁州", label: "滁州服务中心", full: "滁州服务中心" },
      { key: "武汉", label: "武汉基干中心", full: "武汉基干中心" },
      { key: "重庆", label: "重庆基干中心", full: "重庆基干中心" },
      { key: "潍坊", label: "潍坊配送中心", full: "潍坊配送中心" },
      { key: "临沂", label: "临沂配送中心", full: "临沂配送中心" }
    ],
    hengan: [
      { key: "山东基地", label: "山东基地", full: "山东基地" },
      { key: "上虞基地", label: "上虞基地", full: "上虞基地" },
      { key: "芜湖基地", label: "芜湖基地", full: "芜湖基地" }
    ],
    konka: [
      { key: "康佳", label: "康佳", full: "康佳" },
      { key: "新飞", label: "新飞", full: "新飞" }
    ]
  };

  function routeSites(r) {
    if (!r) return [];
    var raw = Array.isArray(r.sites) ? r.sites : String(r.words || "").split(/[,，、;；\s]+/);
    var out = [];
    raw.forEach(function (x) {
      var s = String(x || "").trim();
      if (s && out.indexOf(s) < 0) out.push(s);
    });
    return out;
  }

  function routeForPlatform(r, platform) {
    var rp = String((r && r.platform) || "").trim();
    return rp === "" || rp === "*" || rp === platform;
  }

  function normalizeSite(platform, raw) {
    var s = String(raw || "").trim();
    if (!s) return null;
    if (platform === "annto") {
      if (/芜湖清水/.test(s)) {
        var qsFull = s.indexOf("中心") >= 0 ? s : "芜湖清水基干中心";
        return { key: "芜湖清水", label: qsFull, full: qsFull };
      }
      if (/芜湖/.test(s)) {
        var whFull = s.indexOf("中心") >= 0 ? s : "芜湖基干中心";
        return { key: "芜湖基干", label: whFull, full: whFull };
      }
      var k = s.replace(/(基干|服务|配送)中心$/, "") || s;
      return { key: k, label: s, full: s };
    }
    if (platform === "hengan") {
      var b = s.replace(/基地$/, "") + "基地";
      return { key: b, label: b, full: b };
    }
    return { key: s, label: s, full: s };
  }

  function sitePool(platform, units, metaSites, excelOnlySites) {
    if (!platform || platform === "*") {
      var merged = [], seenAll = {};
      ["annto", "hengan", "konka"].forEach(function (p) {
        sitePool(p, units, metaSites, excelOnlySites).forEach(function (item) {
          if (!seenAll[item.key]) { seenAll[item.key] = 1; merged.push(item); }
        });
      });
      return merged;
    }
    var excl = (excelOnlySites || []).map(function (x) { return String(x || "").trim(); }).filter(Boolean);
    var excluded = function (obj) {
      return excl.some(function (e) { return e === obj.full || obj.full.indexOf(e) >= 0 || e.indexOf(obj.key) >= 0; });
    };
    var out = [], byKey = {};
    function pushRaw(raw, fromData) {
      var obj = typeof raw === "string" ? normalizeSite(platform, raw) : raw;
      if (!obj || !obj.key || (platform === "annto" && excluded(obj))) return;
      if (byKey[obj.key]) {
        if (fromData && obj.full && (platform !== "annto" || obj.full.indexOf("中心") >= 0)) {
          byKey[obj.key].label = obj.label;
          byKey[obj.key].full = obj.full;
        }
        return;
      }
      var item = { key: obj.key, label: obj.label, full: obj.full };
      byKey[obj.key] = item;
      out.push(item);
    }
    (BASE_SITES[platform] || []).forEach(function (x) { pushRaw(x, false); });
    (units || []).forEach(function (u) {
      if (!u || u.platform !== platform || u.page === "plan") return;
      var s = platform === "konka" ? u.routeSite : (u.routeSite || u.site);
      if (s) pushRaw(s, true);
    });
    if (platform === "annto") (metaSites || []).forEach(function (s) { pushRaw(s, true); });
    return out;
  }

  function kwMatchesSite(kw, site) {
    return kw === "*" || site.full.indexOf(kw) >= 0 || site.key.indexOf(kw) >= 0;
  }

  function matchRoute(routes, platform, site) {
    var s = String(site || "").trim(), fallback = null;
    for (var i = 0; i < (routes || []).length; i++) {
      var r = routes[i];
      if (!routeForPlatform(r, platform)) continue;
      var kws = routeSites(r);
      if (kws.length && (kws.indexOf("*") >= 0 || kws.some(function (k) { return s.indexOf(k) >= 0; }))) {
        return { route: r, index: i, via: "match" };
      }
      if (r.isDefault && !fallback) fallback = { route: r, index: i, via: "default" };
    }
    return fallback;
  }

  function siteOwners(routes, platform, pool) {
    var owners = {}, extras = {};
    (pool || []).forEach(function (s) { owners[s.key] = -1; });
    (pool || []).forEach(function (s) {
      for (var i = 0; i < (routes || []).length; i++) {
        var r = routes[i];
        if (!routeForPlatform(r, platform)) continue;
        var kws = routeSites(r);
        if (kws.length && kws.some(function (k) { return kwMatchesSite(k, s); })) {
          owners[s.key] = i;
          break;
        }
      }
    });
    (routes || []).forEach(function (r, i) {
      if (!routeForPlatform(r, platform)) return;
      extras[i] = routeSites(r).filter(function (k) {
        return k !== "*" && !(pool || []).some(function (s) { return kwMatchesSite(k, s); });
      });
    });
    return { owners: owners, extras: extras };
  }

  function toggleRouteSite(routes, routeIndex, siteObj, pool) {
    var next = (routes || []).map(function (r) {
      var kws = routeSites(r);
      return Object.assign({}, r, { sites: kws, words: kws.join("、") });
    });
    var r = next[routeIndex];
    if (!r || !siteObj) return next;
    var plat = r.platform || "annto";
    var own = siteOwners(next, plat, pool);
    var cur = own.owners[siteObj.key];
    // 唯一归属：已被其他群选走的站点不能重选
    if (cur >= 0 && cur !== routeIndex) return next;
    var kws = routeSites(r), out = [];
    function add(k) { if (k && out.indexOf(k) < 0) out.push(k); }
    if (cur === routeIndex) {
      kws.forEach(function (k) {
        if (!kwMatchesSite(k, siteObj)) { add(k); return; }
        // 取消宽关键词（如「芜湖」或「*」）下的单个站点时，把同组其余受管站点自动展开保留
        (pool || []).forEach(function (s) {
          if (s.key !== siteObj.key && own.owners[s.key] === routeIndex && kwMatchesSite(k, s)) add(s.key);
        });
      });
    } else {
      kws.forEach(add);
      add(siteObj.key);
    }
    r.sites = out;
    r.words = out.join("、");
    return next;
  }

  function simulateRoutes(routes, units, drafts) {
    var groups = (routes || []).map(function (r, i) {
      return {
        index: i,
        groupName: String(r.groupName || "").trim() || ("未命名群 " + (i + 1)),
        platform: String(r.platform || "").trim(),
        bound: !!String(r.chatId || "").trim(),
        isDefault: !!r.isDefault,
        items: [],
        readyCount: 0,
        heldCount: 0,
        sentCount: 0
      };
    });
    var unmatched = [];
    (units || []).forEach(function (u) {
      var hit = matchRoute(routes, u.platform, u.routeSite || u.site);
      var text = (drafts && drafts[u.id] && drafts[u.id].text) || u.message || "";
      var bucket = (u.code === "ready" || u.code === "repost") ? "ready" : (u.code === "sent" ? "sent" : "held");
      var entry = { unit: u, via: hit ? hit.via : "none", text: text, bucket: bucket };
      if (hit && groups[hit.index]) {
        var g = groups[hit.index];
        g.items.push(entry);
        if (bucket === "ready") g.readyCount++;
        else if (bucket === "sent") g.sentCount++;
        else g.heldCount++;
      } else {
        unmatched.push(entry);
      }
    });
    return { groups: groups, unmatched: unmatched };
  }

  return { COLS: COLS, TAGS: TAGS, tagsOf: tagsOf, transitDiffers: transitDiffers, statusText: statusText, brief: brief, words: words, filter: filter, facets: facets, toggle: toggle, ready: ready, bag: bag, exportKeys: exportKeys,
    rowClick: rowClick, autoOpen: autoOpen, step: step, unfolded: unfolded, reconcileDrafts: reconcileDrafts, sum: sum,
    sitePool: sitePool, matchRoute: matchRoute, siteOwners: siteOwners, toggleRouteSite: toggleRouteSite, simulateRoutes: simulateRoutes };
});
