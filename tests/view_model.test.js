// 由 tests/test_view_model.py 用 node 运行；也可以直接 node tests/view_model.test.js
"use strict";
const assert = require("assert");
const path = require("path");
const VM = require(path.join(__dirname, "..", "static", "view_model.js"));

const unit = (id, page, code, site, extra) => Object.assign({ id, page, code, label: code, site, keys: [id], canSend: true, ack: "",
  lines: [], message: "m-" + id }, extra);
const units = [
  unit("a", "normal", "可发", "合肥", { plate: "鲁B00001", orderNos: ["CP1"] }),
  unit("b", "normal", "未齐套", "合肥", { ack: "early", driver: "测试乙" }),
  unit("c", "normal", "可发", "无锡", { address: "江苏某路" }),
  unit("d", "normal", "未发车", "无锡", { canSend: false }),
  unit("q", "qingshui", "可发", "清水", { keys: ["q1", "q2"], lines: [{ cp: "CP9", plate: "皖N00009" }] }),
];
const groups = [
  { key: "code", label: "能不能发", options: ["可发", "未齐套", "已发送"], values: u => [u.label] },
  { key: "site", label: "服务平台", options: ["合肥"], values: u => [u.site] },
];
const ids = list => list.map(u => u.id);
const tests = {
  "同组任一、跨组同时、不勾等于全部"() {
    assert.deepStrictEqual(ids(VM.filter(units, groups, {}, "")), ["a", "b", "c", "d", "q"]);
    assert.deepStrictEqual(ids(VM.filter(units, groups, { code: ["可发", "未齐套"] }, "")), ["a", "b", "c", "q"]);
    assert.deepStrictEqual(ids(VM.filter(units, groups, { code: ["可发"], site: ["合肥"] }, "")), ["a"]);
  },
  "一次粘贴多个单号，子行里的单号和车牌也能搜到"() {
    assert.deepStrictEqual(ids(VM.filter(units, groups, {}, "cp1\nCP9")), ["a", "q"]);
    assert.deepStrictEqual(ids(VM.filter(units, groups, {}, "皖n00009，测试乙")), ["b", "q"]);
  },
  "数量按其他组计算，零也保留，新选项排后面"() {
    const [code, site] = VM.facets(units, groups, { site: ["合肥"] }, "");
    assert.deepStrictEqual(code.options.map(o => [o.value, o.count]), [["可发", 1], ["未齐套", 1], ["已发送", 0], ["未发车", 0]]);
    assert.deepStrictEqual(site.options.map(o => [o.value, o.count, o.on]), [["合肥", 2, true], ["无锡", 2, false], ["清水", 1, false]]);
  },
  "打钩不改原对象，取消最后一项等于不限"() {
    const before = {}, on = VM.toggle(before, "code", "可发");
    assert.deepStrictEqual([before, on, VM.toggle(on, "code", "可发")], [{}, { code: ["可发"] }, {}]);
  },
  "两个分页合并勾选；被筛掉的只提醒，不导出不发群"() {
    const sel = { a: true, b: true, c: true, q: true }, shown = { a: 1, b: 1, d: 1, q: 1 };
    let bag = VM.bag(units, sel, shown, {});
    assert.deepStrictEqual([ids(bag.usable), ids(bag.hidden), ids(bag.send), ids(bag.blocked)], [["a", "b", "q"], ["c"], ["a", "q"], ["b"]]);
    assert.deepStrictEqual(bag.pages, { normal: 2, qingshui: 1 });
    assert.deepStrictEqual(VM.exportKeys(bag.usable), ["a", "b", "q1", "q2"]);
    bag = VM.bag(units, sel, shown, { b: "early" }, "normal");
    assert.deepStrictEqual([ids(bag.send), ids(bag.elsewhere)], [["a", "b"], ["q"]]);
  },
  "未发车能导出不能发；确认的种类要对得上"() {
    const bag = VM.bag(units, { d: true }, { d: 1 }, { d: "early" });
    assert.deepStrictEqual([ids(bag.usable), ids(bag.send)], [["d"], []]);
    assert.strictEqual(VM.ready(units[1], { b: "resend" }), false);
    assert.strictEqual(VM.ready(units[1], { b: "early" }), true);
    assert.deepStrictEqual(VM.exportKeys([unit("w", "qingshui", "未发车", "", { keys: [], pendingKeys: ["P1"] })]), ["P1"]);
  },
  "整行点击与勾选、选中文字互不误触"() {
    assert.strictEqual(VM.rowClick({}), "open");
    assert.strictEqual(VM.rowClick({ selection: "  " }), "open");
    for (const hit of [{ pickCell: true }, { control: true }, { selection: "CP0001" }]) assert.strictEqual(VM.rowClick(hit), "");
  },
  "上下键切车，到头停住"() {
    assert.deepStrictEqual([VM.step(["a", "b"], "a", 1), VM.step(["a", "b"], "b", 1), VM.step(["a", "b"], "a", -1), VM.step([], "", 1)],
      ["b", "b", "a", ""]);
  },
  "右侧默认带出本页第一辆，手动关掉和窄屏时不自动打开"() {
    const ids = ["a", "b"], wide = { wide: true };
    assert.deepStrictEqual([VM.autoOpen(ids, "", wide), VM.autoOpen(ids, "b", wide), VM.autoOpen(ids, "别页的车", wide), VM.autoOpen([], "", wide)],
      ["a", "b", "a", ""]);
    assert.strictEqual(VM.autoOpen(ids, "b", { wide: true, shut: true }), "");
    assert.deepStrictEqual([VM.autoOpen(ids, "", {}), VM.autoOpen(ids, "b", {}), VM.autoOpen(ids, "a", { auto: true })], ["", "b", ""]);
  },
  "异常车默认展开子行，单独点过的优先"() {
    const ok = { id: "x", code: "ready" }, bad = { id: "y", code: "held" };
    assert.deepStrictEqual([VM.unfolded(ok, {}), VM.unfolded(bad, {}), VM.unfolded(ok, { all: true }), VM.unfolded(bad, { all: false })],
      [false, true, true, false]);
    assert.strictEqual(VM.unfolded(bad, { all: false, one: { y: true } }), true);
  },
  "重新获取后原文变了，不直接套用旧的手改"() {
    const got = VM.reconcileDrafts({ a: { base: "m-a", text: "1" }, b: { base: "旧", text: "2" }, z: { base: "", text: "3" } }, units);
    assert.deepStrictEqual(got, { keep: { a: { base: "m-a", text: "1" } }, lost: { b: "2" } });
  },
  "分群站点池拆分芜湖基干与芜湖清水、排除仅导Excel并收编新站点"() {
    const pool = VM.sitePool("annto", [
      { platform: "annto", site: "南京基干中心" },
      { platform: "annto", site: "佛山基干中心" },
      { platform: "annto", site: "滁州基干中心" },
    ], ["合肥基干中心", "芜湖清水基干中心"], ["佛山基干中心"]);
    const keys = pool.map(s => s.key);
    assert(keys.includes("芜湖基干") && keys.includes("芜湖清水"));
    assert(keys.includes("南京"));
    assert(!keys.includes("佛山"));
    assert.strictEqual(keys.filter(k => k === "滁州").length, 1);
    // 界面展示必须用完整中心名，且实际数据里的名称覆盖默认尾缀
    assert.strictEqual(pool.find(s => s.key === "合肥").label, "合肥基干中心");
    assert.strictEqual(pool.find(s => s.key === "芜湖基干").label, "芜湖基干中心");
    assert.strictEqual(pool.find(s => s.key === "芜湖清水").label, "芜湖清水基干中心");
    assert.strictEqual(pool.find(s => s.key === "南京").label, "南京基干中心");
    assert.strictEqual(pool.find(s => s.key === "滁州").label, "滁州基干中心");
  },
  "分群唯一归属：被别群选走的不能重选，取消旧宽词自动展开释放"() {
    const pool = VM.sitePool("annto", [], [], ["佛山基干中心"]);
    const routes = [
      { groupName: "无锡测试", platform: "annto", sites: ["无锡"], isDefault: false },
      { groupName: "芜湖合肥测试", platform: "annto", sites: ["芜湖", "合肥", "滁州"], isDefault: true },
      { groupName: "新分群", platform: "annto", sites: [], isDefault: false },
    ];
    let own = VM.siteOwners(routes, "annto", pool);
    assert.strictEqual(own.owners["无锡"], 0);
    assert.strictEqual(own.owners["芜湖基干"], 1);
    assert.strictEqual(own.owners["芜湖清水"], 1);
    assert.strictEqual(own.owners["武汉"], -1);
    // 已被 0 号群选走的「无锡」，在 2 号群里点击无效（唯一归属）
    const wuxi = pool.find(s => s.key === "无锡");
    const ignored = VM.toggleRouteSite(routes, 2, wuxi, pool);
    assert.deepStrictEqual(ignored[2].sites, []);
    // 在 1 号群取消「芜湖清水」，旧关键词「芜湖」自动展开为「芜湖基干」，释放「芜湖清水」
    const qs = pool.find(s => s.key === "芜湖清水");
    const split = VM.toggleRouteSite(routes, 1, qs, pool);
    assert(split[1].sites.includes("芜湖基干") && !split[1].sites.includes("芜湖"));
    assert.strictEqual(VM.siteOwners(split, "annto", pool).owners["芜湖清水"], -1);
    // 释放后的「芜湖清水」可被 2 号群选中
    const moved = VM.toggleRouteSite(split, 2, qs, pool);
    assert.strictEqual(VM.siteOwners(moved, "annto", pool).owners["芜湖清水"], 2);
    assert.strictEqual(VM.matchRoute(moved, "annto", "芜湖清水基干中心").index, 2);
    assert.strictEqual(VM.matchRoute(moved, "annto", "芜湖基干中心").index, 1);
  },
  "恒安通配星号取消单基地时自动展开其余基地"() {
    const pool = VM.sitePool("hengan", [], [], []);
    const routes = [{ groupName: "恒安测试", platform: "hengan", sites: ["*"], isDefault: false }];
    const sd = pool.find(s => s.key === "山东基地");
    const next = VM.toggleRouteSite(routes, 0, sd, pool);
    assert.deepStrictEqual(next[0].sites.sort(), ["上虞基地", "芜湖基地"]);
    assert.strictEqual(VM.siteOwners(next, "hengan", pool).owners["山东基地"], -1);
  },
  "分群模拟沙盘实时按编辑中规则分箱，并带入手改文案和兜底标记"() {
    const routes = [
      { groupName: "无锡测试", platform: "annto", sites: ["无锡"], chatId: "c1", isDefault: false },
      { groupName: "芜湖合肥测试", platform: "annto", sites: ["合肥"], chatId: "", isDefault: true },
      { groupName: "空新群", platform: "annto", sites: [], chatId: "", isDefault: false },
    ];
    const sample = [
      { id: "u1", platform: "annto", site: "无锡基干中心", code: "ready", label: "可发", message: "原文1" },
      { id: "u2", platform: "annto", site: "临沂配送中心", code: "held", label: "未齐套", message: "原文2" },
      { id: "u3", platform: "hengan", site: "山东基地", code: "ready", label: "可发", message: "恒安1" },
    ];
    const sim = VM.simulateRoutes(routes, sample, { u1: { text: "手改1" } });
    assert.strictEqual(sim.groups[0].items.length, 1);
    assert.strictEqual(sim.groups[0].items[0].text, "手改1");
    assert.strictEqual(sim.groups[0].items[0].via, "match");
    assert.strictEqual(sim.groups[1].items.length, 1);
    assert.strictEqual(sim.groups[1].items[0].via, "default");
    assert.strictEqual(sim.groups[1].heldCount, 1);
    assert.strictEqual(sim.groups[2].items.length, 0);
    assert.strictEqual(sim.unmatched.length, 1);
    assert.strictEqual(sim.unmatched[0].unit.id, "u3");
  },
  "次级筛选 hideZero 只保留有数据或已勾选的项，并保留行号和 alert 标记"() {
    const gs = [
      { key: "code", label: "能不能发", options: ["可发", "未齐套", "已发送"], values: u => [u.label] },
      { key: "note", line: 1, label: "需要留意", alert: true, hideZero: true,
        options: ["含已发的单", "未匹配仓库", "消息已手改"], values: u => u.id === "a" ? ["未匹配仓库"] : [] },
    ];
    const [main, note] = VM.facets(units, gs, { note: ["消息已手改"] }, "");
    assert.strictEqual(main.line, 3);
    assert.strictEqual(main.options.length, 4);
    assert.strictEqual(note.line, 1);
    assert.strictEqual(note.alert, true);
    assert.deepStrictEqual(note.options.map(o => [o.value, o.count, o.on]), [["未匹配仓库", 1, false], ["消息已手改", 0, true]]);
  },
  "固定筛选行 fixed 默认全部勾选锁定且保留计数与提示"() {
    const gs = [
      { key: "code", label: "能不能发", options: ["可发", "未齐套"], values: u => [u.label] },
      { key: "site", label: "服务平台", fixed: true, fixedTip: "本页固定为芜湖清水业务", options: ["清水"], values: u => [u.site] },
      { key: "group", label: "目标群", fixed: true, fixedTip: "在「分群与模拟」中调整", options: ["芜湖合肥测试"], values: () => ["芜湖合肥测试"] },
    ];
    const qsUnits = [unit("q1", "qingshui", "可发", "清水"), unit("q2", "qingshui", "未齐套", "清水")];
    const [, site, group] = VM.facets(qsUnits, gs, { code: ["可发"] }, "");
    assert.strictEqual(site.fixed, true);
    assert.strictEqual(site.fixedTip, "本页固定为芜湖清水业务");
    assert.deepStrictEqual(site.options, [{ value: "清水", count: 1, on: true, fixed: true }]);
    assert.strictEqual(group.fixed, true);
    assert.deepStrictEqual(group.options, [{ value: "芜湖合肥测试", count: 1, on: true, fixed: true }]);
    // 即使当前 0 条数据，固定项仍保留勾选锁定
    const [, emptySite] = VM.facets([], gs, {}, "");
    assert.deepStrictEqual(emptySite.options, [{ value: "清水", count: 0, on: true, fixed: true }]);
    // 固定项不放进 picked，不会误滤掉数据
    assert.deepStrictEqual(ids(VM.filter(qsUnits, gs, { code: ["可发"] }, "")), ["q1"]);
  },
  "清水单车含多状态 CP 时按单据状态筛选可命中，固定所属账号同步计数"() {
    const qsUnits = [
      unit("q1", "qingshui", "未齐套", "芜湖清水基干中心", { account: "青佳", statuses: ["在途", "待到车"] }),
      unit("q2", "qingshui", "可发", "芜湖清水基干中心", { account: "青佳", statuses: ["在途", "抵达"] }),
    ];
    const gs = [
      { key: "status", label: "单据状态", hideZero: true, options: ["待到车", "在途", "抵达"], values: u => u.statuses },
      { key: "account", label: "所属账号", fixed: true, fixedTip: "本页固定范围", options: ["青佳"], values: u => [u.account] },
    ];
    assert.deepStrictEqual(ids(VM.filter(qsUnits, gs, { status: ["待到车"] }, "")), ["q1"]);
    const [st, acc] = VM.facets(qsUnits, gs, { status: ["待到车"] }, "");
    assert.deepStrictEqual(st.options.map(o => [o.value, o.count, o.on]), [["待到车", 1, true], ["在途", 2, false], ["抵达", 1, false]]);
    assert.deepStrictEqual(acc.options, [{ value: "青佳", count: 1, on: true, fixed: true }]);
  },
  "统一列模型：顺序固定，只有依据、单位、单号三列等各页起名，标准档在 1440 放得下"() {
    assert.deepStrictEqual(VM.COLS.map(c => c.key), ["pick", "code", "time", "status", "whole", "plate", "basis", "driver", "from", "account", "group", "to", "qty", "volume", "gross", "no"]);
    assert.deepStrictEqual(VM.COLS.filter(c => !c.name).map(c => c.key), ["pick", "basis", "qty", "no"]);
    assert.deepStrictEqual(VM.COLS.filter(c => !c.width).map(c => c.key), ["to"]);
    const standard = VM.COLS.filter(c => !c.wide).reduce((a, c) => a + c.width, 0);
    assert.ok(standard + 110 <= 1213, "1440 窗口减去导航、边距和滚动条剩 1213，标准档固定列共 " + standard);
  },
  "提醒标签和筛选项同一套词，表格里的短原因放得下"() {
    const u = unit("a", "normal", "可发", "合肥", { hasSent: true, manual: "要人工发的说明", partial: true, fallbackName: true, plate: "鲁B1", transitPlate: "鲁B2",
      plateDiff: true, driverDiff: true, suspect: true });
    assert.deepStrictEqual(VM.tagsOf(u, true).sort(), Object.values(VM.TAGS).sort());
    assert.deepStrictEqual(VM.tagsOf(unit("b", "normal", "可发", "合肥", { plate: "鲁B1", transitPlate: "鲁B1" }), false), []);
    for (const code of ["held", "unverified", "mixed", "uncertain", "pending", "repost", "stale", "corrupt", "before14", "departure", "wait22", "expired", "departed", "confirm", "unmatched", "signed"]) {
      const text = VM.brief({ code, pendingList: ["X"], reason: "一段很长很长的完整原因" });
      assert.ok(text && text.length <= 7, code + "：" + text);
    }
    assert.strictEqual(VM.brief({ code: "signed" }), "已签收不补发");
    assert.strictEqual(VM.brief({ code: "held", pendingList: ["A", "B"] }), "还差 2 张");
    assert.strictEqual(VM.brief({ code: "ready", reason: "发车 1 / 1 单" }), "");
    assert.strictEqual(VM.statusText("30"), "未发车");
  },
  "敏思达分群按业务（康佳/新飞）归属与模拟，不混入发货城市或待发计划"() {
    const sample = [
      { id: "k1", platform: "konka", page: "records", site: "滁州市", routeSite: "康佳", code: "ready", label: "可发", message: "康佳混装1" },
      { id: "k2", platform: "konka", page: "records", site: "滁州市", routeSite: "新飞", code: "signed", label: "不补发", message: "已签收1" },
      { id: "p1", platform: "konka", page: "plan", site: "滁州市", code: "pending", label: "未发车", message: "" },
    ];
    const pool = VM.sitePool("konka", sample, [], []);
    assert.deepStrictEqual(pool.map(s => s.key), ["康佳", "新飞"]);
    const routes = [
      { groupName: "敏思达测试", platform: "konka", sites: ["康佳"], chatId: "c-kk", isDefault: false },
      { groupName: "新飞独立群", platform: "konka", sites: ["新飞"], chatId: "", isDefault: false },
    ];
    const sim = VM.simulateRoutes(routes, sample.filter(u => u.page === "records"), {});
    assert.strictEqual(sim.groups[0].readyCount, 1);
    assert.strictEqual(sim.groups[0].items[0].unit.id, "k1");
    assert.strictEqual(sim.groups[1].heldCount, 1);
    assert.strictEqual(sim.groups[1].items[0].unit.id, "k2");
    assert.strictEqual(sim.unmatched.length, 0);
  },
};
let failed = 0;
for (const [name, run] of Object.entries(tests)) {
  try { run(); console.log("ok   " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n" + e.message); }
}
process.exit(failed ? 1 : 0);
