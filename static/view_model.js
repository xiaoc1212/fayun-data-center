/* 筛选、计数、勾选和整行点击的纯计算，不碰页面和网络。浏览器里是 window.VM，测试里用 node 直接加载。 */
(function (root, make) {
  if (typeof module === "object" && module.exports) module.exports = make();
  else root.VM = make();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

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
      return { key: g.key, label: g.label, options: order.map(function (v) {
        return { value: v, count: count[v] || 0, on: want.indexOf(v) >= 0 };
      }) };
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
    return ["ready", "sent", "repost"].indexOf(u.code) < 0;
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

  return { words: words, filter: filter, facets: facets, toggle: toggle, ready: ready, bag: bag, exportKeys: exportKeys,
    rowClick: rowClick, autoOpen: autoOpen, step: step, unfolded: unfolded, reconcileDrafts: reconcileDrafts, sum: sum };
});
