/* 敏思达页：待发计划（一个目的地一行，导出排车表）与发运记录（康佳、新飞同车合成一行，支持群发预览、去重发群与导出）。 */
window.KonkaPage = function (C, B) {
  "use strict";
  var S = C.S, esc = C.esc, num = C.num, ui = B.ui, VM = window.VM;
  var ACCOUNTS = [["konka", "康佳"], ["xinfei", "新飞"]], BOTH = "康佳+新飞";                 // 与 konka_units.MIXED 一致
  var STATUS = ["待配载", "已配载", "待提货", "运输中", "已运抵", "已签收"];
  var AMOUNTS = ["全部实装", "部分实装", "暂用开单"];                                        // 与 konka_units.AMOUNTS 一致
  var KINDS = ["冰箱", "洗衣机", "空调", "冷柜"];

  function units(tab) { return B.units("konka").filter(function (u) { return u.page === tab; }); }
  function sources() {
    var st = S.konka || {};
    return ACCOUNTS.map(function (a) {
      var hit = (st.scopeResults || []).find(function (x) { return x.key === a[0]; });
      if (st.empty || !hit) return { key: a[0], name: a[1], when: "尚未获取" };
      if (!hit.ok) return { key: a[0], name: a[1], when: "上次获取失败", warn: true };
      return { key: a[0], name: a[1], when: C.mdhm(hit.updatedAt) };
    });
  }
  function seen(tab, key, first) {
    var out = first.slice();
    units(tab).forEach(function (u) { [].concat(u[key]).forEach(function (v) { if (v && out.indexOf(v) < 0) out.push(v); }); });
    return out;
  }
  function groupOptions() {
    var rs = (S.config && S.config.wecom && S.config.wecom.routes) || [];
    var out = [], push = function (g) { if (g && out.indexOf(g) < 0) out.push(g); };
    rs.filter(function (r) { var p = String(r.platform || "").trim(); return !p || p === "*" || p === "konka"; })
      .forEach(function (r) { push(String(r.groupName || "").trim()); });
    units("records").forEach(function (u) { if (u.group && u.group.name) push(u.group.name); });
    return out.length ? out : ["敏思达测试"];
  }
  // line 是筛选区的第几行：1 能不能发，2 发货地，3 目标群。待发计划还没有目标群，第 3 行从平台状态开始
  function filterGroups(tab) {
    var plan = tab === "plan", sites = seen(tab, "site", ["滁州市"]), groups = plan ? [] : groupOptions();
    var one = groups.length <= 1, list = [
      { key: "code", line: 1, label: "能不能发", options: plan ? ["未发车"] : ["可发", "等发车", "待确认发车", "不补发", "结果不明", "已发送"], fixed: plan && !units(tab).some(function (u) { return u.stale; }), fixedTip: "计划还没排车，只可导出", values: function (u) { return [u.label]; } },
      { key: "note", line: 1, label: "需要留意", alert: true, hideZero: true, options: [VM.TAGS.old, VM.TAGS.plateDiff, VM.TAGS.driverDiff, VM.TAGS.suspect, VM.TAGS.edited], values: ui.tags },
      { key: "site", line: 2, label: "发货地", options: sites, fixed: sites.length <= 1, fixedTip: "目前只有这一个发货地", values: function (u) { return [u.site]; } },
      { key: "account", line: 2, label: "所属账号", options: [BOTH, "康佳", "新飞"], values: function (u) { return [u.account]; } },
      { key: "group", line: 3, label: "目标群", options: groups, fixed: one, fixedTip: "在「分群与模拟」中调整", values: function (u) { return [(u.group && u.group.name) || "敏思达测试"]; } },
      { key: "status", line: 3, label: "平台状态", hideZero: true, options: STATUS, values: function (u) { return u.statuses; } },
      plan ? { key: "kind", line: 3, label: "品类", hideZero: true, options: KINDS, values: function (u) { return u.categories; } }
        : { key: "basis", line: 3, label: "数量依据", hideZero: true, options: AMOUNTS, values: function (u) { return [u.amount]; } }
    ];
    return plan ? list.filter(function (g) { return g.key !== "group" && g.key !== "note"; }) : list;
  }

  // ---------- 规则 ----------
  var RULE_COL = { "kk-plan": "status", "kk-date": "time", "kk-place": "to", "kk-plan-cancel": "qty",
    "kk-merge": "plate", "kk-depart": "time", "kk-manual": "code", "kk-real": "basis", "kk-cancel": "qty", "kk-dedupe": "no" };
  function cards(tab) { return ((S.policy && S.policy.rules) || []).filter(function (r) { return r.page === tab && r.card; }); }
  function rules(tab) {
    var list = cards(tab), us = units(tab), see = function (group, values, test, text) {
      var n = us.filter(test).length;
      return n ? ui.countLink(tab, group, values, n + text) : "";
    };
    var extra = {
      "kk-merge": function () { return see("account", [BOTH], function (u) { return u.account === BOTH; }, " 车同车") + see("note", [VM.TAGS.suspect], function (u) { return u.suspect; }, " 车疑似同车"); },
      "kk-manual": function () { return see("code", ["待确认发车"], function (u) { return u.code === "confirm"; }, " 车待确认"); },
      "kk-signed": function () { return see("code", ["不补发"], function (u) { return u.code === "signed"; }, " 车不补发"); },
      "kk-dedupe": function () { return see("code", ["已发送"], function (u) { return u.code === "sent"; }, " 车已发送") + see("code", ["新旧单混装"], function (u) { return u.code === "mixed"; }, " 车待核对"); },
      "kk-place": function () { return see("account", [BOTH], function (u) { return u.account === BOTH; }, " 处两边都有货"); }
    };
    return { title: tab === "plan" ? "本页规则<small>还没排车的货</small>" : "本页规则<small>已经排了车的货</small>", names: list.map(function (r) { return r.title; }),
      html: list.map(function (r, i) { return ui.ruleCard(r, i + 1, extra[r.id] ? extra[r.id]() : "", true); }).join("") };
  }

  // ---------- 表格 ----------
  function differs(a, b) { return a != null && Math.abs(Number(a) - Number(b)) > 0.005; }
  function amount(text) { return ui.mini(text, text === AMOUNTS[0] ? "ok" : text === AMOUNTS[1] ? "warn" : ""); }
  function kinds(list) {      // 一行放两个品类，最多两行
    var rows = [];
    list.forEach(function (x, i) { if (i % 2) rows[rows.length - 1] += " " + x; else rows.push(x); });
    return rows.map(function (x) { return '<div class="kd">' + esc(x) + "</div>"; }).join("") || "-";
  }
  function acc(text) { return esc(text).replace("+", "<br>+"); }     // 独立的账号列只有 68 宽，合并的写成两行
  function columns(tab) {
    var no = {};
    cards(tab).forEach(function (r, i) { if (RULE_COL[r.id]) no[RULE_COL[r.id]] = i + 1; });
    if (tab === "plan") return {
      rule: no, hide: ["plate", "driver", "group"],
      name: { time: "计划日期", basis: "品类", qty: "台", no: "运单号" },
      cap: { time: "平台自动填的", whole: "已发车/运单", basis: "看订单描述", from: "账号", to: "区县 · 详细地址" },
      cells: function (u) {
        return { time: ui.two(esc(C.md(u.time) || "没有"), "建单 " + esc(C.md(u.createdAt))), basis: kinds(u.categories), account: acc(u.account),
          to: ui.two(ui.el(u.destination), '<span class="to1"><span class="only-s">' + ui.mini(u.categories.join(" ")) + "</span>" + ui.el(u.address) + "</span>"),
          qty: num(u.qty, 0), volume: num(u.volume, 4), gross: num(u.gross, 3) };
      },
      sub: function (d) {
        return { code: ui.mini(d.account, "acc"), time: esc(C.md(d.time)), basis: '<span class="s">' + d.orders + " 个订单</span>", to: ui.el([d.dest, d.address].filter(Boolean).join(" · ")),
          qty: num(d.qty, 0), volume: num(d.volume, 4), gross: num(d.gross, 3) };
      }
    };
    return {
      rule: no, name: { basis: "数量依据", qty: "台", no: "配载单号" },
      cap: { time: "康佳装车完成", whole: "已发车/运单", basis: "实装/开单", to: "收货客户 · 详细地址", no: "明细是运单号" },
      cells: function (u) {
        return {
          time: u.time ? ui.two(esc(C.mdhm(u.time)), u.manualDeparted ? "人工确认" : "") : ui.two("未发车", "建单 " + esc(C.md(u.createdAt))),
          plate: '<span class="pl key">' + esc(u.plate || "没有车牌") + "</span>", basis: amount(u.amount),
          driver: ui.two(esc(u.driver || "没有司机"), esc(u.phone)),
          from: ui.two('<span class="el">' + esc(u.site || "未知") + '<span class="only-m"> ' + ui.mini(u.account, "acc") + "</span></span>", '<span class="el only-m" title="' + esc((u.group && u.group.name) || "") + '">' + esc((u.group && u.group.name) || "-") + "</span>"),
          account: acc(u.account), to: ui.two(ui.el(u.destination || "-"), ui.el(u.address)),
          qty: ui.two(num(u.qty, 0), differs(u.openQty, u.qty) ? "开 " + num(u.openQty, 0) : ""),
          volume: ui.two(num(u.volume, 4), (differs(u.openVolume, u.volume) ? '<span class="only-m">开 ' + num(u.openVolume, 2) + "</span>" : "") + '<span class="only-s">' + amount(u.amount) + "</span>"),
          gross: num(u.gross, 3)
        };
      },
      sub: function (d) {
        return { code: ui.mini(d.account, "acc"), time: d.time ? esc(C.mdhm(d.time)) : "未发车", plate: '<span class="nw">' + esc(d.plate) + "</span>", basis: '<span class="s">' + esc(d.basis) + "</span>",
          driver: '<span class="nw">' + esc(d.driver) + "</span>", to: ui.el([d.dest, d.address].filter(Boolean).join(" · ")), qty: num(d.qty, 0), volume: num(d.volume, 4), gross: num(d.gross, 3) };
      }
    };
  }

  // ---------- 详情 ----------
  function act(u, b) {
    if (u.code === "confirm") return [esc(u.reason) + "。确认车已经开走再点，只记在这台电脑上，不会改敏思达。", b("konkaDeparted", "人工确认已发车", "danger")];
    if (u.manualDeparted && u.code === "ready") return [esc(u.reason) + "。可勾选后发群，如果点错了可以撤销。", b("konkaUndo", "撤销确认")];
    if (u.code === "signed") return [esc(u.reason) + "。可以导出保存，不会发群。", ""];
    return undefined;
  }
  function paneMore(u) {
    var plan = u.kind === "plan";
    return '<div class="h3">运单 ' + u.lines.length + ' 张</div><ul class="lines">' + u.lines.map(function (d) {
      return "<li>" + ui.mini(d.account, "acc") + '<span class="nw">' + esc(d.cp) + "</span>" + C.docBadge(d.status) + '<span class="s">'
        + esc((plan ? [d.dest, num(d.qty, 0) + " 台 " + num(d.volume, 4) + " 方", d.category.join("、"), "建单 " + C.mdhm(d.createdAt), "发货仓库 " + d.warehouses.join("、")]
          : [d.dest, d.basis + " " + num(d.qty, 0) + " 台 " + num(d.volume, 4) + " 方" + (differs(d.openQty, d.qty) ? "（开单 " + num(d.openQty, 0) + " 台）" : ""), d.category.join("、"), d.driver + " " + d.phone]).filter(Boolean).join(" · "))
        + '</span><span class="s brk">' + esc(d.address) + "</span></li>";
    }).join("") + '</ul><p class="s">' + esc((plan ? ["品类 " + u.categories.join("、")] : [u.driver, u.phone, "发货仓库 " + u.warehouses.join("、")]).filter(Boolean).join(" · ")) + "</p>";
  }
  function mark(id, on) {
    C.api("/api/konka/confirm", { key: B.find(id).keys[0], departed: on }).then(function (d) {
      C.say(d.message || (d.ok ? "已保存。" : "没有保存成功"), !d.ok);
      C.refresh();
    });
  }
  C.actions({ konkaDeparted: function (id) { mark(id, true); }, konkaUndo: function (id) { mark(id, false); } });

  B.register({
    platform: "konka", title: "敏思达 · 康佳 / 新飞", url: "https://tms.konka.com/msd/login", sourceWord: "账号",
    searchHint: "车牌、司机、电话、单号、客户、地址",
    tabs: [{ key: "plan", name: "待发计划", unit: "处" }, { key: "records", name: "发运记录", unit: "车" }],
    apart: "两页分开勾选、分开导出",
    noSend: function (tab) { return tab === "plan" ? "待发计划还没排车，只可导出排车表" : ""; },
    tabNote: function (tab, us) {
      var count = function (code) { return us.filter(function (u) { return u.code === code; }).length; };
      if (tab === "plan") return us.length + " 处 · " + num(VM.sum(us, "volume"), 0) + " 方";
      return us.length + " 车 · 可发 " + count("ready") + (count("confirm") ? " · 待确认 " + count("confirm") : "");
    },
    exportName: function (tab) { return tab === "plan" ? "导出排车表" : "导出 Excel"; },
    sources: sources,
    fetchLabel: function (keys) {
      var n = ACCOUNTS.filter(function (a) { return keys.indexOf(a[0]) >= 0; }).map(function (a) { return a[1]; });
      return "获取敏思达（" + (n.length === 1 ? "仅" + n[0] : n.join("+") || "未选账号") + "）";
    },
    fetchNote: function (keys) { return keys.length === 1 ? "没勾的账号保留上次结果" : "一次获取，同时更新待发计划与发运记录"; },
    groups: filterGroups, rules: rules, columns: columns, act: act,
    paneTitle: function (u) { return u.kind === "plan" ? u.region : u.plate || "没有车牌"; },
    paneSub: function (u) {
      return u.kind === "plan" ? u.account + " · " + u.lines.length + " 张运单 · " + num(u.volume, 4) + " 方" : [u.driver, u.site, u.account, u.kind === "mixed" ? u.keys.length + " 张配载单合成 1 车" : ""].filter(Boolean).join(" · ");
    },
    paneMore: paneMore
  });
};
