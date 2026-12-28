/* 安得、恒安、敏思达共用的骨架：① 获取数据、本页规则、② 筛选查看、③ 使用、表格与右侧详情。
   表格的列、顺序和宽度只有一套（VM.COLS），各页只填每列写什么（page_*.js），业务结论全部来自后端的 units。 */
window.Board = function (C) {
  "use strict";
  var S = C.S, VM = window.VM, esc = C.esc, num = C.num, specs = {};

  // 窗口够宽，完整的列和右侧详情放得下，才默认打开第一车；再窄就先看完整表格，点行再开。
  // 详情并排还是浮在右侧由 workbench.css 的 1360 断点决定。
  var WIDE = window.matchMedia("(min-width:1840px)");
  WIDE.addEventListener("change", function () { if (has(S.view)) C.render(); });

  function store(key, value) {
    try {
      if (value === undefined) return JSON.parse(localStorage.getItem(key));
      localStorage.setItem(key, JSON.stringify(value));
    } catch (e) { return null; }
  }
  function stateOf(p) {
    var spec = specs[p], s = S.board[p];
    if (!s) {
      s = S.board[p] = { tab: spec.tabs[0].key, pick: {}, q: {}, src: {}, fold: {}, only: false,
        rules: store("console.rules." + p) !== false };
      spec.sources().forEach(function (x) { s.src[x.key] = true; });
    }
    return s;
  }
  function foldOf(p, tab) {
    var s = stateOf(p), k = tab || s.tab;
    return s.fold[k] || (s.fold[k] = { one: {}, all: null });
  }
  function register(spec) { specs[spec.platform] = spec; }
  function has(p) { return !!specs[p]; }

  // ---------- 数据 ----------
  function units(p) { return (S.ov && S.ov.units && S.ov.units[p]) || []; }
  function find(id) {
    return units({ hengan: "hengan", konka: "konka" }[id.split("::")[0]] || "annto").find(function (u) { return u.id === id; });
  }
  function pageUnits(p, tab) { return units(p).filter(function (u) { return u.page === tab; }); }
  function visible(p, tab) {
    var s = stateOf(p);
    return VM.filter(pageUnits(p, tab), specs[p].groups(tab), s.pick[tab] || {}, s.q[tab]);
  }
  function shown(p) {
    var map = {};
    specs[p].tabs.forEach(function (t) { visible(p, t.key).forEach(function (u) { map[u.id] = true; }); });
    return map;
  }
  function bag(p) {
    var s = stateOf(p);
    return VM.bag(units(p), S.sel, shown(p), S.moved, (s.only || specs[p].apart) && specs[p].tabs.length > 1 ? s.tab : "");
  }
  function selectDefaults(p) {
    var map = shown(p);
    units(p).forEach(function (u) { if (u.defaultChecked && map[u.id]) S.sel[u.id] = true; });
  }
  function sources(p) {
    var s = stateOf(p);
    return specs[p].sources().filter(function (x) { return s.src[x.key]; }).map(function (x) { return x.key; });
  }
  function textOf(u) { return S.drafts[u.id] ? S.drafts[u.id].text : u.message || ""; }

  // ---------- 小零件 ----------
  function tag(u) { return '<span class="vd ' + u.code + '">' + esc(u.label) + "</span>"; }
  function pick(u) {
    var name = [u.driver, u.plate].filter(Boolean).join(" ") || u.orderNos[0] || "这一行";
    return '<td class="pickcell c-pick"><label><input type="checkbox" data-c="unit" data-v="' + esc(u.id) + '" aria-label="选择 ' + esc(name) + '"'
      + (S.sel[u.id] ? " checked" : "") + (u.canExport ? "" : " disabled") + "></label></td>";
  }
  function row(u, cells, more) {
    return '<tr data-row="' + esc(u.id) + '" class="' + (S.open === u.id ? "open " : "") + (S.sel[u.id] ? "on " : "") + (more || "") + '">' + cells + "</tr>";
  }
  function el(text) { return '<span class="el" title="' + esc(text) + '">' + esc(text) + "</span>"; }
  function mini(text, cls) { return text ? '<span class="mini ' + (cls || "") + '">' + esc(text) + "</span>" : ""; }
  // 一格最多两行：第二行只放同一件事的补充，两件不同的事要分列
  function two(top, sub) { return "<div>" + top + "</div>" + (sub ? '<div class="s">' + sub + "</div>" : ""); }
  var TAG_CLS = {};
  TAG_CLS[VM.TAGS.old] = "red"; TAG_CLS[VM.TAGS.edited] = ""; TAG_CLS[VM.TAGS.nomatch] = "warn";
  TAG_CLS[VM.TAGS.manual] = TAG_CLS[VM.TAGS.partial] = TAG_CLS[VM.TAGS.transit] = TAG_CLS[VM.TAGS.plateDiff] = TAG_CLS[VM.TAGS.driverDiff] = TAG_CLS[VM.TAGS.suspect] = "warn";
  function tags(u) { return VM.tagsOf(u, !!S.drafts[u.id]); }

  /* 主表。o.name 给依据、单位、单号三列起名，o.hide 去掉这一页用不上的列（只有待发计划用），o.cap 改表头小字，o.rule 把本页规则的编号标到列头上；
     o.cells(u) 填主行，o.sub(行, u) 填展开的明细，键名都是 VM.COLS 的 key，所以明细和主行一定对齐。 */
  function table(rows, o) {
    var fold = foldOf(S.view), cols = VM.COLS.filter(function (c) { return (o.hide || []).indexOf(c.key) < 0; }), body = cols.slice(1);
    var cls = function (c) { return "c-" + c.key + (c.num ? " n" : ""); };
    var head = cols.map(function (c) {
      var cap = o.cap[c.key] == null ? c.cap : o.cap[c.key], no = o.rule[c.key];
      return '<th scope="col" class="' + (c.key === "pick" ? "pickcell " : "") + cls(c) + (c.own ? " own" : "") + '"' + (c.width ? ' style="--w:' + c.width + 'px"' : "") + ">"
        + (c.key === "pick" ? pageBox(rows) : (no ? '<em title="对应上面规则 ' + no + '">' + no + "</em>" : "") + esc(o.name[c.key] || c.name) + (cap ? "<small>" + esc(cap) + "</small>" : "")) + "</th>";
    }).join("");
    var tds = function (x) { return body.map(function (c) { return '<td class="' + cls(c) + '">' + (x[c.key] == null ? "" : x[c.key]) + "</td>"; }).join(""); };
    return '<table class="t bt"><thead><tr>' + head + "</tr></thead><tbody>" + rows.map(function (u) {
      var x = o.cells(u), n = u.lines.length, open = n > 1 && VM.unfolded(u, fold), group = (u.group && u.group.name) || "";
      var count = "<b>" + (u.code === "unverified" ? "?" : u.readyCount) + "/" + u.totalCount + "</b>";
      if (n > 1) count = '<button class="lk nw" data-a="foldOne" data-v="' + esc(u.id) + '" aria-expanded="' + open + '" aria-label="' + (open ? "收起" : "展开") + " " + n + ' 张明细">' + count + (open ? " ▴" : " ▾") + "</button>";
      var marks = tags(u).filter(function (t) { return t !== VM.TAGS.nomatch; }).map(function (t) { return mini(t, TAG_CLS[t]); }).join("")
        + (S.moved[u.id] ? mini("已确认", "red") : "");
      var why = VM.brief(u);
      x.code = two(tag(u) + '<span class="only-s">' + count + "</span>", marks ? '<div class="marks">' + marks + "</div>" : (why ? '<span title="' + esc(u.reason || why) + '">' + esc(why) + "</span>" : ""));
      x.status = u.statuses.map(function (z) { return "<div>" + C.docBadge(VM.statusText(z)) + "</div>"; }).join("");
      x.whole = count;
      if (x.from == null) x.from = two(el(u.site || "未知"), '<span class="el only-m" title="' + esc([u.account, group].filter(Boolean).join(" · ")) + '">' + mini(u.account, "acc") + esc(group) + "</span>");
      if (x.account == null) x.account = esc(u.account || u.site || "-");      // 恒安一个基地就是一个账号
      x.group = el(group || "-");
      x.no = u.orderNos.slice(0, u.orderNos.length > 2 ? 1 : 2).map(function (z) { return '<div class="nw">' + esc(z) + "</div>"; }).join("")
        + (u.orderNos.length > 2 ? '<div class="s">另 ' + (u.orderNos.length - 1) + " 张</div>" : "");
      return row(u, pick(u) + tds(x), (u.kind === "pending" ? "dim" : "") + (u.hasSent ? " old" : "") + (u.partial ? " part" : "")) + (open ? u.lines.map(function (d) {
        var y = o.sub(d, u);
        y.status = C.docBadge(VM.statusText(d.status));
        y.no = '<span class="nw">' + esc(d.cp) + "</span>";
        return '<tr data-row="' + esc(u.id) + '" class="sub-row' + (S.open === u.id ? " open" : "") + '"><td class="pickcell c-pick"></td>' + tds(y) + "</tr>";
      }).join("") : "");
    }).join("") + "</tbody></table>";
  }
  function pageBox(rows) {
    var able = rows.filter(function (u) { return u.canExport; });
    return '<label><input type="checkbox" data-c="unitPage" aria-label="全选本页"'
      + (able.length && able.every(function (u) { return S.sel[u.id]; }) ? " checked" : "") + (able.length ? "" : " disabled") + "></label>";
  }

  // ---------- ① 获取数据 ----------
  function fetchBand(spec, s) {
    var p = spec.platform, r = C.rangeOf(p), today = C.dayAgo(0), keys = sources(p), chk = C.validateQuery(p);
    var bad = chk.error || (keys.length ? "" : "请先勾选要更新的" + spec.sourceWord + "。");
    var busy = S.busy.query, quick = [[today, "今天"], [C.dayAgo(2), "近 3 天"], [C.dayAgo(6), "近 7 天"]];
    var h = '<section class="band fetch query-panel"><div class="row"><h2>① 获取数据<small>联网，改了要重新获取</small></h2>'
      + '<div class="sg">' + quick.map(function (x) {
        return '<button data-a="range" data-v="' + x[0] + '" aria-pressed="' + (r.to === today && r.from === x[0]) + '">' + x[1] + "</button>";
      }).join("") + "</div>"
      + '<input class="in" type="date" id="from" aria-label="开始日期" data-f="from" value="' + esc(r.from) + '"><span>至</span>'
      + '<input class="in" type="date" id="to" aria-label="结束日期" data-f="to" value="' + esc(r.to) + '"><span class="grow"></span>'
      + '<div class="go"><button class="b1 big" data-a="query" data-v="' + p + '"' + (busy || bad ? " disabled" : "") + ">"
      + (busy ? "获取中…" : esc(spec.fetchLabel(keys))) + '</button><span class="s">' + esc(spec.fetchNote(keys)) + "</span></div>"
      + (busy ? '<button class="b-stop big" data-a="cancelJobs" data-v="' + p + '">中止</button>' : "") + "</div>"
      + '<div class="row srcs"><b class="lbl">本次联网更新</b>' + spec.sources().map(function (x) {
        return '<div class="src' + (s.src[x.key] ? " on" : "") + '"><label><input type="checkbox" data-c="src" data-v="' + esc(x.key) + '"'
          + (s.src[x.key] ? " checked" : "") + "><b>" + esc(x.name) + '</b></label><span class="s' + (x.warn ? " warn-t b7" : "") + '">'
          + esc(x.when) + "</span>" + (x.scope ? '<span class="scope">' + x.scope + "</span>" : "") + "</div>";
      }).join("") + "</div>";
    if (bad) h += '<div class="warn-t">' + esc(bad) + "</div>";
    else if (S.dirty[p] && !busy) h += '<div class="warn-t">条件已修改，下面还是上次的结果。点「' + esc(spec.fetchLabel(keys)) + "」更新。</div>";
    if (S[p] && S[p].narrow) h += '<div class="warn-t">这批数据是旧版按条件取的，整车可能缺单。请重新获取，之后才能预览。</div>';
    return h + "</section>" + C.gapStrip(p);
  }

  // ---------- 本页规则 ----------
  function ruleCard(r, i, count, hideScope) {
    return '<div class="rule"><b>' + (i ? "<em>" + i + "</em>" : "") + esc(r.title) + '</b><span title="' + esc(r.why) + '">'
      + (hideScope ? "" : "<i>" + esc(r.scope) + "。</i>") + esc(r.short) + (count || "") + "</span></div>";
  }
  function countLink(tab, group, values, text) {
    return ' <button class="lk" data-a="ruleSee" data-v="' + esc(JSON.stringify([tab, group, values])) + '">' + esc(text) + "</button>";
  }
  function policy(id) { return ((S.policy && S.policy.rules) || []).find(function (r) { return r.id === id; }); }
  function rulesBand(spec, s) {
    var part = spec.rules(s.tab), btn = '<button class="sb" data-a="rulesFold" data-v="' + spec.platform + '" aria-expanded="' + s.rules + '">'
      + (s.rules ? "收起规则" : "展开规则") + "</button>";
    if (!s.rules) return '<section class="band rules slim row"><h2>' + part.title + '</h2><span class="grow el">' + esc(part.names.join(" · ")) + "</span>" + btn + "</section>";
    return '<section class="band rules"><div class="rh"><h2>' + part.title + "</h2>" + btn + '</div><div class="rb">' + part.html + "</div></section>";
  }

  // ---------- ② 筛选查看 ----------
  function facetGroup(g) {
    return '<div class="g' + (g.alert ? " alert-g" : "") + '" role="group" aria-label="' + esc(g.label) + '"><span class="lbl">' + esc(g.label) + '</span><div class="opts">' + g.options.map(function (o) {
      if (o.fixed) {
        return '<label class="chip on fixed" title="' + esc(g.fixedTip || "本页固定选项") + '"><input type="checkbox" checked disabled>' + esc(o.value) + "<i>" + o.count + "</i></label>";
      }
      return '<label class="chip' + (o.on ? " on" : "") + (o.count || o.on ? "" : " zero") + '"><input type="checkbox" data-c="facet" data-g="' + esc(g.key)
        + '" data-v="' + esc(o.value) + '"' + (o.on ? " checked" : "") + ">" + esc(o.value) + "<i>" + o.count + "</i></label>";
    }).join("") + "</div></div>";
  }
  // 固定三行：开头是「能不能发 / 发货地 / 目标群」，补充项跟在同一行后面；放不下才整组折到下一行
  function filterBand(spec, s) {
    var tab = s.tab, picked = s.pick[tab] || {}, groups = VM.facets(pageUnits(spec.platform, tab), spec.groups(tab), picked, s.q[tab]);
    return '<section class="band look"><div class="row"><h2>② 筛选查看<small>仅改表格显示，不联网，不影响齐套判断、分群规则和发群</small></h2><span class="grow"></span>'
      + '<input id="bq" class="in" type="search" data-f="bq" aria-label="在结果中搜索" placeholder="' + esc(spec.searchHint) + '" value="' + esc(s.q[tab] || "")
      + '" title="可以一次粘贴多个单号"><button class="sb" data-a="clearPick">清除筛选</button></div><div class="fl3">' + [1, 2, 3].map(function (n) {
        return '<div class="fl">' + groups.filter(function (g) { return g.line === n && g.options.length; }).map(facetGroup).join("") + "</div>";
      }).join("") + "</div></section>";
  }

  // ---------- ③ 使用 ----------
  function foldBtn(s) {
    var open = foldOf(S.view, s.tab).all === true;
    return '<button class="sb" data-a="foldAll" data-v="' + (open ? "close" : "open") + '">' + (open ? "收起全部明细" : "展开全部明细") + "</button>";
  }
  function totals(spec, s, list, picked) {
    var all = pageUnits(spec.platform, s.tab).length, t = spec.tabs.find(function (x) { return x.key === s.tab; }), b = function (v) { return "<b>" + v + "</b>"; };
    return '<span class="s tot' + (picked ? " sel" : "") + '">' + (list.length === all ? "共 " + b(all) : "筛出 " + b(list.length) + " / " + all) + " " + t.unit + "　" + b(num(VM.sum(list, "qty"), 0)) + (spec.platform === "hengan" ? " 件" : " 台")
      + "　" + b(num(VM.sum(list, "volume"), 4)) + " 方　" + b(num(VM.sum(list, "gross"), 3)) + " 吨</span>";
  }
  function useBar(spec, s, list) {
    var p = spec.platform, b = bag(p), n = b.usable.length, many = spec.tabs.length > 1, tabs = {};
    spec.tabs.forEach(function (t) { tabs[t.key] = t; });
    var unitWord = (tabs[s.tab] && tabs[s.tab].unit) || "车";
    var parts = spec.tabs.filter(function (t) { return b.pages[t.key]; }).map(function (t) {
      return (many ? t.name + " " : "") + "<b>" + b.pages[t.key] + "</b> " + t.unit;
    });
    var busy = S.busy.query || S.busy.exporting, targets = n ? b.usable : list.filter(function (u) { return u.canExport; });
    var noSend = typeof spec.noSend === "function" ? spec.noSend(s.tab) : spec.noSend;
    var h = '<section class="band use" id="useBar"><div class="row"><h2>③ 使用</h2><span class="picked">' + (n ? "已选 " + parts.join(" + ") + (noSend ? "" : " → <b>" + b.send.length + "</b> 条消息") : "还没有勾选")
      + '</span>' + (noSend ? "" : '<button class="sb" data-a="pickUnits" data-v="ready">选可发</button>') + '<button class="sb" data-a="pickUnits" data-v="all">全选当前</button>'
      + '<button class="sb" data-a="pickUnits" data-v="none"' + (Object.keys(S.sel).length ? "" : " disabled") + ">全部取消</button>"
      + (many && !spec.apart ? '<label class="ck s"><input type="checkbox" data-c="only"' + (s.only ? " checked" : "") + ">仅操作当前分页</label>" : "")
      + foldBtn(s) + (s.shut && WIDE.matches && list.length ? '<button class="sb" data-a="showPane">显示详情</button>' : "")
      + '<span class="grow"></span>' + totals(spec, s, list, n) + (S.lastExport[p] ? '<button class="lk" data-a="file" data-v="' + esc(S.lastExport[p]) + '">打开刚导出的</button>' : "")
      + '<button class="b2 big" data-a="exportUnits"' + (!targets.length || busy ? " disabled" : "") + ">" + (S.busy.exporting ? "导出中…"
        : esc(spec.exportName ? spec.exportName(s.tab) : "导出 Excel") + " · " + (n ? "已选 " + n : "当前 " + targets.length)) + "</button>"
      + '<button class="b3 big" data-a="previewUnits"' + (noSend ? ' title="' + esc(noSend) + '"' : "") + (!b.send.length || busy || S.busy.preview ? " disabled" : "") + ">群发预览 · " + b.send.length + " 条</button></div>";
    var notes = [];
    if (b.hidden.length) notes.push("另有 <b>" + b.hidden.length + "</b> " + unitWord + "已勾但被筛掉，不会导出或发群"
      + '<button class="sb" data-a="dropHidden">取消这 ' + b.hidden.length + " " + unitWord + "勾选</button>");
    if (b.elsewhere.length) notes.push("另一个分页勾了 <b>" + b.elsewhere.length + "</b> " + unitWord + "，这次不带上");
    if (b.blocked.length && !noSend) {
      var wait = b.blocked.filter(function (u) { return u.canSend; }).length, never = b.blocked.length - wait;
      notes.push([wait ? "<b>" + wait + "</b> " + unitWord + "要先点开详情确认，才能进群发预览" : "", never ? "<b>" + never + "</b> " + unitWord + "现在不能发，只能导出" : ""].filter(Boolean).join("；"));
    }
    return h + (notes.length ? '<div class="row notes">' + notes.map(function (x) { return "<span>" + x + "</span>"; }).join("") + "</div>" : "") + "</section>";
  }

  // ---------- 右侧详情 ----------
  function actions(u, spec) {
    var b = function (a, label, cls) { return '<button class="b ' + (cls || "") + '" data-a="' + a + '" data-v="' + esc(u.id) + '">' + label + "</button>"; };
    if (spec.act) { var custom = spec.act(u, b); if (custom !== undefined) return custom; }
    if (S.moved[u.id]) return ["已人工确认，会进入群发预览，发送前还会再核对一次。", b("unconfirm", "撤销确认")];
    if (u.code === "uncertain") return ["上次发送时企业微信没有回应。请先到群里看有没有收到。", b("unitGot", "群里有，记为已发") + b("unitNotGot", "群里没有，允许重发")];
    if (u.code === "held") return ["当前未齐套：" + esc((u.pendingList || []).join("、") || u.reason) + "。", b("confirmUnit", "我已核对，提前发这一车", "danger")];
    if (u.code === "unverified") return ["没查到结果，齐套未核实，自动推送先不发，等下一轮再查。", b("confirmUnit", "我已核实齐套，允许发送", "danger")];
    if (u.code === "mixed") return ["混有发过的旧单，自动推送已拦下。是同一车货就整车再发；如果是下一趟，先在下面把旧单内容删掉再发。", b("confirmUnit", "我已核对，允许发送", "danger")];
    if (u.code === "sent") return [esc((u.reason || "") + " 已发到" + u.group.name) + "。", u.canSend ? b("confirmUnit", "要重发这一车", "danger") : ""];
    if (u.manual) return [esc(u.manual) + "。", ""];
    if (u.code === "repost") return ["发过之后在途车牌变了，这次会补发一次。", ""];
    if (u.refetch || !u.canSend) return [esc(u.reason) + "。", ""];
    return null;
  }
  function pane(spec, list) {
    var u = list.find(function (x) { return x.id === S.open; });
    if (!u) return "";
    var act = actions(u, spec), draft = S.drafts[u.id], lost = S.lost[u.id], lock = !u.canSend;
    var h = '<aside class="pane" data-scr="pane ' + esc(u.id) + '" aria-label="车辆详情"><div class="ph"><span class="pt">' + esc(spec.paneTitle(u)) + "</span>" + tag(u)
      + '<span class="grow"></span><button class="sb" data-a="closePane" aria-label="关闭详情">关闭</button></div><div class="s">' + esc(spec.paneSub(u)) + "</div>";
    if (act) h += '<div class="act ' + (S.moved[u.id] || u.hasSent ? "red" : "") + '"><span>' + act[0] + "</span>" + (act[1] ? '<div class="row">' + act[1] + "</div>" : "") + "</div>";
    if (spec.paneTop) h += spec.paneTop(u);
    if (u.message) {
      h += '<label class="h3" for="umsg">群消息<small>' + (lock ? "现在不能发，这是按当前数据预排的" : draft ? "已手改，会原样带进群发预览" : "可以直接改字") + "</small></label>"
        + '<textarea id="umsg" class="box" data-f="umsg" data-v="' + esc(u.id) + '" rows="' + C.lines(textOf(u)) + '"' + (lock ? " readonly" : "") + ">" + esc(textOf(u)) + "</textarea>"
        + '<div class="row"><button class="sb" data-a="copyUnit" data-v="' + esc(u.id) + '">复制</button><button class="sb" id="umsgReset" data-a="undoDraft" data-v="' + esc(u.id) + '"'
        + (draft ? "" : " hidden") + '>恢复原文</button><span class="grow"></span><span class="s' + (u.group.bound ? "" : " warn-t") + '">发到：' + esc(u.group.name) + (u.group.bound ? "" : "（未绑定）") + "</span></div>";
      if (lost != null) h += '<div class="act"><span>数据更新后原文变了，之前手改的内容没有套用。</span><details open><summary>看之前改的内容</summary><div class="old">' + esc(lost)
        + '</div></details><div class="row"><button class="b" data-a="reuseDraft" data-v="' + esc(u.id) + '">核对过，继续用它</button><button class="b" data-a="dropLost" data-v="' + esc(u.id) + '">不用了</button></div></div>';
    } else if (u.kind !== "plan") h += '<p class="s">还没发车，发车后才有群消息。</p>';
    h += '<div class="h3">逐条判定</div><ul class="checks">' + u.checks.map(function (c) {
      return '<li class="' + c.state + '"><i aria-hidden="true">' + { ok: "✓", no: "✕", warn: "!" }[c.state] + "</i><b>" + esc(c.title) + "</b><span>" + esc(c.detail) + "</span></li>";
    }).join("") + "</ul>";
    if (u.fallbackName) h += '<button class="lk" data-a="unitAlias" data-v="' + esc(u.id) + '">维护仓库简称</button>';
    return h + (spec.paneMore ? spec.paneMore(u) : "") + "</aside>";
  }

  // ---------- 整页 ----------
  function render(p) {
    var spec = specs[p], s = stateOf(p), data = S[p];
    if (!data) return C.wait();
    var list = visible(p, s.tab), all = pageUnits(p, s.tab);
    var h = '<div class="bd ' + s.tab + '"><header class="head"><div class="ttl"><h1>' + esc(spec.title) + '</h1><span class="s">' + esc(C.whenText(C.metaOf(p))) + "</span></div>"
      + '<div class="row"><a class="sb" href="' + spec.url + '" target="_blank" rel="noopener noreferrer">打开平台网站 ↗</a><button class="sb" data-a="dir" data-v="'
      + esc(S.records && S.records.exportDirs[p]) + '">打开导出目录</button></div></header>' + fetchBand(spec, s);
    if (S.ovErr) h += '<div class="strip" role="alert">群发记录读取失败，暂不能预览。' + esc(S.ovErr) + "</div>";
    if (spec.tabs.length > 1) h += '<div class="btabs" role="tablist">' + spec.tabs.map(function (t) {
      var us = pageUnits(p, t.key), count = function (code) { return us.filter(function (u) { return u.code === code; }).length; }, again = count("repost"), on = us.filter(function (u) { return S.sel[u.id]; }).length;
      return '<button role="tab" class="' + t.key + '" data-a="boardTab" data-v="' + t.key + '" aria-selected="' + (t.key === s.tab) + '">' + t.name
        + "<small>" + (spec.tabNote ? esc(spec.tabNote(t.key, us)) : us.length + " " + t.unit + " · 可发 " + count("ready") + (again ? " · 待补发 " + again : "")) + (on ? " · 已勾 " + on : "") + "</small></button>";
    }).join("") + '<span class="s">取一次数，两边各用各的规则，' + (spec.apart || "勾选合并计算") + '</span></div>';
    h += rulesBand(spec, s) + filterBand(spec, s) + useBar(spec, s, list);
    var pg = C.paginate(p + s.tab, list);
    var ids = pg.rows.map(function (u) { return u.id; });
    var next = VM.autoOpen(ids.length ? ids : list.map(function (u) { return u.id; }), S.open, { shut: s.shut, wide: WIDE.matches, auto: S.auto });
    if (next !== S.open) { S.open = next; S.auto = !!next; }
    var opened = !!S.open && list.some(function (u) { return u.id === S.open; });
    h += '<div class="work' + (opened ? " has" : "") + '"><section class="tbl">';
    if (!list.length) h += '<p class="blank">' + (data.empty ? "选好日期和" + spec.sourceWord + "，点「" + esc(spec.fetchLabel(sources(p))) + "」开始。" : all.length ? "没有符合筛选条件的" + (s.tab === "plan" ? "计划。" : "车。") : s.tab === "plan" ? "没有还没排车的计划。" : "这个范围没有车。") + "</p>";
    else h += table(pg.rows, spec.columns(s.tab)) + C.pagerHtml(p + s.tab, pg);
    return h + "</section>" + pane(spec, list) + "</div></div>";
  }

  // ---------- 操作 ----------
  function open(id) {
    S.auto = false;
    if (S.open === id) return;
    S.open = id;
    stateOf(S.view).shut = false;
    C.render();
  }
  function move(by) {
    var p = S.view, s = stateOf(p), list = visible(p, s.tab);
    var ids = list.map(function (u) { return u.id; }), next = VM.step(ids, S.open, by);
    if (!next || next === S.open) return;
    S.open = next; S.auto = false;
    var at = ids.indexOf(next);
    if (at >= 0 && S.pageSize) S.pg[p + s.tab] = Math.floor(at / S.pageSize) + 1;
    C.render();
    var tr = [].find.call(document.querySelectorAll("tr[data-row]"), function (x) { return x.getAttribute("data-row") === next; });
    if (tr) tr.scrollIntoView({ block: "nearest" });
  }
  var A = {
    boardTab: function (v) { var s = stateOf(S.view); if (s.tab !== v) { s.tab = v; s.shut = false; S.open = ""; C.render(); } },
    rulesFold: function (v) { var s = stateOf(v); s.rules = !s.rules; store("console.rules." + v, s.rules); C.render(); },
    ruleSee: function (v) {
      var x = JSON.parse(v), s = stateOf(S.view), pick = {};
      if (s.tab !== x[0]) s.shut = false;
      s.tab = x[0]; pick[x[1]] = x[2]; s.pick[s.tab] = pick; s.q[s.tab] = "";
      C.resetPages(); C.render();
    },
    clearPick: function () { var s = stateOf(S.view); s.pick[s.tab] = {}; s.q[s.tab] = ""; C.resetPages(); C.render(); },
    pickUnits: function (v) {
      var p = S.view, s = stateOf(p);
      if (v === "none") { S.sel = {}; S.moved = {}; }
      else visible(p, s.tab).forEach(function (u) { if (u.canExport && (v === "all" || u.defaultChecked)) S.sel[u.id] = true; });
      C.render();
    },
    dropHidden: function () {
      bag(S.view).hidden.forEach(function (u) { delete S.sel[u.id]; delete S.moved[u.id]; });
      C.render();
    },
    closePane: function () { S.open = ""; stateOf(S.view).shut = true; C.render(); },
    showPane: function () { stateOf(S.view).shut = false; C.render(); },
    confirmUnit: function (id) { var u = find(id); S.moved[id] = u.ack; S.sel[id] = true; C.render(); },
    unconfirm: function (id) { delete S.moved[id]; delete S.sel[id]; C.render(); },
    undoDraft: function (id) { delete S.drafts[id]; C.render(); },
    reuseDraft: function (id) { S.drafts[id] = { base: find(id).message, text: S.lost[id] }; delete S.lost[id]; C.render(); },
    dropLost: function (id) { delete S.lost[id]; C.render(); },
    copyUnit: function (id) { C.copyText(textOf(find(id))); },
    unitGot: function (id) { settle(find(id), "mark_sent"); },
    unitNotGot: function (id) { settle(find(id), "allow_retry"); },
    unitAlias: function (id) { var d = find(id).destination; C.newAlias(/客户$/.test(d) ? d.replace(/客户$/, "") : ""); },
    foldAll: function (v) { var s = stateOf(S.view); s.fold[s.tab] = { one: {}, all: v === "open" }; C.render(); },
    foldOne: function (id) {
      var s = stateOf(S.view), f = foldOf(S.view, s.tab);
      f.one[id] = !VM.unfolded(find(id), f); C.render();
    },
    exportUnits: function () {
      var p = S.view, s = stateOf(p), b = bag(p);
      var list = b.usable.length ? b.usable : visible(p, s.tab).filter(function (u) { return u.canExport; });
      C.exportKeys(p, { keys: VM.exportKeys(list) });
    },
    previewUnits: function () { C.openConfirm(S.view, bag(S.view).send); }
  };
  // 合并成一条消息的几行要一起处理，否则剩下的行会变成「含已发旧单」
  function settle(u, action) {
    u.keys.reduce(function (job, key) { return job.then(function () { return C.resolve(u.platform, key, action, null, true); }); }, Promise.resolve())
      .then(function () { return C.refresh(); });
  }
  function change(c, v, el) {
    var p = S.view, s = has(p) && stateOf(p);
    if (c === "unit") { if (el.checked) S.sel[v] = true; else { delete S.sel[v]; delete S.moved[v]; } }
    else if (c === "unitPage") [].forEach.call(document.querySelectorAll('input[data-c="unit"]'), function (x) {
      var id = x.getAttribute("data-v");
      if (x.disabled) return;
      if (el.checked) S.sel[id] = true; else { delete S.sel[id]; delete S.moved[id]; }
    });
    else if (c === "facet") { s.pick[s.tab] = VM.toggle(s.pick[s.tab] || {}, el.getAttribute("data-g"), v); C.resetPages(); }
    else if (c === "src") s.src[v] = el.checked;
    else if (c === "only") s.only = el.checked;
    else return false;
    C.render();
    return true;
  }
  function field(f, value, id) {
    if (f === "bq") { var s = stateOf(S.view); s.q[s.tab] = value; C.resetPages(); C.render(); return true; }
    if (f !== "umsg") return false;
    var u = find(id), was = !!S.drafts[id];
    if (value === (u.message || "")) delete S.drafts[id]; else S.drafts[id] = { base: u.message || "", text: value };
    document.getElementById("umsgReset").hidden = !S.drafts[id];
    if (was !== !!S.drafts[id]) C.render();
    return true;
  }
  function clickRow(e) {
    var tr = e.target.closest("tr[data-row]");
    if (!tr) return false;
    var hit = { pickCell: !!e.target.closest(".pickcell"), control: !!e.target.closest("button,a,input,select,textarea,label,summary"), selection: String(window.getSelection() || "") };
    if (VM.rowClick(hit) === "open") open(tr.getAttribute("data-row"));
    return true;
  }
  function key(e) {
    if (!has(S.view) || document.querySelector("dialog[open]") || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "Escape" && S.open) {
      if (/^(INPUT|SELECT)$/.test(e.target.tagName) && e.target.type !== "checkbox") return;
      e.preventDefault(); A.closePane(); return;
    }
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && S.open) {
      if (/^(TEXTAREA|SELECT)$/.test(e.target.tagName) || (e.target.tagName === "INPUT" && e.target.type !== "checkbox")) return;
      e.preventDefault(); move(e.key === "ArrowDown" ? 1 : -1);
    }
  }
  // 重新获取数据后调用：勾选和确认作废，手改过的字能保留就保留
  function updated(p, before) {
    var known = {};
    before.concat(units(p)).forEach(function (u) { known[u.id] = true; });
    [S.sel, S.moved].forEach(function (map) { Object.keys(map).forEach(function (id) { if (known[id]) delete map[id]; }); });
    var mine = {}, got;
    Object.keys(S.drafts).forEach(function (id) { if (known[id]) { mine[id] = S.drafts[id]; delete S.drafts[id]; } });
    got = VM.reconcileDrafts(mine, units(p));
    Object.assign(S.drafts, got.keep); Object.assign(S.lost, got.lost);
    if (specs[p]) {
      var s = stateOf(p);
      s.shut = false;      // 新取的数据重新带出第一辆的详情
      Object.keys(s.fold).forEach(function (k) { s.fold[k] = { one: {}, all: s.fold[k].all }; });
    }
  }

  return { register: register, has: has, render: render, actions: A, change: change, field: field, clickRow: clickRow, key: key, updated: updated,
    units: units, find: find, sources: sources, stateOf: stateOf, foldOf: foldOf, selectDefaults: selectDefaults, textOf: textOf, policy: policy,
    ui: { two: two, el: el, mini: mini, tags: tags, ruleCard: ruleCard, countLink: countLink } };
};
