"""争用失败测（南边）：两名值班同时升级同一死信，码代互相覆盖则红。"""
import os, tempfile
import threading
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ['数据目录'] = _tmp
os.environ['夹具目录'] = str(Path(__file__).resolve().parents[2] / 'fixtures')

from app import seed
from app.db import 连接
from app.services import 入队, 投递, 夹具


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


def test_丙_两人同时升级同一死信只准一胜且码代不互覆():
    from app.services import 原因码, 签名目录, 重试

    eid = _造死信()
    基线 = 原因码.一条(eid)['码代']
    assert 基线 == 1

    栅栏 = threading.Barrier(2)
    出 = []

    def 升():
        栅栏.wait()
        try:
            r = 原因码.升级(eid, '拒签', 期望码代=基线)
            出.append(('胜', r))
        except ValueError as e:
            出.append(('拒', str(e)))

    线 = [threading.Thread(target=升) for _ in range(2)]
    for t in 线:
        t.start()
    for t in 线:
        t.join()

    胜 = [x for x in 出 if x[0] == '胜']
    拒 = [x for x in 出 if x[0] == '拒']
    assert len(胜) == 1, 出
    assert len(拒) == 1, 出
    assert '码代' in 拒[0][1]

    现 = 原因码.一条(eid)
    assert 现['原因码'] == '拒签'
    assert 现['码代'] == 基线 + 1

    # 只产生一份历史快照，没有互相覆盖出的第二份
    conn = 连接()
    try:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM 原因码归档 WHERE 事件号=?", (eid,)
        ).fetchone()['c']
    finally:
        conn.close()
    assert n == 1

    # 跨表：死信列表、调度列的码代都与现行轨一致
    行 = next(r for r in 签名目录.死信列表() if r['事件号'] == eid)
    assert 行['原因码'] == '拒签' and 行['码代'] == 基线 + 1
    列 = next(r for r in 重试.调度列() if r['事件号'] == eid)
    assert 列['原因码'] == '拒签' and 列['码代'] == 基线 + 1
    assert 重试.核对码代与调度()['对齐'] is True
