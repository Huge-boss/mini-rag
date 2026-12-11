"""
Golden 20 评估:固定 2 份文档 + 20 道题,回答"系统现在答得怎么样 / 拒答阈值设多少合适"。

    cd mini-rag
    .venv\\Scripts\\python.exe eval\\run_eval.py

做了什么:
    1. 在临时目录里建库、上传 eval/fixtures/pdfs 下的两份 PDF、等索引完成(不碰你的真实数据)
    2. 对 20 道题:各调用一次完整问答(/chat),并单独记录"最相似块的 L2 距离"(top1_distance)
    3. 打分(库内题要含关键词;库外题要拒答),写 eval/results/eval_*.csv
    4. 给出拒答阈值建议:库内题最大 top1 距离 与 库外题最小 top1 距离 之间

为什么需要它:RETRIEVAL_MAX_DISTANCE 设多少没有"标准答案",太小会误拒库内问题,太大拦不住库外问题。
用数据标定比拍脑袋靠谱。换 Embedding 模型、改切块大小之后都应该重跑一次。
"""
import csv
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="mini-rag-eval-")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import retrieval  # noqa: E402
from db import engine  # noqa: E402
from ingest import active_artifact  # noqa: E402
from settings import settings  # noqa: E402
from sqlmodel import Session  # noqa: E402
from vectorstore import load_index  # noqa: E402

REJECT_PHRASES = ("无法", "未检索", "没有相关", "信息不足", "没有找到", "未涉及", "并未", "没有提及")


def score(answer: str, must_contain: list[str], expect_reject: bool) -> tuple[bool, str]:
    text = (answer or "").strip()
    hit = any(k.lower() in text.lower() for k in must_contain)
    if expect_reject:  # 库外题:出现拒答话术或关键词即算拒答成功
        return (True, "拒答") if hit or any(p in text for p in REJECT_PHRASES) else (False, "应拒答但给出了回答")
    missing = [k for k in must_contain if k.lower() not in text.lower()]
    return (False, f"缺少关键词:{','.join(missing)}") if missing else (True, "关键词齐全")


def main_eval() -> None:
    questions = [json.loads(line) for line in (ROOT / "eval" / "golden_20.jsonl").read_text("utf-8").splitlines() if line.strip()]
    with TestClient(main.app) as c:
        api = "/api/v1"
        c.post(f"{api}/auth/register", json={"email": "eval@example.com", "password": "secret123"})
        kb_id = c.post(f"{api}/knowledge-bases", json={"name": "eval"}).json()["id"]
        for pdf in sorted((ROOT / "eval" / "fixtures" / "pdfs").glob("*.pdf")):
            with open(pdf, "rb") as fh:
                c.post(f"{api}/knowledge-bases/{kb_id}/documents", files=[("files", (pdf.name, fh, "application/pdf"))])
        for _ in range(120):
            st = c.get(f"{api}/knowledge-bases/{kb_id}/index-status").json()
            if st["latest_job"] and st["latest_job"]["status"] in ("succeeded", "failed"):
                break
            time.sleep(1)
        assert st["active_version"], f"索引失败: {st}"

        with Session(engine) as s:
            store = load_index(active_artifact(s, kb_id).index_path)

        rows = []
        for q in questions:
            top1 = retrieval.raw_search(store, q["question"], 1)[0][1]  # 距离阈值过滤之前的最近距离
            t0 = time.time()
            r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": q["question"]}).json()
            answer = r.get("answer") or r.get("message", "")
            ok, reason = score(answer, q["must_contain"], q["expect_reject"])
            rows.append({"id": q["id"], "category": q["category"], "question": q["question"],
                         "answer": answer.replace("\n", " ")[:300], "citation_count": len(r.get("citations", [])),
                         "top1_distance": round(float(top1), 4), "latency_ms": int((time.time() - t0) * 1000),
                         "pass": ok, "reason": reason, "threshold": settings.RETRIEVAL_MAX_DISTANCE})
            print(f"{'✓' if ok else '✗'} {q['id']} [{q['category']}] d={top1:.3f}  {reason}")

    out = ROOT / "eval" / "results" / f"eval_{datetime.now():%Y%m%d_%H%M%S}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    in_d = [r["top1_distance"] for r in rows if r["category"] == "in_kb"]
    out_d = [r["top1_distance"] for r in rows if r["category"] == "out_of_kb"]
    passed = sum(r["pass"] for r in rows)
    print(f"\n通过 {passed}/{len(rows)}  (库内 {sum(r['pass'] for r in rows if r['category']=='in_kb')}/{len(in_d)}, "
          f"库外拒答 {sum(r['pass'] for r in rows if r['category']=='out_of_kb')}/{len(out_d)})   结果: {out}")
    print(f"库内题 top1 距离: 最小 {min(in_d):.3f} 最大 {max(in_d):.3f}")
    print(f"库外题 top1 距离: 最小 {min(out_d):.3f} 最大 {max(out_d):.3f}")
    print(f"当前阈值 RETRIEVAL_MAX_DISTANCE = {settings.RETRIEVAL_MAX_DISTANCE}")
    if max(in_d) < min(out_d):
        print(f"→ 两类题距离可分开,建议阈值设在 ({max(in_d):.3f}, {min(out_d):.3f}) 之间,例如 {(max(in_d)+min(out_d))/2:.2f}")
    else:
        print("→ 两类题的距离有重叠,单靠距离阈值分不开;阈值宁可偏大(少误拒),靠 prompt 里的'资料没有就说没有'兜底")


if __name__ == "__main__":
    main_eval()
