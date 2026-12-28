/* 在页面里运行的只读检查：量列、找截断、对筛选用词、找旧术语。
   由 tests/page_check.py 注入；也可以整段粘进浏览器控制台，再执行 pageProbe.layout() 单独看一页。只点筛选框和表格行，不联网、不勾选、不发送。 */
window.pageProbe = (function () {
  "use strict";
  // 已定稿停用的旧叫法
  var OLD = ["装货识别", "已固定车号", "30 天最多", "最大体积", "暂用开单量", "数量口径", "车牌来源", "含已发的单", "只走了一部分", "装货与在途车牌不同", "请人工发", "需人工发",
    "未发车(30)", "回查", "扣住", "扣留", "未放行", "归日", "抬头", "兜底", "命中", "槽位", "SQLite", "账本", "IF", "THEN", "切换初始化", "测试守着", "发货基地", "物流状态", "单据状态", "联网查询", "装车情况", "发车判定", "已装齐", "部分装车"];
  function all(sel, root) { return [].slice.call((root || document).querySelectorAll(sel)); }
  function shown(el) { return !!el && el.getClientRects().length > 0; }
  function key(el) { return ([].find.call(el.classList, function (c) { return c.indexOf("c-") === 0; }) || "").slice(2); }
  // 文字被自己的格子裁掉。收货地是会变长的地址，按约定省略，不算
  function clipped(root) {
    var bad = [], walk = document.createTreeWalker(root, 4), node, range = document.createRange();
    while ((node = walk.nextNode())) {
      if (!node.data.trim() || !shown(node.parentElement) || node.parentElement.closest("textarea,option,.c-to,.opts input")) continue;
      range.selectNodeContents(node);
      var r = range.getBoundingClientRect(), box = node.parentElement;
      while (box && box !== document.body) {
        if (getComputedStyle(box).overflowX !== "visible") {
          var b = box.getBoundingClientRect();
          if (r.right > b.right + 1 || r.left < b.left - 1) { bad.push(node.data.trim()); break; }
        }
        box = box.parentElement;
      }
    }
    return bad;
  }
  function layout() {
    var ths = all(".bt thead th").filter(shown), main = all(".bt tbody tr:not(.sub-row)");
    var facet = function (label, value) {
      var g = all(".g").find(function (x) { return x.querySelector(".lbl").textContent === label; });
      var c = g && all(".chip", g).find(function (x) { return x.childNodes[1].data === value; });
      return c ? +c.querySelector("i").textContent : 0;
    };
    var tab = document.querySelector('.btabs [aria-selected=true] small'), said = tab && /可发 (\d+)/.exec(tab.textContent);
    var gaps = all(".fl").reduce(function (a, line) {
      var gs = all(".g", line);
      return a.concat(gs.slice(1).map(function (g, i) {
        var p = gs[i].getBoundingClientRect(), q = g.getBoundingClientRect();
        return q.top > p.top + 4 ? 99 : Math.round(q.left - p.right);
      }));
    }, []);
    return {
      font: getComputedStyle(document.body).fontFamily, width: innerWidth, table: Math.round(document.querySelector(".tbl").getBoundingClientRect().width),
      keys: ths.map(key), names: ths.map(function (t) { return [].filter.call(t.childNodes, function (n) { return n.nodeType === 3; }).map(function (n) { return n.data; }).join(""); }),
      widths: ths.map(function (t) { return Math.round(t.getBoundingClientRect().width); }),
      left: ths.map(function (t) { return Math.round(t.getBoundingClientRect().left); }), to: Math.round(document.querySelector("th.c-to").getBoundingClientRect().width),
      overflow: document.documentElement.scrollWidth - innerWidth, clipped: clipped(document.querySelector(".tbl")).concat(clipped(document.querySelector(".look")), clipped(document.querySelector(".use"))),
      rowHeight: Math.max.apply(null, main.map(function (t) { return Math.round(t.getBoundingClientRect().height); })), rows: main.length,
      filterLines: all(".fl").length, filterWrapped: all(".fl").filter(function (x) { return x.getBoundingClientRect().height > 40; }).length, gaps: gaps,
      titlesMarked: all(".g .lbl").every(function (x) { var c = getComputedStyle(x); return parseFloat(c.borderLeftWidth) >= 3 && c.backgroundColor !== "rgba(0, 0, 0, 0)"; }),
      pane: !!document.querySelector(".pane"), tabReady: said ? +said[1] : null, facetReady: said ? facet("能不能发", "可发") : null, useHeight: Math.round(document.querySelector(".use").getBoundingClientRect().height)
    };
  }
  // 逐个点筛选项：筛出来的每一行里都要能原样看到这个词，行数要和选项上的数字一样
  function facets() {
    var bad = [], checked = 0;
    var list = all(".look input[data-c=facet]").map(function (x) { return [x.getAttribute("data-g"), x.getAttribute("data-v")]; });
    var box = function (k) { return all(".look input[data-c=facet]").find(function (x) { return x.getAttribute("data-g") === k[0] && x.getAttribute("data-v") === k[1]; }); };
    list.forEach(function (k) {
      var x = box(k), n = x && +x.parentElement.querySelector("i").textContent;
      if (!x || !n) return;
      x.click(); checked++;
      var rows = all(".bt tbody tr:not(.sub-row)");
      var pager = document.querySelector(".pager b + b"), total = pager ? +pager.textContent : rows.length;
      if (total !== n) bad.push(k[1] + "：写着 " + n + "，筛出 " + total);
      var miss = rows.filter(function (t) { return t.innerText.replace(/\s+/g, "").indexOf(k[1].replace(/\s+/g, "")) < 0; }).length;
      if (miss) bad.push(k[1] + "：有 " + miss + " 行看不到这个词");
      box(k).click();
    });
    return { checked: checked, bad: bad };
  }
  function oldWords() {
    var text = document.body.innerText + " " + all("[title],[placeholder],[aria-label]").map(function (x) { return [x.title, x.placeholder, x.getAttribute("aria-label")].join(" "); }).join(" ");
    return OLD.filter(function (w) { return text.indexOf(w) >= 0; }).concat(text.match(/\btest_\w+/g) || []);
  }
  // 维护页的内容允许在表格内滚动。导航、图标和页头不能依赖整页溢出检查。
  function management() {
    var bad = [], nav = document.querySelector(".nav-links");
    if (!nav || nav.scrollWidth > nav.clientWidth) bad.push("导航横向溢出");
    if (document.documentElement.scrollWidth > innerWidth) bad.push("整页横向溢出");
    if (all("#page h1").length !== 1) bad.push("缺少唯一页标题");
    all(".nav .sec,.nv,.nv-lbl,.mode,.management .sec-hd,.management .page-head").forEach(function (el) {
      if (!shown(el)) return;
      if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) bad.push("文字裁切 " + el.innerText.slice(0, 15));
    });
    all("#page svg").forEach(function (icon) {
      if (icon.clientHeight > 32 || icon.clientWidth > 32) bad.push("辅助图标过大");
    });
    return bad;
  }
  return { layout: layout, facets: facets, oldWords: oldWords, management: management };
})();
true;
