# -*- coding: utf-8 -*-
"""对照测试的输入。人名、车牌、电话、单号都是虚构的，方数沿用说明书里确认过的例子。

时间固定在 2030-01-10。order() 生成安得接口的原始记录，hg_order() 生成恒安接口的原始记录。
"""
import copy

NOW = "2030-01-10 10:00:00"
GROUPS = {"恒安测试": "chat-hengan", "无锡测试": "chat-wuxi", "芜湖合肥测试": "chat-wuhu", "武汉测试": "chat-wuhan", "敏思达测试": "chat-konka"}

WUHU_QS, WUHU, HEFEI, WUXI, WUHAN, FOSHAN = (
    "芜湖清水基干中心", "芜湖基干中心", "合肥基干中心", "无锡基干中心", "武汉基干中心", "佛山基干中心")

YICHUN = "中国江西省宜春市高安市祥符镇320国道与S44昌栗高速出口交叉南43米(光电产业园)西门"
YICHUN_CN = "江西省宜春市高安市****"
GUIYANG_AD = "贵州省贵阳市观山湖区金华镇三铺村收费站旁美安物流园"
XIAOGAN = "湖北省孝感市孝南区恒安大道与孝德路交叉口"
WEIFANG = "中国山东省潍坊市潍城区于河街道北宫街殷大路美的物流园"
WEIFANG_CH = "山东省潍坊市潍城区东风西街10806号传化物流园二期大件仓"
DEZHOU = "山东省德州市齐河县齐河盖世西门锦兴库"
JINAN_CN = "山东省济南市齐河纬二路以南名嘉东路以东"
KITCHEN, AIRCON, WASHER, FRIDGE = "厨房和热水事业部", "家用空调事业部", "洗衣机事业部", "冰箱事业部"
FIN, CAINIAO = "安得正品-财务", "W-电商菜鸟大电正品-成品"


def order(cp, site, plate, driver, items, status="40", sent="2030-01-10 08:00:00", ocr=None,
          created="2030-01-09 09:00:00", arrival="", gross=9000, wh="一号仓"):
    """items: [(事业部, 收货客户, 地址, 方数, 台数)]"""
    return {
        "id": cp, "dispatchNo": cp, "siteName": site, "siteCode": "S-" + site, "vehicleCard": plate,
        "ocrVehicleCard": plate if ocr is None else ocr, "driver": driver, "driverContactWay": "电话-" + driver,
        "loadedEa": sum(i[4] for i in items), "loadedVolume": round(sum(i[3] for i in items), 4),
        "totalGrossWeight": gross, "receiverDetailAddr": items[0][2], "receiverCityName": "",
        "dispatchTime": sent, "finalDispatchTime": sent, "createTime": created, "arrivalTime": arrival,
        "dispatchStatus": status, "whNames": wh,
        "_items": [{"itemClassName": c, "upperReceiverName": r, "receiverDetailAddr": a, "loadedVolume": v,
                    "actQty": q, "whName": w} for (c, r, a, v, q), w in zip(items, wh.split(",") * len(items))],
    }


def annto_orders():
    return [
        # 芜湖清水：同司机三张 CP，装货真实车牌一致，订单当前车牌各不相同 -> 合并成一条
        order("CP0001", WUHU_QS, "鲁Q00002", "测试甲", [(KITCHEN, FIN, YICHUN, 57.6839, 300), (AIRCON, FIN, YICHUN, 154.2098, 700)], ocr="皖N00001", sent="2030-01-10 01:25:00", wh="厨热基地仓,家用基地仓"),
        order("CP0002", WUHU_QS, "皖N00001", "测试甲", [(AIRCON, FIN, YICHUN, 73.5294, 400)], ocr="皖N00001", sent="2030-01-10 07:09:00", wh="家用基地仓"),
        order("CP0003", WUHU_QS, "苏A00003", "测试甲", [(KITCHEN, CAINIAO, YICHUN_CN, 6.5198, 40)], ocr="皖N00001", sent="2030-01-10 07:10:00", wh="厨热基地仓"),
        # 芜湖清水：同司机还有一张待到车 -> 整批扣留
        order("CP0011", WUHU_QS, "皖N00011", "测试乙", [(KITCHEN, FIN, GUIYANG_AD, 119.3165, 500)]),
        order("CP0012", WUHU_QS, "皖N00012", "测试乙", [(KITCHEN, FIN, GUIYANG_AD, 200.0, 800)], status="10", sent=""),
        # 芜湖（非清水）：恒安外部业务按收货仓库名分行，不出现「其他」
        order("CP0021", WUHU, "鲁V00021", "测试丙", [("日用品", "孝感RDC", XIAOGAN, 157.208, 2000), ("日用品", "孝感电商仓", XIAOGAN, 60.484, 800)]),
        # 合肥：冰洗混装，传化与美的物流园都归潍坊中心仓；同车两张 CP
        order("CP0031", HEFEI, "鲁B00031", "测试丁", [(WASHER, FIN, WEIFANG, 84.2807, 150), (FRIDGE, FIN, WEIFANG, 60.9771, 120)], wh="洗衣机仓,冰箱仓"),
        order("CP0032", HEFEI, "鲁B00031", "测试丁", [(FRIDGE, "某商业集团", WEIFANG_CH, 57.1807, 76)], sent="2030-01-10 08:04:00", wh="冰箱仓"),
        # 合肥：同车另一张待装车 -> 扣留
        order("CP0041", HEFEI, "鲁B00041", "测试戊", [(WASHER, FIN, WEIFANG, 100.0, 200)]),
        order("CP0042", HEFEI, "鲁B00041", "测试戊", [(WASHER, FIN, WEIFANG, 50.0, 100)], status="20", sent=""),
        # 佛山：只入 Excel
        order("CP0051", FOSHAN, "粤A00051", "测试己", [(AIRCON, FIN, "广西壮族自治区南宁市平安现代工业产业园", 135.992, 300)]),
        # 无锡：上一趟已抵达，新一趟单独成行；上一趟确认日期不在范围内
        order("CP0061", WUXI, "苏B00061", "测试庚", [(WASHER, FIN, WEIFANG, 90.0, 180)], status="50", sent="2030-01-06 08:00:00", created="2030-01-05 08:00:00", arrival="2030-01-07 09:00:00"),
        order("CP0062", WUXI, "苏B00061", "测试庚", [(WASHER, FIN, WEIFANG, 188.0898, 380)], sent="2030-01-09 20:00:00"),
        # 芜湖：德州京东小件 + 济南菜鸟
        order("CP0071", WUHU, "鲁P00071", "测试辛", [(AIRCON, FIN, DEZHOU, 150.5262, 600), (KITCHEN, "天猫正品-财务", JINAN_CN, 19.9973, 70)], wh="家用基地仓,厨热基地仓"),
        # 同一车牌换了司机 -> 拆成两趟
        order("CP0081", HEFEI, "鲁D00081", "测试壬", [(FRIDGE, FIN, WEIFANG, 70.0, 140)], sent="2030-01-09 06:00:00", created="2030-01-08 09:00:00"),
        order("CP0082", HEFEI, "鲁D00081", "测试癸", [(FRIDGE, FIN, WEIFANG, 80.0, 160)], sent="2030-01-10 06:00:00"),
        # 只有整车还没发车的单
        order("CP0091", HEFEI, "鲁D00091", "测试子", [(FRIDGE, FIN, WEIFANG, 66.0, 130)], status="10", sent=""),
    ]


def set_order(orders, cp, **kw):
    for o in orders:
        if o["dispatchNo"] == cp:
            o.update(kw)


# 每一步：(名称, 对订单的改动, 距上一步的小时数)
def step_ready(orders):
    """待到车/待装车的两张单装完发车。"""
    set_order(orders, "CP0012", dispatchStatus="40", dispatchTime="2030-01-10 13:00:00", finalDispatchTime="2030-01-10 13:00:00")
    set_order(orders, "CP0042", dispatchStatus="40", dispatchTime="2030-01-10 13:10:00", finalDispatchTime="2030-01-10 13:10:00")


def step_plate(orders):
    """已发过的单改车牌：芜湖清水允许补发一次，合肥不补发。"""
    set_order(orders, "CP0001", vehicleCard="皖N00001")
    set_order(orders, "CP0031", vehicleCard="鲁B99999")


def step_plate_again(orders):
    set_order(orders, "CP0001", vehicleCard="鲁Q00009")


def step_new_cp(orders):
    """已发过的车又加了一张新单。"""
    orders.append(order("CP0063", WUXI, "苏B00061", "测试庚", [(WASHER, FIN, WEIFANG, 20.5, 40)], sent="2030-01-10 19:00:00", created="2030-01-10 18:00:00"))


def step_none(orders):
    pass


ANNTO_STEPS = [("首轮推送", step_none, 0), ("无变化再推", step_none, 2), ("扣留的单已装车", step_ready, 2),
               ("改车牌", step_plate, 2), ("再次改车牌", step_plate_again, 2), ("同车新增一单", step_new_cp, 2)]

# 仓库简称：(地址, 收货客户, 服务平台, 品类)。覆盖规则表之外的分支，规则表本身由运行器逐条展开
DEST_CASES = [
    (WEIFANG_CH, [], HEFEI, "洗衣机"), (WEIFANG_CH, [], WUHU, "厨热"), (WEIFANG, [], HEFEI, "冰箱"),
    (XIAOGAN, ["孝感RDC"], WUHU, "其他"), (XIAOGAN, ["孝感RDC", "孝感电商仓"], WUHU, "其他"),
    (XIAOGAN, ["孝感电商仓"], WUHU, "空调"), (XIAOGAN, [], WUHU, ""),
    ("安徽省合肥市肥西县安得物流园", ["美的合肥基地京东正品-财务"], HEFEI, "洗衣机"),
    ("安徽省合肥市肥西县安得物流园", [FIN], HEFEI, "洗衣机"),
    ("贵州省贵阳市观山湖区美安物流园", [CAINIAO], WUHU, "厨热"),
    ("云南省昆明市官渡区空港2号路京东亚洲一号项目部", [CAINIAO], WUHU, "厨热"),
    ("云南省昆明市官渡区空港2号路京东亚洲一号项目部", [CAINIAO], HEFEI, "冰箱"),
    (DEZHOU, [FIN], WUHU, "空调"), (DEZHOU, [FIN], HEFEI, "冰箱"),
    ("河南省郑州市某路1号", [], WUXI, "空调"), ("河南省郑州市某路1号京东仓", [], WUXI, "空调"),
    ("河南省郑州市某路1号", ["某家电商场"], WUXI, "空调"), ("河南省郑州市某路1号", ["某电子商务有限公司"], WUXI, "空调"),
    ("湖北省仙桃市某路", [], WUXI, "冰箱"), ("北京市大兴区某路", ["苏宁易购"], WUXI, "冰箱"), ("", [], WUXI, "冰箱"),
    ("没有城市的地址", [], WUXI, "冰箱"),
]


def hg_order(no, plate, driver, customers, qty, vol, gross, dep="", loading="", assign="2030-01-09 16:30:00",
             pickup="2030-01-10", real=None, status=("DISPATCHED", "已派车"), carrier="0063001511", unload=None):
    raw = {
        "id": "ID" + no, "dispatchNo": no, "handleStatus": {"code": status[0], "desc": status[1]},
        "vehiclePlateNo": plate, "driverName": driver, "driverWorkPhone": ("电话-" + driver) if driver else "",
        "createTime": "2030-01-09 16:20:00", "assignTime": assign, "loadingTime": loading, "departureTime": dep,
        "pickupDate": pickup, "totalQuantity": qty, "totalVolume": vol, "totalGrossWeight": gross,
        "customerList": [{"customerName": n, "customerAddress": a, "totalQuantity": q, "totalVolume": v,
                          "totalGrossWeight": g} for n, a, q, v, g in customers],
        "transportCarrierCode": carrier, "destPoint": "目的地",
        "_whs": [{"warehouseName": "一号成品仓", "totalVolume": vol}],
    }
    if real:
        raw.update(actualQuantity=real[0], actualVolume=real[1], actualGrossWeight=real[2])
    if unload:
        raw["dispatchStationInfos"] = [{"platformOperationType": {"code": "UNLOADING"}, "leavingTime": unload}]
    return raw


HF_A, HF_B = "安徽省合肥市瑶海区文忠路与天水路交叉口", "安徽省合肥市瑶海区新站区文忠路与天水路交叉口"


def hengan_orders():
    return {
        "shandong": [
            # 同车两张单合一趟；第一张已回填实装量，按开单占比分摊到两个客户
            hg_order("P0001", "鲁U00001", "测试丑", [("合肥成品仓", HF_A, 1000, 100000, 20000), ("湖里电商成品仓（合肥）", HF_B, 500, 50000, 10000)],
                     1500, 150000, 30000, dep="2030-01-10 09:00:00", real=(1200, 120000, 24000), status=("IN_TRANSIT", "运输中")),
            hg_order("P0002", "鲁U00001", "测试丑", [("合肥成品仓", HF_A, 300, 30000, 5000)], 300, 30000, 5000,
                     dep="2030-01-10 09:05:00", status=("IN_TRANSIT", "运输中")),
            # 其他承运商、已取消：都不能出现
            hg_order("P0003", "鲁U00003", "测试寅", [("合肥成品仓", HF_A, 1, 1000, 1000)], 1, 1000, 1000, dep="2030-01-10 09:00:00", carrier="X999"),
            hg_order("P0004", "鲁U00004", "测试卯", [("合肥成品仓", HF_A, 1, 1000, 1000)], 1, 1000, 1000, status=("CANCELLED", "已取消")),
        ],
        "shangyu": [
            # 已装车未发车：展示但不发
            hg_order("P0011", "鲁U00011", "测试辰", [("上虞成品仓", "浙江省绍兴市上虞区某路", 800, 88000, 9000)], 800, 88000, 9000,
                     loading="2030-01-10 11:00:00", status=("LOADED", "已装车")),
            # 无司机未发车：14 点后等 22 点，22 点后当日不发
            hg_order("P0012", "鲁U00012", "", [("上虞成品仓", "浙江省绍兴市上虞区某路", 700, 77000, 8000)], 700, 77000, 8000),
        ],
        "wuhu": [
            hg_order("P0021", "鲁U00021", "测试巳", [("南京成品淮安仓", "江苏省淮安市某路", 600, 66000.5, 7000)], 600, 66000.5, 7000,
                     dep="2030-01-10 08:00:00", unload="2030-01-10 12:00:00", status=("UNLOADED", "已卸货")),
        ],
    }


def hg_step_added(data):
    """上虞那车发车；山东那趟又补了一张单。"""
    for o in data["shangyu"]:
        if o["dispatchNo"] == "P0011":
            o.update(departureTime="2030-01-10 20:00:00", handleStatus={"code": "IN_TRANSIT", "desc": "运输中"})
    data["shandong"].append(
        hg_order("P0005", "鲁U00001", "测试丑", [("合肥成品仓", HF_A, 50, 5000, 1000)], 50, 5000, 1000,
                 dep="2030-01-10 18:00:00", status=("IN_TRANSIT", "运输中")))


HENGAN_STEPS = [("10点_未到时间", step_none, "2030-01-10 10:30:00"), ("14点批次", step_none, "2030-01-10 14:03:00"),
                ("无变化再推", step_none, "2030-01-10 15:00:00"), ("22点批次", hg_step_added, "2030-01-10 22:03:00")]


def clone(x):
    return copy.deepcopy(x)
