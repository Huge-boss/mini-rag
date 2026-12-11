"""
端到端冒烟测试:在【临时数据目录】里把整条链路真实跑一遍(会调用 .env 里配置的 LLM / Embedding)。

    cd mini-rag
    .venv\\Scripts\\python.exe tests\\e2e.py

每一步打印 ✓ / ✗,最后汇总。不依赖你已有的任何数据,也不会碰 backend/data。
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="mini-rag-e2e-")  # 必须在 import 业务代码之前
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

PDFS = ROOT / "eval" / "fixtures" / "pdfs"
results: list[tuple[bool, str]] = []


def check(ok: bool, name: str, extra: str = "") -> None:
    results.append((ok, name))
    print(f"  {'✓' if ok else '✗'} {name}" + (f"  → {extra}" if extra else ""))


def wait_job(c: TestClient, job_id: str, timeout: int = 240) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/v1/index-jobs/{job_id}").json()
        if j["status"] in ("succeeded", "failed"):
            return j
        time.sleep(1)
    return j


def sse(c: TestClient, body: dict) -> list[dict]:
    events = []
    with c.stream("POST", "/api/v1/chat/stream", json=body) as r:
        assert r.status_code == 200, r.text
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def main_flow() -> None:
    with TestClient(main.app) as c:
        api = "/api/v1"
        print("\n[1] 账号")
        r = c.post(f"{api}/auth/register", json={"email": "t@example.com", "password": "secret123"})
        check(r.status_code == 200, "注册")
        check(c.post(f"{api}/auth/register", json={"email": "t@example.com", "password": "secret123"}).status_code == 409, "重复注册被拒")
        check(c.get(f"{api}/users/me").json()["email"] == "t@example.com", "me")
        c2 = TestClient(main.app)
        check(c2.get(f"{api}/knowledge-bases").status_code == 401, "未登录访问被拒")

        print("\n[2] 知识库 / 文件夹")
        kb = c.post(f"{api}/knowledge-bases", json={"name": "测试库"}).json()
        kb_id = kb["id"]
        check(bool(kb_id), "创建知识库")
        folder = c.post(f"{api}/knowledge-bases/{kb_id}/folders", json={"name": "产品"}).json()
        check(c.post(f"{api}/knowledge-bases/{kb_id}/folders", json={"name": "产品"}).status_code == 409, "同级重名文件夹被拒")
        sub = c.post(f"{api}/knowledge-bases/{kb_id}/folders", json={"name": "手册", "parent_id": folder["id"]}).json()
        check(sub["path"] == "产品/手册", "子文件夹路径", sub["path"])

        print("\n[3] 上传 + 索引流水线")
        with open(PDFS / "company_intro.pdf", "rb") as f1, open(PDFS / "product_manual.pdf", "rb") as f2:
            r = c.post(f"{api}/knowledge-bases/{kb_id}/documents",
                       files=[("files", ("company_intro.pdf", f1, "application/pdf"))])
            check(r.status_code == 202, "上传公司简介(根目录)")
            job1 = r.json()["job_id"]
            r = c.post(f"{api}/knowledge-bases/{kb_id}/documents", data={"folder_id": sub["id"]},
                       files=[("files", ("product_manual.pdf", f2, "application/pdf"))])
            check(r.status_code == 202, "上传产品手册(子文件夹)")
        with open(PDFS / "company_intro.pdf", "rb") as f1:
            r = c.post(f"{api}/knowledge-bases/{kb_id}/documents", files=[("files", ("company_intro.pdf", f1, "application/pdf"))])
        check(r.status_code == 409 and r.json()["error_code"] == "NAME_CONFLICT", "同名上传返回 409")
        r = c.post(f"{api}/knowledge-bases/{kb_id}/documents", files=[("files", ("x.pdf", b"not a pdf", "application/pdf"))])
        check(r.status_code == 400, "伪 PDF 被拒")

        status = c.get(f"{api}/knowledge-bases/{kb_id}/index-status").json()
        job = wait_job(c, status["latest_job"]["id"])
        check(job["status"] == "succeeded", "索引任务成功", f"diff={job['diff_summary']}")
        docs = c.get(f"{api}/knowledge-bases/{kb_id}/documents").json()
        check(len(docs) == 2 and all(d["status"] == "ready" for d in docs), "两个文档都 ready", str([d["status"] for d in docs]))
        check(all(d["has_thumbnail"] for d in docs), "缩略图已生成")
        by_title = {d["title"]: d for d in docs}
        intro, manual = by_title["company_intro"], by_title["product_manual"]
        check(c.get(f"{api}/documents/{intro['id']}/thumbnail").headers["content-type"] == "image/jpeg", "缩略图可读取")
        check(c.get(f"{api}/documents/{intro['id']}/file").content[:5] == b"%PDF-", "PDF 预览可读取")
        check(len(c.get(f"{api}/knowledge-bases/{kb_id}/documents", params={"folder_id": "root"}).json()) == 1, "按根目录过滤")

        print("\n[4] 增量索引:再传一个文档,旧文档不应重算")
        with open(PDFS / "company_intro.pdf", "rb") as f1:
            r = c.post(f"{api}/knowledge-bases/{kb_id}/documents", data={"on_conflict": "auto_rename"},
                       files=[("files", ("company_intro.pdf", f1, "application/pdf"))])
        job = wait_job(c, r.json()["job_id"])
        d = job["diff_summary"]
        check(job["status"] == "succeeded" and d["added"] == 1 and d["unchanged"] == 2, "diff: 新增1 / 不变2", str(d))
        copy_id = r.json()["items"][0]["id"]
        r = c.delete(f"{api}/documents/{copy_id}")
        job = wait_job(c, r.json()["job_id"])
        check(job["status"] == "succeeded" and job["diff_summary"]["deleted"] == 1, "删除文档触发重建: deleted=1", str(job["diff_summary"]))

        print("\n[5] 对话(非流式)")
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "星河科技是哪一年成立的?"})
        j = r.json()
        check(r.status_code == 200 and "2018" in j["answer"], "库内问题答对", j.get("answer", "")[:60])
        check(len(j["citations"]) > 0, "带引用", str([(x["source"], x["page_no"]) for x in j["citations"]][:2]))
        conv_id = j["conversation_id"]
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "苹果公司2025年营收是多少?"})
        check("无法" in r.json()["answer"] or "未检索" in r.json()["answer"], "库外问题拒答", r.json()["answer"][:60])
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "知识库里有几个文档?"})
        check("2" in r.json()["answer"], "元问题走工具(统计文档数)", r.json()["answer"][:60])

        print("\n[6] 范围 scope")
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "DocPaws 使用什么做向量检索?", "folder_id": sub["id"]})
        check("FAISS" in r.json()["answer"], "文件夹范围内能答", r.json()["answer"][:50])
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "星河科技总部在哪里?", "document_id": manual["id"]})
        check("杭州" not in r.json()["answer"], "限定到不相关文件 → 不会答出别的文件的内容", r.json()["answer"][:50])

        print("\n[7] 流式 + 深度模式 + 续聊")
        ev = sse(c, {"kb_id": kb_id, "question": "星河科技大约有多少员工?"})
        types = [e["event"] for e in ev]
        fin = [e for e in ev if e["event"] == "answer_chunk" and e.get("finished")]
        check(types[0] == "meta" and len(fin) == 1, "SSE: meta 开头 / 一个 finished", str(sorted(set(types))))
        streamed = "".join(e["content"] for e in ev if e["event"] == "answer_chunk")
        check("120" in streamed, "流式拼出答案", streamed[:50])
        ev = sse(c, {"kb_id": kb_id, "question": "DocPaws 有哪两种对话模式?", "chat_mode": "deep"})
        types = {e["event"] for e in ev}
        check("thinking_chunk" in types and "answer_chunk" in types, "深度模式: 有思考过程", str(sorted(types)))
        ev = sse(c, {"kb_id": kb_id, "question": "它的价值观呢?", "conversation_id": conv_id})
        check(any(e["event"] == "answer_chunk" and e.get("finished") for e in ev), "带 conversation_id 续聊")

        print("\n[8] 会话 / 反馈 / 可解释")
        convs = c.get(f"{api}/knowledge-bases/{kb_id}/conversations").json()
        check(convs["total"] >= 4, "会话列表", f"total={convs['total']}")
        detail = c.get(f"{api}/conversations/{conv_id}").json()
        a_msg = next(m for m in detail["messages"] if m["role"] == "assistant" and m["citations"])
        check(len(detail["messages"]) == 4, "续聊后消息共 4 条", str(len(detail["messages"])))
        check(c.post(f"{api}/feedback", json={"message_id": a_msg["id"], "rating": "like"}).status_code == 200, "点赞")
        check(c.get(f"{api}/messages/{a_msg['id']}/retrieval").json()["hit_chunks"] != [], "检索记录可查")
        check(c.get(f"{api}/ops/usage").json()["total_requests"] >= 5, "用量统计", str(c.get(f"{api}/ops/usage").json()))
        check(c2.get(f"{api}/conversations/{conv_id}").status_code == 401, "他人/未登录不可看会话")

        print("\n[9] 项目 / 记忆")
        p = c.post(f"{api}/projects", json={"name": "课题A"}).json()
        check(c.patch(f"{api}/conversations/{conv_id}/project", json={"project_id": p["id"]}).status_code == 200, "会话归入项目")
        check(c.get(f"{api}/conversations", params={"project_id": p["id"]}).json()["total"] == 1, "按项目筛会话")
        m = c.post(f"{api}/memories", json={"content": "用户喜欢简短回答", "kind": "preference"}).json()
        check(len(c.get(f"{api}/memories").json()) == 1, "创建记忆")
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "星河科技哪一年完成 A 轮融资?"})
        check("2023" in r.json()["answer"], "带记忆注入仍能正常回答", r.json()["answer"][:50])
        check(c.delete(f"{api}/memories/{m['id']}").status_code == 200 and c.get(f"{api}/memories").json() == [], "删除记忆")

        print("\n[10] 文档改名 / 移动 / 删除知识库")
        r = c.patch(f"{api}/documents/{manual['id']}", json={"title": "手册改名", "folder_id": "root"})
        check(r.status_code == 200 and r.json()["folder_id"] is None, "改名 + 移到根目录(无需重建索引)")
        r = c.post(f"{api}/chat", json={"kb_id": kb_id, "question": "DocPaws 后端框架是什么?"})
        check("FastAPI" in r.json()["answer"], "改名后仍能检索到并答对", r.json()["answer"][:50])
        check(c.delete(f"{api}/knowledge-bases/{kb_id}").status_code == 200, "级联删除知识库")
        check(c.get(f"{api}/knowledge-bases").json() == [], "知识库列表为空")


if __name__ == "__main__":
    t0 = time.time()
    try:
        main_flow()
    except Exception as e:  # 流程性异常也要体现在结果里
        import traceback

        traceback.print_exc()
        results.append((False, f"流程中断: {type(e).__name__}: {e}"))
    ok = sum(1 for r, _ in results if r)
    print(f"\n==== {ok}/{len(results)} 通过  ({time.time() - t0:.0f}s) ====")
    for r, name in results:
        if not r:
            print("  ✗", name)
    sys.exit(0 if ok == len(results) else 1)
