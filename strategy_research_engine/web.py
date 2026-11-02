from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlparse

from .history import DEFAULT_DB
from .research import PROJECT_ROOT, RESEARCH_ROOT
from .service import RUNTIME, run_once
from .storage import connect


CONTINUOUS_STATE = PROJECT_ROOT / "data" / "vip100_v2_continuous" / "state.json"
LIFECYCLE_STATE = PROJECT_ROOT / "versions" / "VIP100_v2" / "lifecycle_state.json"
HASH_STATUS = PROJECT_ROOT / "data" / "vip100_v2_control" / "hash_status.json"
CONTINUOUS_PERIODS = PROJECT_ROOT / "data" / "vip100_v2_continuous" / "periods"
CONTINUOUS_LOCK = PROJECT_ROOT / "data" / "vip100_v2_continuous" / "service.lock"
PRODUCTION_STATE = PROJECT_ROOT / "data" / "vip100_production_v2" / "state.json"
PRODUCTION_LOCK = PROJECT_ROOT / "data" / "vip100_production_v2" / "service.lock"
EXPECTED_HASH = "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def validation_process_status(state: dict) -> str:
    if state.get("status") == "ERROR":
        return "ERROR"
    if not CONTINUOUS_LOCK.exists():
        return "STOPPED"
    try:
        import msvcrt

        with CONTINUOUS_LOCK.open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return "RUNNING"
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            return "STOPPED"
    except OSError:
        return "ERROR"


def production_process_status(state: dict) -> str:
    if state.get("status") in {"ERROR", "LOCAL_ENGINE_LOCKED"}:
        return state["status"]
    if not PRODUCTION_LOCK.exists():
        return "STOPPED"
    try:
        import msvcrt

        with PRODUCTION_LOCK.open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return "RUNNING"
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            return "STOPPED"
    except OSError:
        return "ERROR"


def list_validation_periods(limit: int = 10) -> list[dict]:
    paths = sorted(
        CONTINUOUS_PERIODS.glob("*.json"),
        key=lambda path: int(path.stem),
        reverse=True,
    )
    values = []
    for path in paths[:limit]:
        row = read_json(path, {})
        values.append(
            {
                "issue": str(row.get("issue", path.stem)),
                "timestamp": row.get("timestamp"),
                "match": int(row.get("match", 0)),
                "mismatch": int(row.get("mismatch", 0)),
                "status": row.get("validation_status", "INVALID_SAMPLE"),
            }
        )
    return values


def build_dashboard(db_path: Path = DEFAULT_DB) -> dict:
    continuous = read_json(CONTINUOUS_STATE, {})
    lifecycle = read_json(LIFECYCLE_STATE, {})
    hash_status = read_json(HASH_STATUS, {})
    runtime = read_json(RUNTIME / "status.json", {})
    production = read_json(PRODUCTION_STATE, {})
    connection = connect(db_path)
    try:
        historical = connection.execute("SELECT COUNT(*) FROM raw_periods").fetchone()[0]
        strategies = connection.execute("SELECT COUNT(*) FROM strategy_results").fetchone()[0]
        candidates = connection.execute("SELECT COUNT(*) FROM candidate_strategies").fetchone()[0]
        forward = connection.execute("SELECT COUNT(*) FROM forward_strategies").fetchone()[0]
        production_samples = connection.execute(
            "SELECT COUNT(*) FROM production_periods"
        ).fetchone()[0]
        latest = connection.execute(
            """
            SELECT p.issue, p.validation_status, p.actual_result
            FROM raw_periods p ORDER BY p.issue DESC LIMIT 1
            """
        ).fetchone()
        periods = list_validation_periods()
        latest_period = periods[0] if periods else {}
        consecutive = int(continuous.get("consecutive_passes", 0))
        target = int(continuous.get("verification_target", 10))
        lifecycle_status = lifecycle.get("status", "FROZEN_CANDIDATE")
        upgrade_event = lifecycle.get("upgrade_event", {})
        display_consecutive = (
            int(upgrade_event.get("consecutive_passes", target))
            if lifecycle_status == "FROZEN_VERIFIED"
            else consecutive
        )
        return {
            "production": {
                "status": production_process_status(production),
                "mode": production.get("mode", "VIP100_INDEPENDENT_MODE"),
                "primary_source": production.get("primary_source", "LOCAL_V2"),
                "engine": production.get("engine", "VIP100LocalEngine v2"),
                "vip100_v2_status": production.get("vip100_v2_status", lifecycle_status),
                "algorithm_count": production.get("algorithm_count", 100),
                "hash_status": production.get("hash_status", hash_status.get("status", "UNKNOWN")),
                "le28_dependency": production.get("le28_dependency", "NOT_REQUIRED"),
                "le28_audit": production.get("le28_audit", "UNAVAILABLE"),
                "latest_local_issue": production.get("latest_local_issue"),
                "local_prediction_count": production.get("local_prediction_count", 0),
                "strategy_engine_status": runtime.get("status", "STOPPED"),
                "strategy_engine_input": production.get("strategy_engine_input", "VIP100_LOCAL_V2"),
                "production_samples": production_samples,
                "updated_at": production.get("updated_at"),
            },
            "vip100": {
                "version": "VIP100_v2",
                "status": lifecycle_status,
                "algorithm_count": continuous.get(
                    "algorithm_count", lifecycle.get("algorithm_count", 0)
                ),
                "sha256": continuous.get("algorithm_set_sha256", EXPECTED_HASH),
                "hash_status": hash_status.get("status", "UNKNOWN"),
            },
            "validation": {
                "status": validation_process_status(continuous),
                "valid_periods": continuous.get("valid_periods", 0),
                "pass_periods": continuous.get("pass_periods", 0),
                "fail_periods": continuous.get("fail_periods", 0),
                "match": continuous.get("match", 0),
                "mismatch": continuous.get("mismatch", 0),
                "invalid_samples": continuous.get("invalid_samples", 0),
                "latest_issue": continuous.get("latest_issue"),
                "latest_status": latest_period.get("status"),
                "latest_match": latest_period.get("match", 0),
                "latest_mismatch": latest_period.get("mismatch", 0),
                "consecutive_passes": consecutive,
                "display_consecutive_passes": display_consecutive,
                "verification_target": target,
                "passes_remaining": max(0, target - consecutive),
                "updated_at": continuous.get("updated_at"),
                "recent_periods": periods,
                "latest_database_issue": latest["issue"] if latest else None,
                "latest_result": latest["actual_result"] if latest else None,
            },
            "research": {
                "status": runtime.get("status", "STOPPED"),
                "historical_samples": historical,
                "strategies_tested": strategies,
                "candidate_strategies": candidates,
                "forward_strategies": forward,
                "reliable_65_status": runtime.get("reliable_65_status", "NO_RELIABLE_65_STRATEGY_FOUND"),
            },
        }
    finally:
        connection.close()


def list_candidates(db_path: Path = DEFAULT_DB) -> list[dict]:
    connection = connect(db_path)
    try:
        rows = connection.execute(
            """
            SELECT c.*, e.trigger_count, e.hit_count, e.miss_count, e.accuracy,
                   e.walk_forward_accuracy, e.max_consecutive_misses,
                   COALESCE(f.forward_samples,0) AS forward_samples,
                   f.forward_accuracy
            FROM candidate_strategies c
            LEFT JOIN candidate_evaluations e ON e.strategy_id=c.strategy_id
            LEFT JOIN (
                SELECT strategy_id, COUNT(*) AS forward_samples,
                       AVG(CASE WHEN hit=1 THEN 1.0 ELSE 0.0 END) AS forward_accuracy
                FROM forward_evaluations WHERE triggered=1 GROUP BY strategy_id
            ) f ON f.strategy_id=c.strategy_id
            WHERE e.run_id=(SELECT MAX(run_id) FROM candidate_evaluations e2 WHERE e2.strategy_id=c.strategy_id)
               OR e.run_id IS NULL
            ORDER BY e.walk_forward_accuracy DESC, e.trigger_count DESC, c.strategy_id
            """
        ).fetchall()
        values = [
            {
                **dict(row),
                "condition": json.loads(row["condition_json"]),
                "result_scope": "CANDIDATE_POOL",
            }
            for row in rows
        ]
        if values:
            return values
        fallback = connection.execute(
            """
            SELECT r.*, 0 AS forward_samples, NULL AS forward_accuracy
            FROM strategy_results r
            WHERE r.run_id=(SELECT run_id FROM research_runs ORDER BY completed_at DESC LIMIT 1)
            ORDER BY r.trigger_count DESC, r.walk_forward_accuracy DESC, r.strategy_id
            LIMIT 100
            """
        ).fetchall()
        return [
            {
                **dict(row),
                "condition": json.loads(row["condition_json"]),
                "result_scope": "RESEARCH_RESULTS",
            }
            for row in fallback
        ]
    finally:
        connection.close()


def strategy_detail(strategy_id: str, db_path: Path = DEFAULT_DB) -> dict | None:
    connection = connect(db_path)
    try:
        strategy = connection.execute(
            "SELECT * FROM candidate_strategies WHERE strategy_id=?", (strategy_id,)
        ).fetchone()
        candidate = strategy is not None
        if strategy is None:
            strategy = connection.execute(
                "SELECT * FROM strategy_results WHERE strategy_id=? ORDER BY run_id DESC LIMIT 1",
                (strategy_id,),
            ).fetchone()
        if strategy is None:
            return None
        triggers = connection.execute(
            """
            SELECT t.* FROM strategy_triggers t
            WHERE t.strategy_id=? AND t.run_id=(
                SELECT MAX(run_id) FROM strategy_results WHERE strategy_id=?
            ) ORDER BY issue
            """,
            (strategy_id, strategy_id),
        ).fetchall()
        result = connection.execute(
            "SELECT * FROM strategy_results WHERE strategy_id=? ORDER BY run_id DESC LIMIT 1",
            (strategy_id,),
        ).fetchone()
        forward = connection.execute(
            "SELECT * FROM forward_evaluations WHERE strategy_id=? AND triggered=1 ORDER BY issue",
            (strategy_id,),
        ).fetchall()
        return {
            "strategy": {
                **dict(strategy),
                "condition": json.loads(strategy["condition_json"]),
                "candidate_pool_member": candidate,
            },
            "metrics": dict(result) if result else None,
            "historical_triggers": [dict(row) for row in triggers],
            "forward_records": [dict(row) for row in forward],
        }
    finally:
        connection.close()


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>策略研究</title>
<style>
:root{--bg:#f4f6f8;--surface:#fff;--text:#18202a;--muted:#687381;--line:#dce1e7;--green:#147d4f;--red:#b3261e;--amber:#8a5a00;--blue:#1769aa}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 "Segoe UI","Microsoft YaHei",sans-serif;letter-spacing:0}
header{height:56px;background:#20262d;color:#fff;display:flex;align-items:center;padding:0 24px;gap:18px;border-bottom:1px solid #111820}
header h1{font-size:18px;margin:0;font-weight:600}header .version{font-size:12px;color:#c5ccd4}
main{max-width:1480px;margin:0 auto;padding:20px 24px 40px}.toolbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;gap:12px;flex-wrap:wrap}
.actions{display:flex;gap:8px}button,a.button{height:34px;padding:0 13px;border:1px solid #b8c0c9;background:#fff;color:#26313d;border-radius:5px;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center}button.primary{background:#1769aa;border-color:#1769aa;color:#fff}button.danger{color:#9c241c}
.status-line{display:flex;align-items:center;gap:10px;color:var(--muted)}.dot{width:8px;height:8px;border-radius:50%;background:var(--green)}
.summary{display:grid;grid-template-columns:repeat(6,minmax(130px,1fr));background:var(--surface);border:1px solid var(--line);border-radius:6px;margin-bottom:18px;overflow:hidden}
.metric{padding:14px 16px;border-right:1px solid var(--line)}.metric:last-child{border-right:0}.metric .label{font-size:12px;color:var(--muted);margin-bottom:4px}.metric .value{font-size:21px;font-weight:650}.metric .sub{font-size:11px;color:var(--muted);margin-top:2px;overflow:hidden;text-overflow:ellipsis}
.live-panel{background:var(--surface);border:1px solid var(--line);border-radius:6px;margin-bottom:18px;overflow:hidden}.live-head{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid var(--line)}.live-head h2{font-size:15px;margin:0}.live-grid{display:grid;grid-template-columns:repeat(5,minmax(140px,1fr));border-bottom:1px solid var(--line)}.live-item{padding:11px 16px;border-right:1px solid var(--line)}.live-item:nth-child(5n){border-right:0}.live-item .label{font-size:12px;color:var(--muted)}.live-item .value{font-weight:650;margin-top:3px;overflow-wrap:anywhere}.live-subhead{padding:10px 16px 0;font-size:12px;font-weight:600;color:var(--muted)}.live-table{overflow:auto}.live-table table{min-width:680px}.live-table tbody tr{cursor:default}.live-table tbody tr:hover{background:transparent}
.band{background:var(--surface);border-top:1px solid var(--line);border-bottom:1px solid var(--line);margin:0 -24px 18px;padding:14px 24px}.band-grid{display:grid;grid-template-columns:repeat(4,minmax(160px,1fr));gap:22px;max-width:1432px;margin:0 auto}.kv .k{font-size:12px;color:var(--muted)}.kv .v{font-weight:600;margin-top:3px}.ok{color:var(--green)}.warn{color:var(--amber)}.bad{color:var(--red)}
.table-wrap{background:var(--surface);border:1px solid var(--line);border-radius:6px;overflow:auto}table{width:100%;border-collapse:collapse;min-width:1080px}th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);white-space:nowrap}th{font-size:12px;color:#52606e;background:#f8f9fa;position:sticky;top:0}tbody tr{cursor:pointer}tbody tr:hover{background:#f4f8fb}.empty{padding:44px;text-align:center;color:var(--muted)}
.pill{display:inline-flex;padding:2px 8px;border-radius:12px;background:#eef2f5;font-size:12px}.pill.ok{background:#e8f5ee}.pill.warn{background:#fff5dc}
dialog{width:min(920px,calc(100vw - 36px));border:1px solid var(--line);border-radius:6px;padding:0;box-shadow:0 16px 50px rgba(0,0,0,.24)}dialog::backdrop{background:rgba(16,22,28,.5)}.dialog-head{display:flex;justify-content:space-between;align-items:center;padding:15px 18px;border-bottom:1px solid var(--line)}.dialog-body{padding:18px;max-height:72vh;overflow:auto}pre{white-space:pre-wrap;background:#f6f7f9;border:1px solid var(--line);border-radius:4px;padding:12px;font:12px/1.5 Consolas,monospace}
@media(max-width:980px){.summary{grid-template-columns:repeat(2,1fr)}.metric{border-bottom:1px solid var(--line)}.live-grid{grid-template-columns:repeat(2,1fr)}.live-item:nth-child(5n){border-right:1px solid var(--line)}.live-item:nth-child(2n){border-right:0}.band-grid{grid-template-columns:1fr 1fr}}
@media(max-width:560px){header{padding:0 14px}main{padding:14px}.summary{grid-template-columns:1fr 1fr}.band{margin:0 -14px 14px;padding:12px 14px}.band-grid{grid-template-columns:1fr}.actions{width:100%;overflow:auto}.toolbar{align-items:flex-start}}
</style>
</head>
<body>
<header><h1>策略研究</h1><span class="version">VIP100 v2 · Research only</span></header>
<main>
  <div class="toolbar">
    <div class="status-line"><span class="dot" id="runtime-dot"></span><span id="runtime-text">读取状态</span></div>
    <div class="actions"><button class="primary" data-action="start">开始研究</button><button class="danger" data-action="stop">停止研究</button><button data-action="rescan">重新扫描</button><a class="button" href="/api/export">导出报告</a></div>
  </div>
  <section class="live-panel">
    <div class="live-head"><h2>VIP100 运行模式</h2><span class="pill" id="production-mode">读取中</span></div>
    <div class="live-grid">
      <div class="live-item"><div class="label">PRIMARY SOURCE</div><div class="value" id="production-primary">-</div></div>
      <div class="live-item"><div class="label">ENGINE</div><div class="value" id="production-engine">-</div></div>
      <div class="live-item"><div class="label">STATUS</div><div class="value" id="production-v2-status">-</div></div>
      <div class="live-item"><div class="label">ALGORITHMS</div><div class="value" id="production-algorithms">-</div></div>
      <div class="live-item"><div class="label">SHA-256</div><div class="value" id="production-hash">-</div></div>
      <div class="live-item"><div class="label">LE28 DEPENDENCY</div><div class="value" id="production-le28-dependency">-</div></div>
      <div class="live-item"><div class="label">LE28 AUDIT</div><div class="value" id="production-le28-audit">-</div></div>
      <div class="live-item"><div class="label">最新本地预测期号</div><div class="value" id="production-latest-issue">-</div></div>
      <div class="live-item"><div class="label">本地预测数量</div><div class="value" id="production-count">0</div></div>
      <div class="live-item"><div class="label">StrategyResearchEngine</div><div class="value" id="production-strategy">-</div></div>
    </div>
  </section>
  <section class="live-panel">
    <div class="live-head"><h2>VIP100 前向验证</h2><span class="pill" id="forward-verification">读取中</span></div>
    <div class="live-grid">
      <div class="live-item"><div class="label">运行状态</div><div class="value" id="validation-runtime">-</div></div>
      <div class="live-item"><div class="label">VIP100 v2 状态</div><div class="value" id="validation-lifecycle">-</div></div>
      <div class="live-item"><div class="label">算法数量</div><div class="value" id="validation-algorithms">-</div></div>
      <div class="live-item"><div class="label">SHA-256</div><div class="value" id="validation-hash">-</div></div>
      <div class="live-item"><div class="label">最新验证期号</div><div class="value" id="validation-latest-issue">-</div></div>
      <div class="live-item"><div class="label">最新验证结果</div><div class="value" id="validation-latest-status">-</div></div>
      <div class="live-item"><div class="label">最新 MATCH</div><div class="value" id="validation-latest-match">0</div></div>
      <div class="live-item"><div class="label">最新 MISMATCH</div><div class="value" id="validation-latest-mismatch">0</div></div>
      <div class="live-item"><div class="label">连续有效 PASS</div><div class="value" id="validation-consecutive">0 / 10</div></div>
      <div class="live-item"><div class="label">距离 FROZEN_VERIFIED</div><div class="value" id="validation-remaining">-</div></div>
      <div class="live-item"><div class="label">累计有效验证期</div><div class="value" id="validation-valid">0</div></div>
      <div class="live-item"><div class="label">累计 PASS</div><div class="value" id="validation-pass">0</div></div>
      <div class="live-item"><div class="label">累计 FAIL</div><div class="value" id="validation-fail">0</div></div>
      <div class="live-item"><div class="label">累计 INVALID_SAMPLE</div><div class="value" id="validation-invalid">0</div></div>
      <div class="live-item"><div class="label">最后更新时间</div><div class="value" id="validation-updated">-</div></div>
    </div>
    <div class="live-subhead">最新10期验证</div>
    <div class="live-table"><table><thead><tr><th>期号</th><th>时间</th><th>MATCH</th><th>MISMATCH</th><th>状态</th></tr></thead><tbody id="validation-periods"></tbody></table></div>
  </section>
  <section class="summary">
    <div class="metric"><div class="label">累计有效验证期</div><div class="value" id="valid-periods">0</div><div class="sub" id="latest-issue">最近一期 -</div></div>
    <div class="metric"><div class="label">历史数据量</div><div class="value" id="historical">0</div><div class="sub">严格 v2 样本</div></div>
    <div class="metric"><div class="label">正在研究策略</div><div class="value" id="tested">0</div><div class="sub">单条件与受限双条件</div></div>
    <div class="metric"><div class="label">候选策略</div><div class="value" id="candidates">0</div><div class="sub">RESEARCH_ONLY</div></div>
    <div class="metric"><div class="label">前向验证策略</div><div class="value" id="forward">0</div><div class="sub">冻结条件后记录</div></div>
    <div class="metric"><div class="label">最近对照</div><div class="value" id="comparison">0/0</div><div class="sub" id="invalid">无效样本 0</div></div>
  </section>
  <section class="band"><div class="band-grid">
    <div class="kv"><div class="k">VIP100 v2 状态</div><div class="v" id="vip-status">-</div></div>
    <div class="kv"><div class="k">算法数量</div><div class="v" id="algorithm-count">-</div></div>
    <div class="kv"><div class="k">SHA-256 状态</div><div class="v" id="hash-status">-</div></div>
    <div class="kv"><div class="k">可靠性筛选</div><div class="v" id="reliable">-</div></div>
  </div></section>
  <div class="table-wrap"><table><thead><tr><th>策略</th><th>条件</th><th>样本</th><th>命中</th><th>失败</th><th>准确率</th><th>Walk-forward</th><th>最大连错</th><th>前向样本</th><th>前向准确率</th><th>状态</th></tr></thead><tbody id="strategy-body"></tbody></table><div class="empty" id="empty">当前样本不足，候选池为空</div></div>
</main>
<dialog id="detail"><div class="dialog-head"><strong id="detail-title">策略详情</strong><button onclick="document.getElementById('detail').close()">关闭</button></div><div class="dialog-body" id="detail-body"></div></dialog>
<script>
const pct=v=>v==null?'-':(v*100).toFixed(2)+'%';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stateClass=v=>['PASS','HASH_OK','FROZEN_VERIFIED','RUNNING','VERIFIED'].includes(v)?'ok':['FAIL','HASH_MISMATCH','ERROR','STOPPED'].includes(v)?'bad':'warn';
const setState=(id,value)=>{const el=document.getElementById(id);el.textContent=value??'-';el.className='value '+stateClass(value);};
const localTime=value=>value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'-';
async function refresh(){const [s,c]=await Promise.all([fetch('/api/status').then(r=>r.json()),fetch('/api/strategies').then(r=>r.json())]);
 document.getElementById('runtime-text').textContent='StrategyResearchEngine '+s.research.status;document.getElementById('runtime-dot').style.background=s.research.status==='RUNNING'?'#147d4f':'#b3261e';
 const pm=document.getElementById('production-mode');pm.textContent=s.production.mode;pm.className='pill '+stateClass(s.production.status);setState('production-primary',s.production.primary_source);document.getElementById('production-engine').textContent=s.production.engine;setState('production-v2-status',s.production.vip100_v2_status);document.getElementById('production-algorithms').textContent=s.production.algorithm_count;setState('production-hash',s.production.hash_status);setState('production-le28-dependency',s.production.le28_dependency);setState('production-le28-audit',s.production.le28_audit);document.getElementById('production-latest-issue').textContent=s.production.latest_local_issue??'-';document.getElementById('production-count').textContent=s.production.local_prediction_count;setState('production-strategy',s.production.strategy_engine_status);
 setState('validation-runtime',s.validation.status);setState('validation-lifecycle',s.vip100.status);document.getElementById('validation-algorithms').textContent=s.vip100.algorithm_count;setState('validation-hash',s.vip100.hash_status);document.getElementById('validation-latest-issue').textContent=s.validation.latest_issue??'-';setState('validation-latest-status',s.validation.latest_status);document.getElementById('validation-latest-match').textContent=s.validation.latest_match;document.getElementById('validation-latest-mismatch').textContent=s.validation.latest_mismatch;document.getElementById('validation-consecutive').textContent=s.validation.display_consecutive_passes+' / '+s.validation.verification_target;document.getElementById('validation-remaining').textContent=s.validation.passes_remaining===0?'已达到验证目标':'还差'+s.validation.passes_remaining+'个连续有效PASS';document.getElementById('validation-valid').textContent=s.validation.valid_periods;document.getElementById('validation-pass').textContent=s.validation.pass_periods;document.getElementById('validation-fail').textContent=s.validation.fail_periods;document.getElementById('validation-invalid').textContent=s.validation.invalid_samples;document.getElementById('validation-updated').textContent=localTime(s.validation.updated_at);const verified=s.vip100.status==='FROZEN_VERIFIED';const badge=document.getElementById('forward-verification');badge.textContent=verified?'前向验证：VERIFIED':'前向验证：'+s.validation.status;badge.className='pill '+stateClass(verified?'VERIFIED':s.validation.status);document.getElementById('validation-periods').innerHTML=s.validation.recent_periods.map(x=>`<tr><td>${esc(x.issue)}</td><td>${esc(localTime(x.timestamp))}</td><td>${x.match}</td><td>${x.mismatch}</td><td><span class="pill ${stateClass(x.status)}">${esc(x.status)}</span></td></tr>`).join('');
 document.getElementById('valid-periods').textContent=s.validation.valid_periods;document.getElementById('latest-issue').textContent='最近一期 '+(s.validation.latest_issue??'-');document.getElementById('historical').textContent=s.research.historical_samples;document.getElementById('tested').textContent=s.research.strategies_tested;document.getElementById('candidates').textContent=s.research.candidate_strategies;document.getElementById('forward').textContent=s.research.forward_strategies;document.getElementById('comparison').textContent=s.validation.match+'/'+s.validation.mismatch;document.getElementById('invalid').textContent='无效样本 '+s.validation.invalid_samples;
 document.getElementById('vip-status').textContent=s.vip100.status;document.getElementById('algorithm-count').textContent=s.vip100.algorithm_count;const hs=document.getElementById('hash-status');hs.textContent=s.vip100.hash_status;hs.className='v '+(s.vip100.hash_status==='HASH_OK'?'ok':'bad');document.getElementById('reliable').textContent=s.research.reliable_65_status;
 const body=document.getElementById('strategy-body');body.innerHTML=c.map(x=>`<tr data-id="${esc(x.strategy_id)}"><td>${esc(x.strategy_id)}</td><td>${esc(JSON.stringify(x.condition))}</td><td>${x.trigger_count??0}</td><td>${x.hit_count??0}</td><td>${x.miss_count??0}</td><td>${pct(x.accuracy)}</td><td>${pct(x.walk_forward_accuracy)}</td><td>${x.max_consecutive_misses??0}</td><td>${x.forward_samples??0}</td><td>${pct(x.forward_accuracy)}</td><td><span class="pill warn">${esc(x.status)}</span></td></tr>`).join('');const empty=document.getElementById('empty');empty.textContent=c.length&&c[0].result_scope==='RESEARCH_RESULTS'?'候选池为空，当前显示样本不足的研究结果': '当前样本不足，候选池为空';empty.style.display=c.length&&c[0].result_scope!=='RESEARCH_RESULTS'?'none':'block';body.querySelectorAll('tr').forEach(row=>row.onclick=()=>showDetail(row.dataset.id));}
async function showDetail(id){const data=await fetch('/api/strategy/'+encodeURIComponent(id)).then(r=>r.json());document.getElementById('detail-title').textContent=id;document.getElementById('detail-body').innerHTML='<pre>'+esc(JSON.stringify(data,null,2))+'</pre>';document.getElementById('detail').showModal();}
document.querySelectorAll('[data-action]').forEach(button=>button.onclick=async()=>{button.disabled=true;try{await fetch('/api/research/'+button.dataset.action,{method:'POST'});await refresh();}finally{button.disabled=false;}});refresh();setInterval(refresh,5000);
</script>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "StrategyResearchUI/1.0"

    def log_message(self, _format, *_args):
        return

    def send_json(self, value, status=HTTPStatus.OK, *, download=False):
        raw = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="strategy-research-report.json"')
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            raw = HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif path == "/api/status":
            self.send_json(build_dashboard())
        elif path == "/api/strategies":
            self.send_json(list_candidates())
        elif path.startswith("/api/strategy/"):
            value = strategy_detail(unquote(path.split("/", 3)[3]))
            self.send_json(value or {"error": "NOT_FOUND"}, HTTPStatus.OK if value else HTTPStatus.NOT_FOUND)
        elif path == "/api/export":
            self.send_json({"status": build_dashboard(), "candidates": list_candidates()}, download=True)
        else:
            self.send_json({"error": "NOT_FOUND"}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/research/rescan":
            self.send_json(run_once())
        elif path == "/api/research/stop":
            RUNTIME.mkdir(parents=True, exist_ok=True)
            (RUNTIME / "STOP").write_text("stop\n", encoding="ascii")
            self.send_json({"status": "STOP_REQUESTED"})
        elif path == "/api/research/start":
            (RUNTIME / "STOP").unlink(missing_ok=True)
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                [sys.executable, "-m", "strategy_research_engine.service", "run-loop"],
                cwd=RESEARCH_ROOT,
                creationflags=creationflags,
                close_fds=True,
            )
            self.send_json({"status": "START_REQUESTED"})
        else:
            self.send_json({"error": "NOT_FOUND"}, HTTPStatus.NOT_FOUND)


def serve(host: str = "127.0.0.1", port: int = 8787) -> None:
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    serve(args.host, args.port)
