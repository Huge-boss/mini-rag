"""
鉴权测试:不调用 LLM(只有上传 PDF 会调一次 Embedding)。

    cd mini-rag
    .venv\\Scripts\\python.exe tests\\authz.py

两部分:
  A. 遍历后端的【每一条】路由,不带 cookie 访问 → 必须 401(登录/注册/健康检查除外)
  B. 用户 B 去访问/修改/删除用户 A 的每一种资源 → 必须被拒(403 或 404),并且 B 的列表里看不到 A 的数据
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="mini-rag-authz-")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402

API = "/api/v1"
PUBLIC = {"/auth/register", "/auth/login", "/auth/logout"}
results: list[bool] = []


def check(ok: bool, name: str, extra: str = "") -> None:
    results.append(ok)
    if not ok or extra:
        print(f"  {'✓' if ok else '✗'} {name}  {extra}")


def denied(r) -> bool:
    return r.status_code in (403, 404)


def part_a_unauthenticated() -> None:
    print("\n[A] 未登录访问每条路由")
    anon = TestClient(main.app)
    n = 0
    for full_path, methods in main.app.openapi()["paths"].items():  # OpenAPI 清单 = 全部对外接口
        if not full_path.startswith(API):
            continue
        path = full_path[len(API):]
        if path in PUBLIC:
            continue
        url = API + path.replace("{", "").replace("}", "")  # {kb_id} -> kb_id,当作一个普通 id
        for method in methods:
            r = anon.request(method.upper(), url, json={} if method in ("post", "patch", "put") else None)
            ok = r.status_code == 401
            n += 1
            check(ok, f"{method.upper()} {path}", f"→ {r.status_code}(应为 401)" if not ok else "")
    print(f"  共检查 {n} 个接口,未登录全部应返回 401")


def part_b_cross_user() -> None:
    print("\n[B] 用户 B 越权访问用户 A 的资源")
    a, b = TestClient(main.app), TestClient(main.app)
    a.post(f"{API}/auth/register", json={"email": "a@x.com", "password": "password-a1"})
    b.post(f"{API}/auth/register", json={"email": "b@x.com", "password": "password-b1"})

    # —— A 创建全套资源 ——
    kb = a.post(f"{API}/knowledge-bases", json={"name": "A的库"}).json()["id"]
    empty_kb = a.post(f"{API}/knowledge-bases", json={"name": "A的空库"}).json()["id"]
    folder = a.post(f"{API}/knowledge-bases/{kb}/folders", json={"name": "F"}).json()["id"]
    with open(ROOT / "eval" / "fixtures" / "pdfs" / "company_intro.pdf", "rb") as fh:
        up = a.post(f"{API}/knowledge-bases/{kb}/documents", files=[("files", ("a.pdf", fh, "application/pdf"))]).json()
    doc, job = up["items"][0]["id"], up["job_id"]
    project = a.post(f"{API}/projects", json={"name": "A的项目"}).json()["id"]
    memory = a.post(f"{API}/memories", json={"content": "A的秘密偏好"}).json()["id"]
    # 空知识库提问不会调用 LLM,但会产生会话和助手消息 —— 正好拿来测会话/反馈
    chat = a.post(f"{API}/chat", json={"kb_id": empty_kb, "question": "hi"}).json()
    conv, msg = chat["conversation_id"], chat["message_id"]
    check(all([kb, folder, doc, job, project, memory, conv, msg]), "A 的资源创建成功")

    b_kb = b.post(f"{API}/knowledge-bases", json={"name": "B的库"}).json()["id"]
    b_conv = b.post(f"{API}/chat", json={"kb_id": b_kb, "question": "hi"}).json()["conversation_id"]

    attacks = [  # (名称, 请求)
        ("读 A 的知识库", b.get(f"{API}/knowledge-bases/{kb}")),
        ("改 A 的知识库", b.patch(f"{API}/knowledge-bases/{kb}", json={"name": "hack"})),
        ("删 A 的知识库", b.delete(f"{API}/knowledge-bases/{kb}")),
        ("列 A 的文件夹", b.get(f"{API}/knowledge-bases/{kb}/folders")),
        ("在 A 的库建文件夹", b.post(f"{API}/knowledge-bases/{kb}/folders", json={"name": "x"})),
        ("改 A 的文件夹", b.patch(f"{API}/knowledge-bases/{kb}/folders/{folder}", json={"name": "x"})),
        ("删 A 的文件夹", b.delete(f"{API}/knowledge-bases/{kb}/folders/{folder}")),
        ("列 A 的文档", b.get(f"{API}/knowledge-bases/{kb}/documents")),
        ("向 A 的库上传", b.post(f"{API}/knowledge-bases/{kb}/documents",
                              files=[("files", ("x.pdf", b"%PDF-1.4 x", "application/pdf"))])),
        ("读 A 的文档", b.get(f"{API}/documents/{doc}")),
        ("读 A 的 PDF 文件", b.get(f"{API}/documents/{doc}/file")),
        ("读 A 的缩略图", b.get(f"{API}/documents/{doc}/thumbnail")),
        ("改 A 的文档", b.patch(f"{API}/documents/{doc}", json={"title": "hack"})),
        ("删 A 的文档", b.delete(f"{API}/documents/{doc}")),
        ("读 A 的索引任务", b.get(f"{API}/index-jobs/{job}")),
        ("读 A 的索引状态", b.get(f"{API}/knowledge-bases/{kb}/index-status")),
        ("重建 A 的索引", b.post(f"{API}/knowledge-bases/{kb}/reindex")),
        ("列 A 库下的会话", b.get(f"{API}/knowledge-bases/{kb}/conversations")),
        ("读 A 的会话", b.get(f"{API}/conversations/{conv}")),
        ("删 A 的会话", b.delete(f"{API}/conversations/{conv}")),
        ("读 A 会话的检索记录", b.get(f"{API}/conversations/{conv}/retrieval-runs")),
        ("在 A 的库提问", b.post(f"{API}/chat", json={"kb_id": kb, "question": "hi"})),
        ("接着 A 的会话提问", b.post(f"{API}/chat", json={"kb_id": b_kb, "question": "hi", "conversation_id": conv})),
        ("用 A 的项目提问", b.post(f"{API}/chat", json={"kb_id": b_kb, "question": "hi", "project_id": project})),
        ("限定到 A 的文件夹", b.post(f"{API}/chat", json={"kb_id": b_kb, "question": "hi", "folder_id": folder})),
        ("限定到 A 的文档", b.post(f"{API}/chat", json={"kb_id": b_kb, "question": "hi", "document_id": doc})),
        ("给 A 的回答点赞", b.post(f"{API}/feedback", json={"message_id": msg, "rating": "like"})),
        ("把自己会话挂到 A 的项目", b.patch(f"{API}/conversations/{b_conv}/project", json={"project_id": project})),
        ("把 A 的会话挂到自己项目", b.patch(f"{API}/conversations/{conv}/project", json={"project_id": None})),
        ("改 A 的项目", b.patch(f"{API}/projects/{project}", json={"name": "hack"})),
        ("删 A 的项目", b.delete(f"{API}/projects/{project}")),
        ("删 A 的记忆", b.delete(f"{API}/memories/{memory}")),
        ("往 A 的项目写记忆", b.post(f"{API}/memories", json={"content": "x", "project_id": project})),
    ]
    for name, r in attacks:
        check(denied(r), f"B {name}", f"→ {r.status_code}(应为 403/404)" if not denied(r) else "")

    print("\n  列表隔离:B 的各类列表里不能出现 A 的数据")
    check(kb not in {x["id"] for x in b.get(f"{API}/knowledge-bases").json()}, "知识库列表")
    check(project not in {x["id"] for x in b.get(f"{API}/projects").json()}, "项目列表")
    check(memory not in {x["id"] for x in b.get(f"{API}/memories").json()}, "记忆列表")
    check(conv not in {x["id"] for x in b.get(f"{API}/conversations?page_size=100").json()["items"]}, "会话列表")

    print("\n  复核:A 的资源毫发无损")
    check(a.get(f"{API}/knowledge-bases/{kb}").json()["name"] == "A的库", "知识库名称未被篡改")
    check(a.get(f"{API}/documents/{doc}").status_code == 200, "文档仍在")
    check(a.get(f"{API}/documents/{doc}").json()["title"] == "a", "文档名未被篡改")
    check(a.get(f"{API}/conversations/{conv}").status_code == 200, "会话仍在")
    check(any(m["id"] == memory for m in a.get(f"{API}/memories").json()), "记忆仍在")
    check(any(p["id"] == project for p in a.get(f"{API}/projects").json()), "项目仍在")

    print("\n  凭据与会话")
    check(TestClient(main.app).post(f"{API}/auth/login", json={"email": "a@x.com", "password": "wrong-pass1"}).status_code == 401,
          "错误密码登录被拒")
    check(b.post(f"{API}/auth/register", json={"email": "c@x.com", "password": "short"}).status_code == 400,
          "过短密码被拒")
    c = TestClient(main.app)
    c.post(f"{API}/auth/register", json={"email": "c1@x.com", "password": "password-c1", "username": "same"})
    r = TestClient(main.app).post(f"{API}/auth/register", json={"email": "c2@x.com", "password": "password-c2", "username": "same"})
    check(r.status_code == 409, "用户名重复被拒", f"→ {r.status_code}")
    a.post(f"{API}/auth/logout")
    check(a.get(f"{API}/users/me").status_code == 401, "登出后会话失效")


if __name__ == "__main__":
    with TestClient(main.app):  # 触发 lifespan(建表)
        part_a_unauthenticated()
        part_b_cross_user()
    ok = sum(results)
    print(f"\n==== 鉴权测试 {ok}/{len(results)} 通过 ====")
    sys.exit(0 if ok == len(results) else 1)
