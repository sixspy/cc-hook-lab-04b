"""失败测甲（东边）：升级后重试仍按超时退避则红。

骨签：升级后重试必须按新码。
"""
import os, tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ['数据目录'] = _tmp
os.environ['夹具目录'] = str(Path(__file__).resolve().parents[2] / 'fixtures')

from app import seed
from app.services import 入队, 投递, 签名目录, 夹具


def setup_module():
    seed.初始化库()


def _造死信():
    体 = 夹具.读取('原因升级样例')
    ev = 入队.建事件(dict(体['事件']))
    eid = ev['事件号']
    末 = None
    for _ in range(6):
        末 = 投递.投递一次(eid, 强制失败=True)
        if 末.get('事件状态') == '死信':
            break
    assert 末 and 末.get('事件状态') == '死信'
    return eid, 体['升级']


def test_甲_升级后重试按新码而非旧码退避():
    from app.services import 原因码, 重试

    eid, 升级 = _造死信()
    原码 = 升级['原原因码']
    新码 = '拒签'

    升前 = 原因码.一条(eid)
    assert 升前['原因码'] == 原码
    assert 升前['码代'] == 1
    # 未升级时，旧码调度就是超时退避，且未到期不可重试
    旧调度 = 重试.调度一条(eid)
    assert 旧调度['原因码'] == 原码
    assert 旧调度['重试策略'] == '指数退避'
    assert 旧调度['允许重试'] is False

    结果 = 原因码.升级(eid, 新码, 期望码代=1)
    assert 结果['原因码'] == 新码
    assert 结果['码代'] == 2

    # 死信列表必须带当前码与重试策略
    行 = next(r for r in 签名目录.死信列表() if r['事件号'] == eid)
    assert 行['原因码'] == 新码
    assert 行['码代'] == 2
    assert 行['重试策略'] == '改签重试'
    assert '原因已升级' in 行['页面文案']
    assert '仍按旧码' not in 行['页面文案']

    # 调度列里要能读到升级后的码，且不得再按超时退避
    列 = next(r for r in 重试.调度列() if r['事件号'] == eid)
    assert 列['原因码'] == 新码
    assert 列['码代'] == 2
    assert 列['调度口径'] == '按新码'
    assert 列['重试策略'] != '指数退避'
    assert '超时' not in 列['调度']
    assert 列['允许重试'] is True

    调度 = 重试.调度一条(eid)
    assert 调度['原因码'] == 新码
    assert 调度['重试策略'] == '改签重试'
    assert '超时' not in 调度['调度']
    assert '原因已升级' in 调度['页面文案']

    # 跨表核对：死信列表与调度列的码代/原因码必须一致
    核对 = 重试.核对码代与调度()
    assert 核对['对齐'] is True, 核对
    assert not any(x['事件号'] == eid for x in 核对['错位'])


def test_甲_升级后真实重投按新码且落痕():
    from app.services import 原因码, 死信

    eid, 升级 = _造死信()
    原因码.升级(eid, '拒签', 期望码代=1)

    果 = 死信.重投(eid)
    assert 果['重投原因码'] == '拒签'
    assert 果['码代'] == 2
    assert 果['重试策略'] == '改签重试'

    from app.db import 连接
    conn = 连接()
    try:
        痕 = conn.execute(
            "SELECT 详情 FROM 操作留痕 WHERE 事件号=? AND 操作='死信重投' ORDER BY 编号 DESC LIMIT 1",
            (eid,),
        ).fetchone()
    finally:
        conn.close()
    assert '拒签' in 痕['详情']
    assert '超时' not in 痕['详情']


def test_甲_升级后重投再耗尽仍回调度列且按新码():
    from app.services import 原因码, 死信, 签名目录, 重试

    # 用 .fail 类型，重投时无需强制失败也会再次耗尽
    ev = 入队.建事件({'事件类型': 'signature.reject.fail', '端点键': 'ep-billing', '载荷摘要': 'sig=bad'})
    eid = ev['事件号']
    for _ in range(6):
        末 = 投递.投递一次(eid, 强制失败=True)
        if 末.get('事件状态') == '死信':
            break
    assert 末.get('事件状态') == '死信'

    原因码.升级(eid, '拒签', 期望码代=1)
    死信.重投(eid)  # .fail 再次失败，重新耗尽

    行 = next(r for r in 签名目录.死信列表() if r['事件号'] == eid)
    assert 行['状态'] == '待处置'
    assert 行['原因码'] == '拒签'
    assert 行['码代'] == 2
    列 = next(r for r in 重试.调度列() if r['事件号'] == eid)
    assert 列['原因码'] == '拒签' and 列['码代'] == 2
    assert 重试.核对码代与调度()['对齐'] is True
