/* 恒安页：规则区是一条时间带，标出现在处在哪一段、每段有几趟。 */
window.HenganPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui;
  var BASES = [["shandong", "山东基地"], ["shangyu", "上虞基地"], ["wuhu", "芜湖基地"]];
  var LOGI = ["已派车", "已到位", "已装车", "在途", "已到达", "场外排队", "卸货中", "已卸货", "已离场"];

  function fullBase(site) { return String(site || "").trim() || "未知基地"; }
  function param(id, key, fallback) { var r = B.policy(id); return (r && r.params[key]) || fallback; }
  function gate() { return param("hg-gate", "gate", "14:00"); }
  function cutoff() { return param("hg-late", "cutoff", "22:00"); }
  function lastPush() { var t = S.hengan && S.hengan.config && S.hengan.config.dailyPush.times; return t && t.length ? t[t.length - 1] : cutoff(); }
  function sources() {
    var st = S.hengan || {}, clock = C.clock().slice(0, 16), today = clock.slice(0, 10);
    return BASES.map(function (b) {
      var hit = (st.scopeResults || []).find(function (x) { return x.key === b[0]; }), us = B.units("hengan").filter(function (u) { return u.base === b[0]; });
      if (st.empty || !hit) return { key: b[0], name: b[1], when: "尚未获取" };
      if (!hit.ok) return { key: b[0], name: b[1], when: "上次获取失败", warn: true };
      // 门槛按获取那一刻判定；过点以后要重新获取，不能在页面上直接放行
      var old = us.some(function (u) { return u.refetch; }) || (hit.updatedAt.slice(0, 10) === today && hit.updatedAt.slice(0, 16) < today + " " + gate() && clock >= today + " " + gate());
      return { key: b[0], name: b[1], warn: old, when: C.mdhm(hit.updatedAt) + " · " + us.length + " 趟" + (old ? "，已过 " + gate() + " 请重取" : "") };
    });
  }
  function groupOptions() {
    var rs = (S.config && S.config.wecom && S.config.wecom.routes) || [];
    var out = [], push = function (g) { if (g && out.indexOf(g) < 0) out.push(g); };
    rs.filter(function (r) { var p = String(r.platform || "").trim(); return !p || p === "*" || p === "hengan"; })
      .forEach(function (r) { push(String(r.groupName || "").trim()); });
    B.units("hengan").forEach(function (u) { if (u.group && u.group.name) push(u.group.name); });
    return out.length ? out : ["恒安群"];
  }
  var GROUPS = [
    { key: "code", label: "能不能发", options: ["可发", "等 14:00", "等发车", "等 22:00", "当日不发", "结果不明", "已发送"], values: function (u) { return [u.label]; } },
    { key: "base", label: "发货基地", options: ["山东基地", "上虞基地", "芜湖基地"], values: function (u) { return [fullBase(u.site)]; } },
    { key: "logi", label: "平台状态", more: true, hideZero: true, options: LOGI, values: function (u) { return u.statuses; } },
    { key: "amount", label: "数量口径", more: true, hideZero: true, options: ["全部实装", "部分实装", "暂用开单量"], values: function (u) { return [u.amount]; } },
    { key: "note", label: "需要留意", more: true, alert: true, hideZero: true, options: ["要人工发", "只走了一部分", "消息已手改"], values: function (u) {
      return [u.manual && "要人工发", u.partial && "只走了一部分", S.drafts[u.id] && "消息已手改"].filter(Boolean);
    } }
  ];

  function rules() {
    var units = B.units("hengan"), g = gate(), c = cutoff(), last = lastPush(), clock = C.clock().slice(11, 16), day = C.clock().slice(0, 10);
    var see = function (group, values, test, text) { var n = units.filter(test).length; return n ? ui.countLink("hengan", group, values, text + " " + n + " 趟") : ""; };
    var is = function (code) { return function (u) { return u.code === code; }; };
    var seg = function (on, title, body) { return "<div" + (on ? ' class="now" aria-current="time"' : "") + "><b>" + title + (on ? "<small>现在 " + clock + "</small>" : "") + "</b><span>" + body + "</span></div>"; };
    var late = units.filter(function (u) { return u.manual; }), r = S.range.hengan, live = !r || (r.from <= day && r.to >= day);
    var html = '<div class="tl">' + seg(live && clock < g, g + " 前", "全部等待，等当天加单完成。" + see("code", ["等 " + g], is("before14"), "等待"))
      + seg(live && clock >= g && clock < c, g + " – " + c, "有实际发车时间才能发。" + see("code", ["可发"], is("ready"), "可发") + see("code", ["等发车", "等 " + c], function (u) { return u.code === "departure" || u.code === "wait22"; }, "等发车"))
      + seg(false, c + " 补查", "已发车的补发；仍无司机且未发车，当日不发。" + see("code", ["当日不发"], is("expired"), "不发"))
      + seg(live && clock >= c, last + " 后才发车", (late.length ? '<b class="bad-t">自动推送不会再发，要人工发。</b>' : "自动推送不会再发，要人工发。") + see("note", ["要人工发"], function (u) { return u.manual; }, "人工处理")) + "</div>";
    var cards = ((S.policy && S.policy.rules) || []).filter(function (x) { return x.page === "hengan" && x.card; });
    return { title: "发送时间", names: [g + " 前等待", "有发车时间才发", c + " 补查", last + " 后人工发"].concat(cards.map(function (x) { return x.title; })),
      html: html + cards.map(function (x) { return ui.ruleCard(x, 0, ""); }).join("") };
  }

  function el(text) { return '<span class="el" title="' + esc(text) + '">' + esc(text) + "</span>"; }
  function differs(a, b) { return a != null && Math.abs(Number(a) - Number(b)) > 0.005; }
  function amountBadge(amount) {
    var cls = amount === "全部实装" ? "ok" : amount === "部分实装" ? "warn" : "";
    return '<span class="mini ' + cls + '" style="margin-left:0">' + esc(amount || "暂用开单量") + "</span>";
  }
  function carTable(rows) {
    var fold = B.foldOf("hengan", "hengan");
    return ui.table([[ui.pageBox(rows), 36], ["能不能发", 132], ["发车 / 平台状态", 96], ["车牌 / 司机", 104], ["发货基地 → 客户", 0], ["件", 72, 1], ["方 / 口径", 96, 1], ["吨", 52, 1], ["派车单号", 156]],
      rows.map(function (u) {
        var n = u.lines.length, multi = n > 1, open = multi && window.VM.unfolded(u, fold);
        var openDiff = differs(u.openVolume, u.volume) ? '<div class="s">开单 ' + num(u.openVolume, 4) + "</div>" : "";
        var main = ui.row(u, ui.pick(u) + ui.verdict(u)
          + ui.cell(u.time ? esc(C.md(u.time)) + ' <span class="s">' + esc(C.hm(u.time)) + "</span>" : "未发车",
            (u.time ? "" : "计划 " + esc(C.md(u.planned))) + ui.statusBadges(u.statuses))
          + ui.cell('<span class="pl">' + esc(u.plate) + "</span>", esc(u.driver || "司机待定"))
          + ui.cell(el(fullBase(u.site) + " → " + (u.destination || "-")), el(((u.group && u.group.name) ? "发往 " + u.group.name + " · " : "") + (u.warehouses.join("、") || u.address || "")))
          + '<td class="n">' + num(u.qty, 0) + (differs(u.openQty, u.qty) ? '<div class="s">开单 ' + num(u.openQty, 0) + "</div>" : "") + "</td>"
          + '<td class="n"><div>' + num(u.volume, 4) + "</div><div>" + amountBadge(u.amount) + "</div>" + openDiff + "</td>"
          + '<td class="n">' + num(u.gross, 3) + "</td>"
          + "<td>" + ui.orders(u.orderNos)
          + (multi ? '<button class="lk nw" data-a="foldOne" data-v="' + esc(u.id) + '" aria-expanded="' + open + '">' + (open ? "收起明细 ▴" : "展开 " + n + " 张派车单 ▾") + "</button>" : "")
          + "</td>", u.partial ? "part" : "");
        return main + (open ? u.lines.map(function (d) {
          var isReal = d.realVolume != null;
          return '<tr data-row="' + esc(u.id) + '" class="sub-row' + (S.open === u.id ? " open" : "") + '"><td class="pickcell"></td><td colspan="2">'
            + C.docBadge(d.status) + ' <span class="s nw">' + esc(d.time ? C.mdhm(d.time) + " 发车" : "未发车") + "</span></td>"
            + '<td colspan="2"><span class="s">' + (isReal ? "订单员已回填实装" : "尚未回填实装，暂用开单量") + "</span></td>"
            + '<td class="n">' + num(d.realQty != null ? d.realQty : d.qty, 0) + "</td>"
            + '<td class="n">' + num(isReal ? d.realVolume : d.volume, 4) + ' <span class="mini ' + (isReal ? "ok" : "") + '">' + (isReal ? "实装" : "开单") + "</span></td>"
            + '<td class="n">-</td><td><span class="nw">└ ' + esc(d.cp) + "</span></td></tr>";
        }).join("") : "");
      }).join(""));
  }
  function paneMore(u) {
    return '<div class="h3">派车单 ' + u.lines.length + ' 张</div><ul class="lines">' + u.lines.map(function (d) {
      return '<li><span class="nw">' + esc(d.cp) + "</span>" + C.docBadge(d.status) + '<span class="s">' + esc([d.time ? C.mdhm(d.time) + " 发车" : "没有发车时间",
        d.realVolume != null ? "实装 " + num(d.realVolume, 4) + " 方" : "暂用开单量 " + num(d.volume, 4) + " 方"].join(" · ")) + "</span></li>";
    }).join("") + '</ul><div class="h3">收货地址</div><p class="s brk">' + esc(u.address || "没有") + '</p><p class="s">' + esc([u.driver || "司机待定", u.phone, u.site].filter(Boolean).join(" · ")) + "</p>";
  }

  B.register({
    platform: "hengan", title: "恒安 · 恒快发", url: "https://hkf.hengan.com/hadc-tenant/transport/dispatch/", sourceWord: "基地",
    searchHint: "车牌、司机、电话、单号、客户、地址",
    tabs: [{ key: "hengan", name: "恒安", unit: "趟" }],
    views: { hengan: [["car", "按车"]] },
    sources: sources,
    fetchLabel: function (keys) {
      var n = BASES.filter(function (b) { return keys.indexOf(b[0]) >= 0; }).map(function (b) { return b[1]; });
      return "获取恒安（" + (n.length === 1 ? "仅" + n[0] : n.length === BASES.length ? "三个基地" : n.join("+") || "未选基地") + "）";
    },
    fetchNote: function (keys) { return keys.length && keys.length < BASES.length ? "没勾的基地保留上次结果" : "每个基地各取各的，互不影响"; },
    groups: function () {
      GROUPS[0].options[1] = "等 " + gate(); GROUPS[0].options[3] = "等 " + cutoff();
      var gOpts = groupOptions();
      var grp = {
        key: "group", label: "目标群", options: gOpts,
        fixed: gOpts.length <= 1, fixedTip: gOpts.length <= 1 ? "在「分群与模拟」中调整" : "",
        values: function (u) { return [(u.group && u.group.name) || "恒安群"]; }
      };
      return GROUPS.slice(0, 2).concat([grp], GROUPS.slice(2));
    },
    rules: rules,
    tools: function () {
      return '<button class="sb" data-a="foldAll" data-v="open">全部展开明细</button><button class="sb" data-a="foldAll" data-v="close">全部收起明细</button>';
    },
    table: function (tab, view, rows) { return carTable(rows); },
    paneTitle: function (u) { return u.plate; },
    paneSub: function (u) { return [u.driver || "司机待定", u.site, u.lines.length > 1 ? u.lines.length + " 张派车单合成 1 趟" : ""].filter(Boolean).join(" · "); },
    paneMore: paneMore
  });
};
