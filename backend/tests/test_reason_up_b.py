"""失败测乙（西边）：原因对账把旧码影子误标成已升级则红。

互证不要把旧码算进现行。
"""
import os, tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ['数据目录'] = _tmp
os.environ['夹具目录'] = str(Path(__file__).resolve().parents[2] / 'fixtures')

from app import seed
from app.db import 连接
from app.services import 入队, 投递, 签名目录, 夹具


def setup_module():
    seed.初始化库()


def _造死信():
    体 = 夹具.读取('原因升级样例')
    ev = 入队.建事件(dict(体['事件']))
    eid = ev['事件号']
    for _ in range(6):
        末 = 投递.投递一次(eid, 强制失败=True)
        if 末.get('事件状态') == '死信':
            break
    assert 末.get('事件状态') == '死信'
    return eid


def test_乙_原因对账不把旧码影子算作现行或已升级():
    from app.services import 原因码, 互证

    eid = _造死信()
    基线 = 原因码.对账()['已升级']

    原因码.升级(eid, '拒签', 期望码代=1)

    # 旧码影子：归档轨里再回放一条更高码代的旧码，模拟双写滞后/回刷
    conn = 连接()
    try:
        conn.execute(
            "INSERT INTO 原因码归档(事件号,原因码,码代,重试策略,归档时,是否现行) VALUES (?,?,?,?,?,0)",
            (eid, '超时', 9, '指数退避', '2026-01-01T00:00:00Z'),
        )
        conn.commit()
    finally:
        conn.close()

    报 = 原因码.对账()

    # 已升级只数现行轨的升级，不把归档旧码影子算进来
    assert 报['已升级'] == 基线 + 1

    现行 = [x for x in 报['现行明细'] if x['事件号'] == eid]
    assert len(现行) == 1
    assert 现行[0]['原因码'] == '拒签'
    assert 现行[0]['码代'] == 2
    assert 现行[0]['是否现行'] is True
    assert 现行[0]['已升级'] is True

    影 = [x for x in 报['影子明细'] if x['事件号'] == eid]
    # 正常历史归档：超时/码代1，非现行、非已升级
    assert any(
        x['原因码'] == '超时' and x['码代'] == 1
        and x['是否现行'] is False and x['已升级'] is False
        for x in 影
    )
    # 回放出来的异常影子：码代9，仍不得算现行/已升级
    异常 = [x for x in 影 if x['码代'] == 9]
    assert len(异常) == 1
    assert 异常[0]['原因码'] == '超时'
    assert 异常[0]['是否现行'] is False
    assert 异常[0]['已升级'] is False
    assert 异常[0]['归类'] == '异常影子'
    assert 报['异常影子'] >= 1
    assert 报['是否对齐'] is False

    # 死信列表的现行码也必须是新码
    行 = next(r for r in 签名目录.死信列表() if r['事件号'] == eid)
    assert 行['原因码'] == '拒签'
    assert 行['码代'] == 2

    # 互证全文带上原因对账，且现行计数只来自现行轨
    互 = 互证.跑一次()
    assert 互['原因已升级'] == 报['已升级']
    assert 互['旧码影子'] == 报['旧码影子']
    assert 互['原因对齐'] == 报['是否对齐']
    assert 互['原因现行计数'].get('拒签', 0) >= 1
