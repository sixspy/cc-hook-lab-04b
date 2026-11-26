from __future__ import annotations
from app.db import 连接
from app.services import 投递, 签名目录, 原因码


def _策略行(conn, 事件号: str) -> dict:
    原因码.确保现行(conn)
    cur = conn.execute("SELECT * FROM 原因码现行 WHERE 事件号=?", (事件号,)).fetchone()
    dl = conn.execute("SELECT * FROM 死信 WHERE 事件号=?", (事件号,)).fetchone()
    d = dict(cur) if cur else {"原因码": 原因码.默认原因码, "码代": 0, "重试策略": "", "页面文案": ""}
    调度, 允许 = 原因码.调度描述(d["原因码"], int(d["码代"]))
    return {
        "事件号": 事件号,
        "死信号": dl["死信号"] if dl else "",
        "死信状态": dl["状态"] if dl else "",
        "原因码": d["原因码"],
        "码代": int(d["码代"]),
        "重试策略": d["重试策略"] or 原因码.策略(d["原因码"]),
        "调度口径": "按新码" if int(d["码代"]) > 1 else "按现行码",
        "调度": 调度,
        "允许重试": 允许,
        "页面文案": d["页面文案"],
    }


def 调度列() -> list:
    """重试调度列：只读原因码现行轨，升级后立即改看新码。"""
    conn = 连接()
    try:
        原因码.确保现行(conn)
        conn.commit()
        ids = [r["事件号"] for r in conn.execute(
            "SELECT 事件号 FROM 死信 WHERE 状态='待处置' ORDER BY 入匣时"
        ).fetchall()]
        return [_策略行(conn, eid) for eid in ids]
    finally:
        conn.close()


def 调度一条(事件号: str) -> dict:
    conn = 连接()
    try:
        row = _策略行(conn, 事件号)
        conn.commit()
        return row
    finally:
        conn.close()


def 核对码代与调度() -> dict:
    """跨表核对：死信列表、事件详情、调度列必须读到同一现行码代。"""
    from app.services import 签名目录 as 目录

    列 = {r["事件号"]: r for r in 调度列()}
    错位 = []
    for 行 in 目录.死信列表():
        eid = 行["事件号"]
        if eid not in 列:
            continue
        列行 = 列[eid]
        if (int(行.get("码代") or 0) != 列行["码代"]
                or 行.get("原因码") != 列行["原因码"]
                or 行.get("重试策略") != 列行["重试策略"]):
            错位.append({
                "事件号": eid,
                "死信列表": {"原因码": 行.get("原因码"), "码代": 行.get("码代"), "重试策略": 行.get("重试策略")},
                "调度列": {"原因码": 列行["原因码"], "码代": 列行["码代"], "重试策略": 列行["重试策略"]},
            })
        else:
            详情 = 目录.事件一条(eid)
            d = (详情 or {}).get("原因码") or {}
            if (d.get("原因码") != 列行["原因码"] or int(d.get("码代") or 0) != 列行["码代"]):
                错位.append({
                    "事件号": eid,
                    "事件详情": {"原因码": d.get("原因码"), "码代": d.get("码代")},
                    "调度列": {"原因码": 列行["原因码"], "码代": 列行["码代"]},
                })
    return {"对齐": not 错位, "错位": 错位, "条数": len(列)}


def 批量重试待投(限制: int = 20) -> dict:
    conn = 连接()
    try:
        rows = conn.execute(
            "SELECT 事件号 FROM 事件 WHERE 状态 IN ('待投','投递中') ORDER BY 入队时 LIMIT ?",
            (限制,),
        ).fetchall()
    finally:
        conn.close()
    outs = []
    for r in rows:
        try:
            outs.append(投递.投递一次(r["事件号"]))
        except ValueError as e:
            outs.append({"事件号": r["事件号"], "错误": str(e)})
    return {"条数": len(outs), "结果": outs, "签名规": 签名目录.签名规()}
