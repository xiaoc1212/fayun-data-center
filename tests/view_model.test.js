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
};
let failed = 0;
for (const [name, run] of Object.entries(tests)) {
  try { run(); console.log("ok   " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n" + e.message); }
}
process.exit(failed ? 1 : 0);
