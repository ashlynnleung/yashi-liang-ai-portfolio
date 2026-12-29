"""Phase 1 Web 调试页：拉取最新数据、看数据、调参跑回测、看结果。

启动：
    python webapp.py
然后打开 http://127.0.0.1:8823
"""
import os
import sys
import threading
import traceback

import pandas as pd
from flask import Flask, jsonify, request, send_file

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config as C
import db
from data_loader import data_status, load_prices, sync_latest
from preprocess import build_log_excess
from template_builder import build_templates
from validator import plot_cumulative, summarize, validate_signal, weekly_rebalance_dates

HERE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)
app.json.sort_keys = False      # 保持 UNIVERSE 里的行业顺序，不要按字母排
app.json.ensure_ascii = False   # 中文直接输出
_DIAG_CACHE = {"key": None, "summary": None}   # 诊断要跑 40 秒，同参数下复用结果


@app.get("/")
def index():
    return send_file(os.path.join(HERE, "web_index.html"))


@app.get("/api/status")
def api_status():
    try:
        inside = db.ping()
    except Exception:
        inside = False
    return jsonify({
        "db_ok": inside,
        "data": data_status() if inside else None,
        "runs": db.list_runs(10) if inside else [],
    })


@app.post("/api/sync")
def api_sync():
    try:
        return jsonify({"ok": True, "result": sync_latest(verbose=False)})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/prices")
def api_prices():
    """最近 N 个交易日的收盘价，用于前端画图。"""
    days = min(max(int(request.args.get("days", 250)), 20), 3000)
    prices = db.load_prices()
    if prices.empty:
        return jsonify({"dates": [], "series": {}, "total": 0})
    tail = prices.tail(days)
    return jsonify({
        "total": len(prices),
        "dates": [d.strftime("%Y-%m-%d") for d in tail.index],
        "series": {
            col: [None if pd.isna(v) else round(float(v), 4) for v in tail[col]]
            for col in tail.columns
        },
    })


def _metrics(summary: pd.DataFrame, results: pd.DataFrame) -> dict:
    full = summary[summary["sample"] == "全样本"].set_index("group")
    oos = summary[summary["sample"] == "样本外"].set_index("group")
    g0 = float(full.loc[0, "mean"])
    g2 = float(full.loc[2, "mean"])
    oos_diff = float(oos.loc[0, "mean"] - oos.loc[2, "mean"]) if len(oos) >= 3 else None
    return {
        "group0_mean": g0,
        "group2_mean": g2,
        "diff_0_2": g0 - g2,
        "oos_diff_0_2": oos_diff,
        "passed_1": bool(g0 > 0),
        "passed_2": bool(g0 - g2 > 0.005),
        "passed_3": bool(oos_diff is not None and oos_diff > 0),
        "n_rebalance": int(results["rebalance_date"].nunique()),
        "groups": {
            str(int(k)): {"mean": float(v["mean"]), "std": float(v["std"]), "count": int(v["count"])}
            for k, v in summary[summary["sample"] == "全样本"].set_index("group").iterrows()
        },
        "oos_groups": {
            str(int(k)): {"mean": float(v["mean"]), "std": float(v["std"]), "count": int(v["count"])}
            for k, v in summary[summary["sample"] == "样本外"].set_index("group").iterrows()
        },
    }


def _execute(run_id: int, params: dict) -> None:
    """后台线程跑一次回测，结果写库。"""
    try:
        log_excess = build_log_excess(load_prices())
        meta, matrix = build_templates(
            log_excess, params["template_length"],
            params["future_window"], params["strong_threshold"],
        )
        weekly = weekly_rebalance_dates(log_excess.index)
        results = validate_signal(
            log_excess, meta, matrix, weekly,
            params["template_length"], params["radius"], params["n_groups"],
        )
        if results.empty:
            raise RuntimeError("没有产生有效结果：模板或数据不足，试试降低阈值/缩短模板长度。")

        summary = summarize(results, params["oos_start"])
        chart = os.path.join(C.OUTPUT_DIR, f"run_{run_id}.png")
        os.makedirs(C.OUTPUT_DIR, exist_ok=True)
        plot_cumulative(results, chart, dark=True)

        metrics = _metrics(summary, results)
        metrics["templates"] = int(len(meta))
        metrics["templates_per_industry"] = {
            k: int(v) for k, v in
            meta.groupby("industry").size().reindex(log_excess.columns, fill_value=0).items()
        }
        db.save_groups(run_id, results)
        db.finish_run(run_id, metrics)
    except Exception as exc:  # noqa: BLE001
        db.finish_run(run_id, None, f"{exc}\n{traceback.format_exc()[-1200:]}")


@app.post("/api/run")
def api_run():
    payload = request.get_json(force=True) or {}
    params = {
        "template_length": int(payload.get("template_length", C.TEMPLATE_LENGTH)),
        "future_window": int(payload.get("future_window", C.FUTURE_WINDOW)),
        "strong_threshold": float(payload.get("strong_threshold", C.STRONG_THRESHOLD)),
        "radius": int(payload.get("radius", C.DTW_RADIUS)),
        "n_groups": int(payload.get("n_groups", C.N_GROUPS)),
        "oos_start": str(payload.get("oos_start", C.OOS_START)),
    }
    if params["n_groups"] < 2 or params["template_length"] < 5:
        return jsonify({"error": "参数不合法：n_groups>=2，template_length>=5"}), 400
    run_id = db.create_run(params)
    threading.Thread(target=_execute, args=(run_id, params), daemon=True).start()
    return jsonify({"run_id": run_id})


@app.get("/api/runs")
def api_runs():
    return jsonify({"runs": db.list_runs(50)})


@app.get("/api/runs/<int:run_id>")
def api_run_detail(run_id: int):
    run = db.get_run(run_id)
    if not run:
        return jsonify({"error": "run not found"}), 404
    run["has_chart"] = os.path.exists(os.path.join(C.OUTPUT_DIR, f"run_{run_id}.png"))
    return jsonify(run)


@app.get("/api/runs/<int:run_id>/chart.png")
def api_run_chart(run_id: int):
    path = os.path.join(C.OUTPUT_DIR, f"run_{run_id}.png")
    if not os.path.exists(path):
        return jsonify({"error": "chart not ready"}), 404
    return send_file(path, mimetype="image/png")


@app.post("/api/diagnose")
def api_diagnose():
    """波动率假说诊断：DTW 距离与 20 日已实现波动率的截面 Spearman。

    同一份数据 + 同一组参数下复用上次结果；加 ?refresh=1 强制重跑。
    """
    from diagnostics import diagnose

    try:
        prices = db.load_prices()
        key = (prices.index.max().date().isoformat() if len(prices) else None,
               C.TEMPLATE_LENGTH, C.FUTURE_WINDOW, C.STRONG_THRESHOLD,
               C.DTW_RADIUS, C.VOL_WINDOW)
        refresh = request.args.get("refresh") == "1"
        if not refresh and _DIAG_CACHE["key"] == key and _DIAG_CACHE["summary"]:
            return jsonify({"ok": True, "summary": _DIAG_CACHE["summary"], "cached": True})

        result = diagnose(dark=True,
                          plot_path=os.path.join(C.OUTPUT_DIR, "vol_proxy_scatter.png"))
        _DIAG_CACHE["key"] = key
        _DIAG_CACHE["summary"] = result["summary"]
        return jsonify({"ok": True, "summary": result["summary"], "cached": False})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/diagnose/chart.png")
def api_diagnose_chart():
    path = os.path.join(C.OUTPUT_DIR, "vol_proxy_scatter.png")
    if not os.path.exists(path):
        return jsonify({"error": "chart not ready"}), 404
    return send_file(path, mimetype="image/png")


if __name__ == "__main__":
    db.init_schema()
    print(f"Web 调试页：http://{C.WEB_HOST}:{C.WEB_PORT}")
    app.run(host=C.WEB_HOST, port=C.WEB_PORT, debug=False, threaded=True)
