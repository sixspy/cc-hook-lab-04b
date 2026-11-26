"""死信原因码：现行轨 + 只读归档快照。

工程形态（升码之时择定）：
- 现行轨 `原因码现行` 是唯一可写口，码代随每次升级 +1。
- 旧码在升级当刻收成 `原因码归档` 不可变快照（SQLite 触发器拒绝改/删），
  只读、不参与现行计数，也不得被回刷成现行。
- 重试调度、死信列表、事件详情一律读现行轨；归档只用于对账影子。
"""
from __future__ import annotations

from collections import Counter

from app.db import 连接
from app.services.时间 import 此刻

策略表 = {"超时": "指数退避", "拒签": "改签重试"}
默认原因码 = "超时"


def 推断原因码(末次原因: str) -> str:
    """把历史死信的自由文本末次原因归到码表；默认按投递超时。"""
    s = str(末次原因 or "")
    if "拒签" in s:
        return "拒签"
    return 默认原因码


def 策略(原因码: str) -> str:
    return 策略表.get(str(原因码), "常规重试")


def 文案(原因码: str, 码代: int, 旧码: str = "") -> str:
    if int(码代) > 1:
        旧 = 旧码 or "旧码"
        return f"原因已升级：{旧}→{原因码}，重试按{原因码}"
    return f"仍按旧码：{原因码}"


def 调度描述(原因码: str, 码代: int) -> tuple[str, bool]:
    """返回 (调度说明, 是否允许重试)。新码决定策略，旧码不再参与退避。"""
    if 原因码 == "拒签":
        return (f"按拒签改签重试，立即可重试（码代{码代}）", True)
    if 原因码 == "超时":
        return (f"按超时指数退避，退避未到期（码代{码代}）", False)
    return (f"按{原因码}常规重试（码代{码代}）", False)


def 确保现行(conn) -> None:
    """为尚未入现行轨的死信补一条码代 1 的现行记录。不提交，由调用方决定。"""
    rows = conn.execute("SELECT 事件号, 末次原因 FROM 死信").fetchall()
    t = 此刻()
    for r in rows:
        if conn.execute("SELECT 1 FROM 原因码现行 WHERE 事件号=?", (r["事件号"],)).fetchone():
            continue
        码 = 推断原因码(r["末次原因"])
        conn.execute(
            "INSERT OR IGNORE INTO 原因码现行(事件号,原因码,码代,重试策略,页面文案,更新时) VALUES (?,?,?,?,?,?)",
            (r["事件号"], 码, 1, 策略(码), 文案(码, 1), t),
        )


def _行(conn, 事件号: str) -> dict | None:
    r = conn.execute("SELECT * FROM 原因码现行 WHERE 事件号=?", (事件号,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["是否现行"] = True
    d["已升级"] = int(d["码代"]) > 1
    return d


def 一条(事件号: str) -> dict | None:
    conn = 连接()
    try:
        dl = conn.execute("SELECT 1 FROM 死信 WHERE 事件号=?", (事件号,)).fetchone()
        if not dl:
            return None
        确保现行(conn)
        conn.commit()
        return _行(conn, 事件号)
    finally:
        conn.close()


def 升级(事件号: str, 新原因码: str, 期望码代: int | None = None, 操作人: str = "值班") -> dict:
    """原因码升级的唯一写入口。

    以 BEGIN IMMEDIATE 串行化写事务，并以 `期望码代` 做比较交换：
    两名值班同时点升级，只有一人的码代吻合能写，另一人拿到 ValueError。
    升级当刻把旧码收成不可变归档快照，并拒绝回刷成任何历史旧码。
    """
    新码 = str(新原因码 or "").strip()
    if not 新码:
        raise ValueError("目标原因码不能为空")
    if 期望码代 is None:
        raise ValueError("升级须携带码代，拒绝无码代写入")
    conn = 连接()
    try:
        conn.execute("BEGIN IMMEDIATE")
        dl = conn.execute("SELECT * FROM 死信 WHERE 事件号=?", (事件号,)).fetchone()
        if not dl:
            raise ValueError("不在死信匣")
        if dl["状态"] != "待处置":
            raise ValueError("死信已处置")
        确保现行(conn)
        cur = conn.execute("SELECT * FROM 原因码现行 WHERE 事件号=?", (事件号,)).fetchone()
        if cur is None:
            raise ValueError("现行原因码缺失")
        现行码代 = int(cur["码代"])
        if 现行码代 != int(期望码代):
            raise ValueError(f"码代已变：期望{期望码代}，现行{现行码代}，拒绝覆盖")
        旧码 = cur["原因码"]
        if 新码 == 旧码:
            raise ValueError("原因码未变")
        if conn.execute("SELECT 1 FROM 原因码归档 WHERE 事件号=? AND 原因码=?", (事件号, 新码)).fetchone():
            raise ValueError(f"拒回刷成旧码：{新码}")
        新代 = 现行码代 + 1
        t = 此刻()
        改 = conn.execute(
            "UPDATE 原因码现行 SET 原因码=?,码代=?,重试策略=?,页面文案=?,更新时=? WHERE 事件号=? AND 码代=?",
            (新码, 新代, 策略(新码), 文案(新码, 新代, 旧码), t, 事件号, 期望码代),
        )
        if 改.rowcount != 1:
            raise ValueError("码代已变，拒绝覆盖")
        conn.execute(
            "INSERT INTO 原因码归档(事件号,原因码,码代,重试策略,归档时,是否现行) VALUES (?,?,?,?,?,0)",
            (事件号, 旧码, 现行码代, cur["重试策略"], t),
        )
        conn.execute(
            "INSERT INTO 操作留痕(时刻,操作,事件号,详情) VALUES (?,?,?,?)",
            (t, "原因升级", 事件号, f"{操作人}：{旧码}→{新码}，码代{现行码代}→{新代}"),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return 一条(事件号)


def 对账() -> dict:
    """原因码对账：现行只数现行轨，归档旧码只作影子，绝不并入现行。"""
    conn = 连接()
    try:
        确保现行(conn)
        conn.commit()
        现 = [dict(r) for r in conn.execute("SELECT * FROM 原因码现行 ORDER BY 事件号").fetchall()]
        影 = [dict(r) for r in conn.execute("SELECT * FROM 原因码归档 ORDER BY 编号").fetchall()]
    finally:
        conn.close()

    当代 = {r["事件号"]: int(r["码代"]) for r in 现}
    现行明细 = []
    for r in 现:
        代 = int(r["码代"])
        现行明细.append({
            "事件号": r["事件号"],
            "原因码": r["原因码"],
            "码代": 代,
            "重试策略": r["重试策略"],
            "是否现行": True,
            "已升级": 代 > 1,
        })

    影子明细 = []
    异常 = 0
    for r in 影:
        cur = 当代.get(r["事件号"])
        代 = int(r["码代"])
        归类 = "异常影子" if (cur is None or 代 >= cur) else "历史快照"
        if 归类 == "异常影子":
            异常 += 1
        影子明细.append({
            "事件号": r["事件号"],
            "原因码": r["原因码"],
            "码代": 代,
            "重试策略": r["重试策略"],
            "是否现行": False,
            "已升级": False,
            "归类": 归类,
        })

    已升级 = sum(1 for r in 现行明细 if r["已升级"])
    旧码影子 = sum(1 for r in 影子明细 if r["归类"] == "历史快照")
    计数 = Counter(r["原因码"] for r in 现行明细 if r["是否现行"])
    是否对齐 = 异常 == 0
    说明 = "现行轨与只读归档口径对齐" if 是否对齐 else f"归档出现{异常}条异常影子，不得并入现行"
    return {
        "已升级": 已升级,
        "旧码影子": 旧码影子,
        "异常影子": 异常,
        "现行条数": len(现行明细),
        "影子条数": len(影子明细),
        "原因现行计数": dict(计数),
        "是否对齐": 是否对齐,
        "说明": 说明,
        "现行明细": 现行明细,
        "影子明细": 影子明细,
    }
