# -*- coding: utf-8 -*-
"""业务规则清单：页面「本页规则」、车辆详情的逐条判定、系统设置里的规则说明都从这里取。

- 天数、时间点、适用中心一律从程序的常量和配置读取，不在文字里写死；
- 每条规则写明由哪些测试守着，tests/test_policy_catalog.py 会检查测试真实存在、参数与代码一致；
- 只用于说明，不能从页面关闭或修改。
"""
import hengan_console as H


def _names(items):
    return "、".join(items) or "无"


def build(S):
    accounts = {a["id"]: a["client"] for a in S.ANNTO.enabled_accounts()}
    zhilian = accounts.get("zhilian")
    back, history = S.CONFIRM_LOOKBACK_DAYS, S.DRIVER_PLATE_HISTORY_DAYS
    ready = _names([S.STATUS_MAP[c] for c in S.VEHICLE_READY_STATUS_CODES])
    gate, late = "%02d:%02d" % H.PUSH_GATE_TIME, "%02d:%02d" % H.PUSH_CUTOFF_TIME
    jitter = H.PUSH_JITTER_MAX_SECONDS // 60
    special, excel_only = _names(S.driver_plate_sites()), _names(S.excel_only_sites())

    def rule(rid, page, title, short, scope, why, tests, params=None, card=True):
        return {"id": rid, "page": page, "title": title, "short": short, "scope": scope, "why": why,
                "tests": tests, "params": params or {}, "card": card}

    return [
        # ---- 安得 · 普通中心 ----
        rule("annto-ready", "normal", "齐套才发",
             "整车 CP 都到%s才发。没查到结果时先不发。" % ready, "全部中心",
             "避免一车分几次发、方数不全。宁可晚发一轮，也不发半截车。",
             ["test_baseline.Baseline.test_hold_until_all_loaded",
              "test_full_fetch.FailClosed.test_scheduled_push_waits_for_the_next_round"],
             {"readyStatus": list(S.VEHICLE_READY_STATUS_CODES)}),
        rule("annto-full", "normal", "先取全，再筛选",
             "多取前 %d 天的单；算哪一天发的，看整趟最后一张 CP 的发车时间。" % back, "全部中心",
             "前一天建单、当天才发车的车不会漏；只取部分状态会让方数和日期都算错。",
             ["test_full_fetch.FullFetch.test_arrived_and_in_transit_orders_of_one_trip_stay_together",
              "test_full_fetch.FullFetch.test_arrived_order_decides_the_day_of_the_trip"], {"lookbackDays": back}),
        rule("annto-repost", "normal", "改车牌补发一次",
             "发群后在途车牌变了，每张 CP 自动补发一次，之后再改不发。", "名称含「芜湖」的中心",
             "这些中心的群消息里写了在途车牌，车牌变了消息就过时。",
             ["test_baseline.Baseline.test_plate_change_reposts_once_wuhu_only"]),
        rule("annto-dedupe", "normal", "按 CP 去重",
             "发过的 CP 不再发，车牌改了也认得出。", "全部中心", "防止重复发送。",
             ["test_baseline.Baseline.test_dedupe_by_cp"]),
        rule("annto-excel-only", "normal", "只进 Excel", "不展示、不发群，可单独导出。", excel_only,
             "不是我们的业务，但要留数据供导入公司物流平台。",
             ["test_baseline.Baseline.test_foshan_excel_only",
              "test_policy_catalog.Export.test_excel_only_sites_have_their_own_export"], {"sites": S.excel_only_sites()}),
        rule("annto-zhilian", "normal", "智链只取无锡",
             "%s发往 %d 个报价城市的单。" % (_names(zhilian.sites), len(zhilian.dest_cities)) if zhilian else "未启用",
             "智链账号", "这个账号只负责联合招标的线路。", ["test_policy_catalog.Catalog.test_parameters_match_the_program"],
             {"sites": list(zhilian.sites), "cities": list(zhilian.dest_cities)} if zhilian else {}, card=False),
        # ---- 安得 · 芜湖清水 ----
        rule("qs-driver", "qingshui", "认司机，不认车牌",
             "同一司机的单算一车，合成一条消息。一车可能装 2～3 天。", special,
             "开单时先填虚假车牌锁单，装完又会改回去；发车时司机一定是真的。",
             ["test_baseline.Baseline.test_wuhu_driver_merge_two_plates",
              "test_full_fetch.QingShui.test_truck_loaded_over_three_days_is_one_message_of_150"], {"sites": S.driver_plate_sites()}),
        rule("qs-ready", "qingshui", "未齐套先不发",
             "再查一遍他近 %d 天的所有单，还没齐套或没查到结果，就先不发。" % S.VEHICLE_WAIT_LOOKBACK_DAYS, special,
             "只要系统里还有他的单未齐套，信息就不发，免得一车被切碎。",
             ["test_baseline.Baseline.test_hold_until_all_loaded",
              "test_full_fetch.FailClosed.test_stale_driver_history_cannot_release_a_truck"],
             {"days": S.VEHICLE_WAIT_LOOKBACK_DAYS}),
        rule("qs-plate", "qingshui", "群消息写真实车牌",
             "拍照识别（园区装货时拍照，系统自动认出，最准）→ " + " → ".join(S.PLATE_SOURCES[1:]) + "，依次取。", special,
             "拍照识别的车牌最准。没有识别时，依次用这位司机的固定车牌、他近 %d 天最常用的车牌、本车方数最大那张单上的车牌。" % history,
             ["test_policy_catalog.RealPlate.test_four_levels_in_order"], {"sources": list(S.PLATE_SOURCES), "historyDays": history}),
        rule("qs-repost", "qingshui", "发后改车牌，补发一次", "每张 CP 只补一次。", special,
             "群消息里写了在途车牌，车牌变了消息就过时。",
             ["test_baseline.Baseline.test_plate_change_reposts_once_wuhu_only",
              "test_mixed_orders.MixedOrders.test_plate_change_on_a_fully_sent_truck_still_reposts_once"]),
        rule("qs-mixed", "qingshui", "新旧混在一车，先拦下",
             "发过的 CP 又混进新单时，定时推送也不发，核对后人工发。", special,
             "可能是同一车货的后半车，也可能是同一司机的下一趟，程序分不清，发错会把旧单再发一遍。",
             ["test_mixed_orders.MixedOrders.test_new_orders_mixed_with_sent_ones_are_held",
              "test_mixed_orders.MixedOrders.test_scheduled_push_holds_and_reports_it"]),
        # ---- 恒安 ----
        rule("hg-gate", "hengan", "%s 前一律等待" % gate, "等当天加单完成。", "三个基地", "当天中午前还会陆续加单，提前发会缺单。",
             ["test_baseline.Baseline.test_hengan_gates", "test_verdicts.Hengan.test_gate_times"], {"gate": gate}, card=False),
        rule("hg-departed", "hengan", "有实际发车时间才发", "已装车、已到位都不算。", "三个基地", "只发已经离场的车。",
             ["test_baseline.Baseline.test_hengan_gates", "test_verdicts.Hengan.test_gate_times"], card=False),
        rule("hg-late", "hengan", "%s 补查一次" % late, "仍无司机且未发车的，当日不发。", "三个基地",
             "给下午才发车的车一次补发机会；到晚上车还没进场，就是第二天的事了。",
             ["test_verdicts.Hengan.test_gate_times"], {"cutoff": late}, card=False),
        rule("hg-manual", "hengan", "晚发车要人工发", "%s 后才发车的，自动推送不会再发。" % late, "三个基地",
             "一天只推两次，次日不自动补发。", ["test_verdicts.Hengan.test_late_departure_needs_a_person"], card=False),
        rule("hg-push", "hengan", "一天推两次",
             "随机延后 0～%d 分钟，时间最晚填 %s。" % (jitter, H.PUSH_LATEST), "自动任务", "再晚可能跨过零点，当天那次就漏了。",
             ["test_policy_catalog.PushTimes.test_two_times_and_never_past_midnight"],
             {"perDay": H.PUSH_TIMES_PER_DAY, "latest": H.PUSH_LATEST, "jitterMinutes": jitter}, card=False),
        rule("hg-trip", "hengan", "一天一车算一趟", "同基地、同车牌、同计划装车日，前一天计划和当天加单合并。", "三个基地",
             "加单和原计划是同一车货。", ["test_baseline.Baseline.test_same_as_v379_hengan"]),
        rule("hg-real", "hengan", "数量依据：先用实装量",
             "下单先有开单量，装车后订单员回填实装量；全回填标「全部实装」、部分回填标「部分实装」、没回填标「暂用开单」。", "三个基地",
             "群消息和 Excel 优先按订单员回填的实装量报数，没回填时先用开单量。", ["test_baseline.Baseline.test_hengan_actual_loaded_volume"]),
        rule("hg-carrier", "hengan", "只看本公司承运", "多取前 %d 天；其他承运商和已取消的单不进来。" % H.LOOKBACK_DAYS, "三个基地",
             "防止混入别家的单。", ["test_baseline.Baseline.test_hengan_gates"], {"lookbackDays": H.LOOKBACK_DAYS}),
    ]
