from __future__ import annotations

from flask import Flask, jsonify, render_template, request, send_from_directory, abort
import os

from radiology_search import config
from radiology_search.search_service import SearchService
from radiology_search.export_task import export_tasks
from radiology_search.keyword_task import keyword_tasks
from Extract_Entities import text_extrac_process
app = Flask(__name__)

def partlist_to_str(pl):
    # pl 可能是列表或已经是字符串
    try:
        if isinstance(pl, str):
            # 尝试解析为 JSON
            import ast
            try:
                parsed = ast.literal_eval(pl)
            except Exception:
                return pl
            pl = parsed
        if not pl:
            return ''
        parts = []
        for item in pl:
            if isinstance(item, (list, tuple)):
                parts.append('/'.join([str(x) for x in item if x is not None and x != '']))
            else:
                parts.append(str(item))
        return ','.join(parts)
    except Exception:
        return str(pl)

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/download/<path:filename>")
def download(filename: str):
    export_dir = os.path.join("output", "exports")
    full = os.path.abspath(os.path.join(export_dir, filename))
    export_abs = os.path.abspath(export_dir)
    if not full.startswith(export_abs + os.sep):
        return abort(400)
    if not os.path.exists(full):
        return abort(404)
    return send_from_directory(export_dir, filename, as_attachment=True)


@app.route("/api/search", methods=["POST"])
def api_search():
    data = request.get_json(force=True, silent=True) or {}
    query = (data.get("query") or "").strip()
    if not query:
        return jsonify({"count": 0, "results": [], "error": "query 不能为空"}), 400

    mode = (data.get("mode") or "rerank").strip().lower()
    threshold = float(data.get("threshold", config.SIMILARITY_THRESHOLD))
    batch_size = int(data.get("batch_size", config.BATCH_SIZE))
    display_limit = int(data.get("display_limit", config.DISPLAY_LIMIT))
    require_ground_truth = bool(data.get("require_ground_truth", False))
    require_evidence_sentences = bool(data.get("require_evidence_sentences", False))

    # 二选一：export/threshold 模式强制关闭 rerank
    rerank = (mode == "rerank")

    extracted_text = text_extrac_process(query)
    part = partlist_to_str(extracted_text[0]["partlist"])
    orientation = extracted_text[0]['orientation']
    svc = SearchService()
    try:
        result = svc.search(
            query=query,
            orientation=orientation,
            part=part,
            require_ground_truth=require_ground_truth,
            require_evidence_sentences=require_evidence_sentences,
            rerank=rerank,
            similarity_threshold=threshold,
            batch_size=batch_size,
            display_limit=display_limit,
        )
        return jsonify(result)
    finally:
        svc.close()


@app.route("/api/export/status", methods=["GET"])
def export_status():
    task_id = (request.args.get("task_id") or "").strip()
    if not task_id:
        return jsonify({"error": "task_id 不能为空"}), 400
    st = export_tasks.get_state(task_id)
    if not st:
        return jsonify({"error": "task_id 不存在或已过期"}), 404
    return jsonify(
        {
            "task_id": st.task_id,
            "status": st.status,
            "error": st.error,
            "total": st.total,
            "processed": st.processed,
            "created_at": st.created_at,
            "updated_at": st.updated_at,
        }
    )


@app.route("/api/export/result", methods=["GET"])
def export_result():
    task_id = (request.args.get("task_id") or "").strip()
    if not task_id:
        return jsonify({"error": "task_id 不能为空"}), 400
    st = export_tasks.get_state(task_id)
    if not st:
        return jsonify({"error": "task_id 不存在或已过期"}), 404
    if st.status == "error":
        return jsonify({"task_id": st.task_id, "status": st.status, "error": st.error}), 500
    if st.status != "done":
        return jsonify({"task_id": st.task_id, "status": st.status}), 202

    return jsonify(
        {
            "task_id": st.task_id,
            "status": st.status,
            "count": len(st.display_rows),
            "results": st.display_rows,
            "summary": {
                "total": st.total,
                "processed": st.processed,
                "orientation_dist": st.orientation_dist,
                "part_dist_top20": st.part_dist_top20,
            },
            "download_url": st.download_url,
        }
    )


@app.route("/api/keywords/start", methods=["POST"])
def keyword_start():
    data = request.get_json(force=True, silent=True) or {}
    threshold = float(data.get("threshold", config.SIMILARITY_THRESHOLD))
    keywords = data.get("keywords") or []
    if not isinstance(keywords, list):
        return jsonify({"error": "keywords 必须为数组"}), 400

    keywords = [str(x).strip() for x in keywords if str(x).strip()]
    if not keywords:
        return jsonify({"error": "keywords 不能为空"}), 400

    task_id = keyword_tasks.create_task(keywords=keywords, similarity_threshold=threshold)
    return jsonify({"task_id": task_id, "status": "queued", "total": len(keywords)})


@app.route("/api/keywords/status", methods=["GET"])
def keyword_status():
    task_id = (request.args.get("task_id") or "").strip()
    if not task_id:
        return jsonify({"error": "task_id 不能为空"}), 400
    st = keyword_tasks.get_state(task_id)
    if not st:
        return jsonify({"error": "task_id 不存在或已过期"}), 404
    return jsonify(
        {
            "task_id": st.task_id,
            "status": st.status,
            "error": st.error,
            "total": st.total,
            "processed": st.processed,
            "created_at": st.created_at,
            "updated_at": st.updated_at,
        }
    )


@app.route("/api/keywords/result", methods=["GET"])
def keyword_result():
    task_id = (request.args.get("task_id") or "").strip()
    if not task_id:
        return jsonify({"error": "task_id 不能为空"}), 400
    st = keyword_tasks.get_state(task_id)
    if not st:
        return jsonify({"error": "task_id 不存在或已过期"}), 404
    if st.status == "error":
        return jsonify({"task_id": st.task_id, "status": st.status, "error": st.error}), 500
    if st.status != "done":
        return jsonify({"task_id": st.task_id, "status": st.status}), 202
    return jsonify(
        {
            "task_id": st.task_id,
            "status": st.status,
            "total": st.total,
            "processed": st.processed,
            "results": st.results,
        }
    )


if __name__ == "__main__":
    # 默认 5000
    app.run(host="0.0.0.0", port=6000, debug=False)
