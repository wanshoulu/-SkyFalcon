"""M3 边云闭环单元测试：OTA 管理 / 边缘应用 / journal / 闭环语义。

覆盖（设计：docs/02-tech-design/m3-edge-cloud-loop.md §3/§4）：
- OtaManager：难例计数触发、基线语义（deployed 基线，非网格[0]）、
  防抖（无增益消费批次）、版本单调、持久化恢复、ack 记账；
- OtaApplier：参数域校验、版本门槛、持久化 + 启动恢复、回执语义；
- EdgeJournal：record/drain/环形上限、断网→恢复语义。

闭环 e2e（进程级，跑真实 MQTT + 双暗窗场景）在 tests/test_e2e_m3.py。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cloud.ota_manager import CANDIDATE_GRID, OtaManager  # noqa: E402
from edge.journal import JOURNAL_MAX_ENTRIES, EdgeJournal  # noqa: E402
from edge.ota import OtaApplier  # noqa: E402

# ---------- helpers ---------------------------------------------------------


def _mk_ota(tmp_path, **kw):
    # data_prefix 默认给假值（寻优启用路径）；禁用路径显式传 None
    defaults = dict(data_prefix="fake_prefix", hard_min=3, state_path=None)
    defaults.update(kw)
    return OtaManager(**defaults)


def _fake_prefix(tmp_path, recall_by_sigma: dict[float, float]) -> str:
    """构造一个假 data_prefix：meta + truth + 一个 chunk。

    evaluate_params_on_scenario 真读文件——这里不做 IO mock，改用
    monkeypatch 替换 evaluate 函数（见各测试）。
    """
    return str(tmp_path / "fake_scenario")


@pytest.fixture()
def fake_eval(monkeypatch):
    """把 evaluate_params_on_scenario 换成可编程假实现。

    用法：fake_eval[(3.0, 4, 0.0)] = {...}
    （键 = (sigma, min_area_px, min_confirm_speed_px)）
    未配置的参数集 → 默认 {recall: 0.0, false_tracks: 0.0}。
    """
    table: dict[tuple, dict] = {}

    def fake(data_prefix: str, params: dict, stride: int = 1) -> dict:
        key = (round(float(params["detect_sigma"]), 2),
               int(params["min_area_px"]),
               round(float(params.get("min_confirm_speed_px", 0.0)), 2))
        return dict(table.get(key, {"recall": 0.0, "false_tracks": 0.0}))

    monkeypatch.setattr("cloud.ota_manager.evaluate_params_on_scenario", fake)
    return table


@pytest.fixture()
def dim_eval(fake_eval):
    """默认表：3.0 基线 0.5，2.2 → 0.9（+40pp），1.8 → 0.9（并列）。

    与 data/probe_e2e_m3.py 实测方向一致（k=2.2/1.8 显著优于 3.0）。
    """
    fake_eval[(3.0, 4, 0.0)] = {"recall": 0.5, "false_tracks": 0.0}
    fake_eval[(3.0, 4, 0.8)] = {"recall": 0.5, "false_tracks": 0.0}
    fake_eval[(2.6, 4, 0.0)] = {"recall": 0.5, "false_tracks": 0.0}
    fake_eval[(2.2, 4, 0.0)] = {"recall": 0.9, "false_tracks": 0.0}
    fake_eval[(1.8, 4, 0.0)] = {"recall": 0.9, "false_tracks": 0.0}
    return fake_eval


# ---------- OtaManager：难例计数与触发 --------------------------------------


def test_record_hard_and_should_retrain(tmp_path):
    ota = _mk_ota(tmp_path)
    assert ota.hard_count == 0
    assert not ota.should_retrain()
    for _ in range(3):
        ota.record_hard({"trigger": "track-lost"})
    assert ota.should_retrain()


def test_retrain_disabled_returns_none(tmp_path):
    """data_prefix=None（寻优禁用）：retrain 直接 None，难例不消费。"""
    ota = _mk_ota(tmp_path, hard_min=1)
    ota.record_hard({})
    assert ota.retrain() is None
    assert ota.hard_count == 1  # 未消费


# ---------- OtaManager：基线语义 + 防抖 -------------------------------------


def test_retrain_baseline_is_deployed_not_grid0(tmp_path, dim_eval):
    """基线 = deployed（初始网格[0]），候选排除 deployed。

    第一轮：3.0 基线 recall 0.5，2.2 recall 0.9 → 推 2.2（增益 40pp）。
    第二轮：deployed 已是 2.2（基线 recall 0.9），无更优候选 → None。
    若基线错误地用网格[0]，第二轮会重复推 2.2（版本空转）。
    """
    ota = _mk_ota(tmp_path, hard_min=1, min_gain_pp=5.0)
    ota.record_hard({})
    r1 = ota.retrain()
    assert r1 is not None
    assert r1["model_version"] == "m-2"
    assert r1["params"]["detect_sigma"] == 2.2
    # 第二轮：deployed=2.2 是基线；若无增益 → None（防抖）
    ota.record_hard({})
    r2 = ota.retrain()
    assert r2 is None


def test_retrain_consumes_batch_even_without_gain(tmp_path, dim_eval):
    """防抖：无增益也消费难例批次（否则难例堆积反复触发寻优）。"""
    ota = _mk_ota(tmp_path, hard_min=2, min_gain_pp=50.0)
    ota.record_hard({})
    ota.record_hard({})
    r = ota.retrain()
    assert r is None  # 增益 40pp < 50pp 门槛
    assert ota.hard_count == 0  # 已消费
    assert ota.should_retrain() is False
    # 网格扩展的 0.8 候选（3.0+speed gate）默认 0.5 recall 也无增益
    # （dim_eval 未配置 (3.0,4,0.8) → 0.0，仍被消费不触发）


def test_retrain_no_candidate_below_false_track_tolerance(tmp_path, dim_eval):
    """假航迹超容差的候选被排除；全部超容差 → None。"""
    ota = _mk_ota(tmp_path, hard_min=1, false_track_tolerance=0)
    dim_eval[(3.0, 4, 0.0)] = {"recall": 0.5, "false_tracks": 0.0}
    dim_eval[(2.2, 4, 0.0)] = {"recall": 0.9, "false_tracks": 2.0}
    dim_eval[(2.6, 4, 0.0)] = {"recall": 0.5, "false_tracks": 2.0}
    dim_eval[(1.8, 4, 0.0)] = {"recall": 0.9, "false_tracks": 2.0}
    dim_eval[(3.0, 4, 0.8)] = {"recall": 0.5, "false_tracks": 0.0}
    ota.record_hard({})
    r = ota.retrain()
    assert r is None
    assert ota.hard_count == 0


def test_retrain_scenario_unreadable_keeps_batch(tmp_path, fake_eval, monkeypatch):
    """场景不可读（基础设施未就绪）：不消费难例，下轮重试。"""
    ota = _mk_ota(tmp_path, hard_min=1)

    def boom(data_prefix, params, stride=1):
        raise OSError("scenario missing")

    monkeypatch.setattr("cloud.ota_manager.evaluate_params_on_scenario", boom)
    ota.record_hard({})
    assert ota.retrain() is None
    assert ota.hard_count == 1  # 保留


# ---------- OtaManager：版本单调 + 持久化 -----------------------------------


def test_version_monotonic_across_rounds(tmp_path, dim_eval):
    """连续多轮推送：版本号 m-2, m-3, ... 单调递增。"""
    ota = _mk_ota(tmp_path, hard_min=1)
    r1 = ota.retrain()
    assert r1["model_version"] == "m-2"
    # 场景翻新：2.2 也变差 → 云端可再推 1.8（网格内再寻优）
    dim_eval[(1.8, 4, 0.0)] = {"recall": 0.99, "false_tracks": 0.0}
    ota.record_hard({})
    r2 = ota.retrain()
    assert r2["model_version"] == "m-3"
    assert r2["params"]["detect_sigma"] == 1.8


def test_state_persistence_roundtrip(tmp_path, dim_eval):
    """持久化：version/deployed 恢复后版本单调性不回退。"""
    path = tmp_path / "ota_state.json"
    ota1 = _mk_ota(tmp_path, hard_min=1, state_path=path)
    r = ota1.retrain()
    assert r["model_version"] == "m-2"
    ota2 = _mk_ota(tmp_path, hard_min=1, state_path=path)
    assert ota2.version_no == 2
    assert ota2.deployed["detect_sigma"] == 2.2
    # 恢复后再推 → m-3（不是 m-2 重复）
    dim_eval[(1.8, 4, 0.0)] = {"recall": 0.99, "false_tracks": 0.0}
    ota2.record_hard({})
    r2 = ota2.retrain()
    assert r2["model_version"] == "m-3"


def test_state_corrupted_ignored(tmp_path):
    """状态文件损坏：warning + 回默认（不崩）。"""
    path = tmp_path / "ota_state.json"
    path.write_text("{ not json", encoding="utf-8")
    ota = _mk_ota(tmp_path, state_path=path)
    assert ota.version_no == 1


# ---------- OtaManager：ack 记账 + snapshot ---------------------------------


def test_record_ack_ring_and_snapshot(tmp_path):
    ota = _mk_ota(tmp_path, data_prefix=None)
    for i in range(25):
        ota.record_ack({"model_version": f"m-{i + 2}", "applied": True,
                        "from_version": f"m-{i + 1}"})
    snap = ota.snapshot()
    assert len(snap["acks"]) == 20  # 环形
    assert snap["acks"][-1]["model_version"] == "m-26"
    assert snap["version_no"] == "m-1"
    assert snap["enabled"] is False
    assert snap["deployed"] == dict(CANDIDATE_GRID[0])


# ---------- OtaApplier：参数域 / 版本门槛 / 持久化 --------------------------


def test_applier_validate_params_domain():
    assert OtaApplier.validate_params({"detect_sigma": 2.2, "min_area_px": 4})
    assert not OtaApplier.validate_params({"detect_sigma": 0.1})  # 域外
    assert not OtaApplier.validate_params({"detect_sigma": "x"})  # 类型
    assert not OtaApplier.validate_params({"unknown_param": 1})  # 未知键


def test_applier_version_gate_and_persist(tmp_path):
    applied: list[dict] = []
    applier = OtaApplier(state_dir=tmp_path, apply_params=applied.append)
    ack = applier.apply_ota({"model_version": "m-2",
                             "params": {"detect_sigma": 2.2}})
    assert ack == {"model_version": "m-2", "applied": True, "from_version": "m-1"}
    assert applied[-1]["detect_sigma"] == 2.2
    # 旧/重复版本：幂等忽略
    assert applier.apply_ota({"model_version": "m-2",
                              "params": {"detect_sigma": 3.0}}) is None
    # 域外：applied=false 回执，版本【不】前进（契约 v1.4——Trae #3）
    ack = applier.apply_ota({"model_version": "m-3",
                             "params": {"detect_sigma": 0.1}})
    assert ack["applied"] is False
    assert applier.version == "m-2"  # 版本不前进（v1.4 语义）
    assert applied[-1]["detect_sigma"] == 2.2  # 未变
    # 同版本重发（修复参数后）：可再被接受（v1.4 核心收益）
    ack = applier.apply_ota({"model_version": "m-3",
                             "params": {"detect_sigma": 2.6}})
    assert ack["applied"] is True
    assert applied[-1]["detect_sigma"] == 2.6
    # 持久化恢复：新实例带 m-3 + 最后成功生效参数
    applied2: list[dict] = []
    applier2 = OtaApplier(state_dir=tmp_path, apply_params=applied2.append)
    assert applier2.version == "m-3"
    assert applied2  # 启动恢复即应用了上次参数
    assert applier2.startup_ack_data()["model_version"] == "m-3"


def test_applier_reject_does_not_persist(tmp_path):
    """域外拒绝：state 不落盘（磁盘上保持上次成功版本）——v1.4。"""
    applied: list[dict] = []
    applier = OtaApplier(state_dir=tmp_path, apply_params=applied.append)
    applier.apply_ota({"model_version": "m-2",
                       "params": {"detect_sigma": 2.2}})
    with open(tmp_path / "params.json", encoding="utf-8") as fh:
        before = json.load(fh)
    applier.apply_ota({"model_version": "m-3",
                       "params": {"detect_sigma": 99.0}})
    with open(tmp_path / "params.json", encoding="utf-8") as fh:
        after = json.load(fh)
    assert before == after  # 拒收未动盘


def test_applier_startup_ack_skipped_when_never_received(tmp_path):
    applier = OtaApplier(state_dir=tmp_path)
    assert applier.startup_ack_data() is None


# ---------- EdgeJournal：record / drain / 上限 -------------------------------


def test_journal_record_drain_roundtrip(tmp_path):
    j = EdgeJournal(tmp_path)
    published: list[dict] = []

    def ok_publish(topic, env, qos):
        published.append({"topic": topic, "env": env, "qos": qos})
        return True

    def fail_publish(topic, env, qos):
        return False

    j.record({"schema": "sf.v1", "type": "detect", "seq": 1}, "t/1", 1)
    j.record({"schema": "sf.v1", "type": "detect", "seq": 2}, "t/1", 1)
    assert j.pending() == 2
    # 失败：不冲刷
    assert j.drain(fail_publish) == 0
    assert j.pending() == 2
    # 成功：全部冲刷
    assert j.drain(ok_publish) == 2
    assert j.pending() == 0
    assert [p["env"]["seq"] for p in published] == [1, 2]  # 按序


def test_journal_persists_across_instances(tmp_path):
    j1 = EdgeJournal(tmp_path)
    j1.record({"type": "detect", "seq": 7}, "t/1", 1)
    j2 = EdgeJournal(tmp_path)  # 重启：从盘恢复
    assert j2.pending() == 1
    assert j2._buf[0]["env"]["seq"] == 7


def test_journal_ring_buffer_drop_oldest(tmp_path):
    j = EdgeJournal(tmp_path)
    for i in range(JOURNAL_MAX_ENTRIES + 50):
        j.record({"type": "detect", "seq": i}, "t/1", 1)
    assert j.pending() == JOURNAL_MAX_ENTRIES
    assert j._buf[0]["env"]["seq"] == 50  # 最旧被挤掉
    # 落盘内容一致
    j3 = EdgeJournal(tmp_path)
    assert j3.pending() == JOURNAL_MAX_ENTRIES


# ---------- v1.4：云端拒收回退（Trae #3）------------------------------------


def test_manager_reject_rollback_baseline():
    """applied=false 回执 → deployed 基线回退到推送前 + 记异常（v1.4）。

    场景：retrain 乐观更新 deployed=m-2 参数; 边缘拒收 m-2 →
    云端基线必须回到推送前（否则下轮寻优基线是幻影参数）。
    """
    ota = _mk_ota(None, hard_min=1, state_path=None)
    ota.version_no = 1
    ota.deployed = {"detect_sigma": 3.0, "min_area_px": 4}
    # 模拟 retrain 推送成功路径的乐观更新
    ota.version_no = 2
    ota._deployed_before_push = dict(ota.deployed)
    ota.deployed = {"detect_sigma": 1.8, "min_area_px": 4}
    # 边缘拒收回执
    ota.record_ack({"model_version": "m-2", "applied": False,
                    "from_version": "m-1"})
    assert ota.deployed == {"detect_sigma": 3.0, "min_area_px": 4}
    assert ota.last_reject["model_version"] == "m-2"
    assert ota.snapshot()["last_reject"]["model_version"] == "m-2"
    # applied=true 的正常回执不触发回退
    ota.record_ack({"model_version": "m-9", "applied": True,
                    "from_version": "m-2"})
    assert ota.deployed == {"detect_sigma": 3.0, "min_area_px": 4}


def test_journal_corrupt_line_ignored(tmp_path):
    (tmp_path / "journal.jsonl").write_text(
        "{broken\n" + json.dumps({"topic": "t/1", "qos": 1,
                                  "env": {"seq": 3}}) + "\n",
        encoding="utf-8")
    j = EdgeJournal(tmp_path)
    assert j.pending() == 1
    assert j._buf[0]["env"]["seq"] == 3
