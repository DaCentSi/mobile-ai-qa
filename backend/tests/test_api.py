"""后端自动化测试：SQLite lite 模式 + Mock 模型，不联网、不需要 Docker。

覆盖：注册登录、知识库归属隔离、上传入库、检索、PDF 页码、
流式问答（SSE 事件顺序 + 引用 + 历史持久化）、无相关资料时防瞎编。
运行：cd backend && python -m pytest -q
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app.chunking import chunk_pages
from app.config import Settings
from app.embeddings import MockEmbedder
from app.main import create_app

SAMPLE_TEXT = (
    "蓝牙连接频繁断开的常见原因是监督超时 supervision timeout 配置不当，"
    "以及信号强度 RSSI 低于 -85 dBm。\n\n"
    "Wi-Fi 配网失败通常是手机连接了 5GHz 频段，而设备只支持 2.4GHz，"
    "或者路由器 DHCP 地址池耗尽。\n\n"
    "Modbus 通信超时应检查波特率、校验位和 RS-485 终端电阻。"
)


@pytest.fixture()
def client(tmp_path):
    settings = Settings(
        ai_provider="mock",
        embedding_provider="mock",
        database_url=f"sqlite:///{tmp_path}/test.db",
        upload_dir=str(tmp_path / "uploads"),
        jwt_secret="test-secret",
        retrieval_score_threshold=0.15,
        _env_file=None,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def register(client, email="alice@example.com", password="secret123"):
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": "Alice"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def make_kb_with_doc(client, token):
    headers = auth_headers(token)
    kb = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "IoT 手册", "description": "test"},
        headers=headers,
    ).json()
    resp = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/documents",
        files={"file": ("manual.txt", SAMPLE_TEXT.encode(), "text/plain")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return kb, resp.json()


def parse_sse(text):
    events = []
    for block in text.strip().split("\n\n"):
        event, data = None, None
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if event:
            events.append((event, data))
    return events


# --- unit-level ---------------------------------------------------------------
def test_chunking_respects_size_and_keeps_page():
    long_text = "\n\n".join(f"第{i}段。" + "内容填充。" * 60 for i in range(6))
    chunks = chunk_pages([(3, long_text)], chunk_size=900, overlap=120)
    assert len(chunks) >= 3
    assert all(len(c.content) <= 900 for c in chunks)
    assert all(c.page == 3 for c in chunks)


def test_mock_embedding_related_beats_unrelated():
    embedder = MockEmbedder(1024)
    query, related, unrelated = embedder.embed_texts(
        [
            "蓝牙断开 supervision timeout",
            "蓝牙连接断开与监督超时 supervision timeout 有关",
            "如何做番茄炒鸡蛋，先打鸡蛋再切番茄",
        ]
    )
    cosine = lambda a, b: sum(x * y for x, y in zip(a, b))  # noqa: E731
    assert cosine(query, related) > cosine(query, unrelated)
    assert abs(cosine(query, query) - 1.0) < 1e-6


# --- auth ---------------------------------------------------------------------
def test_auth_flow(client):
    body = register(client)
    token = body["access_token"]
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == "alice@example.com"

    me = client.get("/api/v1/auth/me", headers=auth_headers(token))
    assert me.status_code == 200
    assert me.json()["display_name"] == "Alice"

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "secret123"},
    )
    assert login.status_code == 200

    wrong = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "wrong-password"},
    )
    assert wrong.status_code == 401

    duplicate = client.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.com", "password": "secret123"},
    )
    assert duplicate.status_code == 409

    assert client.get("/api/v1/knowledge-bases").status_code == 401
    assert (
        client.get(
            "/api/v1/knowledge-bases", headers=auth_headers("not-a-token")
        ).status_code
        == 401
    )


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "sqlite"
    assert body["mock"] is True


# --- knowledge bases / documents ----------------------------------------------
def test_kb_crud_and_ownership_isolation(client):
    alice = register(client)["access_token"]
    bob = register(client, "bob@example.com")["access_token"]

    kb, _doc = make_kb_with_doc(client, alice)
    headers_a, headers_b = auth_headers(alice), auth_headers(bob)

    listed = client.get("/api/v1/knowledge-bases", headers=headers_a).json()
    assert [item["id"] for item in listed["items"]] == [kb["id"]]
    assert listed["items"][0]["document_count"] == 1
    assert listed["items"][0]["chunk_count"] >= 1

    # Bob cannot see, search, upload to, or delete Alice's knowledge base.
    assert client.get(f"/api/v1/knowledge-bases/{kb['id']}", headers=headers_b).status_code == 404
    assert client.get("/api/v1/knowledge-bases", headers=headers_b).json()["items"] == []
    assert (
        client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/search",
            json={"query": "蓝牙"},
            headers=headers_b,
        ).status_code
        == 404
    )
    assert client.delete(f"/api/v1/knowledge-bases/{kb['id']}", headers=headers_b).status_code == 404

    assert client.delete(f"/api/v1/knowledge-bases/{kb['id']}", headers=headers_a).json() == {
        "deleted": True
    }
    assert client.get(f"/api/v1/knowledge-bases/{kb['id']}", headers=headers_a).status_code == 404


def test_upload_txt_ingests_and_search_finds_it(client):
    token = register(client)["access_token"]
    kb, doc = make_kb_with_doc(client, token)
    headers = auth_headers(token)

    docs = client.get(
        f"/api/v1/knowledge-bases/{kb['id']}/documents", headers=headers
    ).json()["items"]
    assert len(docs) == 1
    # BackgroundTasks run before TestClient returns, so ingestion is done.
    assert docs[0]["status"] == "ready", docs[0]
    assert docs[0]["chunk_count"] >= 1
    assert docs[0]["error"] is None

    results = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/search",
        json={"query": "蓝牙为什么频繁断开 supervision timeout", "top_k": 3},
        headers=headers,
    ).json()["results"]
    assert results
    assert results[0]["index"] == 1
    assert results[0]["filename"] == "manual.txt"
    assert results[0]["page"] is None
    assert "蓝牙" in results[0]["snippet"]
    assert "content" not in results[0]  # internal field must not leak

    bad = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/documents",
        files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
        headers=headers,
    )
    assert bad.status_code == 400

    assert client.delete(f"/api/v1/documents/{doc['id']}", headers=headers).json() == {
        "deleted": True
    }
    after = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/search",
        json={"query": "蓝牙断开"},
        headers=headers,
    ).json()["results"]
    assert after == []


def test_upload_pdf_keeps_page_number(client):
    import fitz

    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "BLE supervision timeout causes disconnects.")
    buffer = io.BytesIO(pdf.tobytes())

    token = register(client)["access_token"]
    headers = auth_headers(token)
    kb = client.post(
        "/api/v1/knowledge-bases", json={"name": "PDF KB"}, headers=headers
    ).json()
    resp = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/documents",
        files={"file": ("guide.pdf", buffer.getvalue(), "application/pdf")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    results = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/search",
        json={"query": "supervision timeout disconnect"},
        headers=headers,
    ).json()["results"]
    assert results and results[0]["page"] == 1


# --- chat -----------------------------------------------------------------------
def test_chat_stream_with_sources_and_persistence(client):
    token = register(client)["access_token"]
    kb, _doc = make_kb_with_doc(client, token)
    headers = auth_headers(token)

    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={"knowledge_base_id": kb["id"], "message": "蓝牙为什么频繁断开？"},
        headers=headers,
    ) as resp:
        assert resp.status_code == 200
        events = parse_sse("".join(resp.iter_text()))

    kinds = [kind for kind, _ in events]
    assert kinds[0] == "meta"
    assert kinds[1] == "sources"
    assert "delta" in kinds
    assert kinds[-1] == "done"

    sources = events[1][1]["sources"]
    assert sources and sources[0]["filename"] == "manual.txt"
    answer = "".join(data["content"] for kind, data in events if kind == "delta")
    assert "[1]" in answer
    assert "蓝牙" in answer

    conversation_id = events[0][1]["conversation_id"]
    detail = client.get(
        f"/api/v1/conversations/{conversation_id}", headers=headers
    ).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][0]["sources"] == []
    assert detail["messages"][1]["sources"][0]["index"] == 1

    listed = client.get(
        f"/api/v1/conversations?knowledge_base_id={kb['id']}", headers=headers
    ).json()["items"]
    assert [c["id"] for c in listed] == [conversation_id]

    # Follow-up in the same conversation appends history.
    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={
            "knowledge_base_id": kb["id"],
            "conversation_id": conversation_id,
            "message": "Wi-Fi 配网失败怎么办？",
        },
        headers=headers,
    ) as resp:
        events2 = parse_sse("".join(resp.iter_text()))
    assert events2[-1][0] == "done"
    detail = client.get(
        f"/api/v1/conversations/{conversation_id}", headers=headers
    ).json()
    assert len(detail["messages"]) == 4


def test_chat_no_relevant_source_says_not_found(client):
    token = register(client)["access_token"]
    kb, _doc = make_kb_with_doc(client, token)
    headers = auth_headers(token)

    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={"knowledge_base_id": kb["id"], "message": "番茄炒鸡蛋怎么做才好吃？"},
        headers=headers,
    ) as resp:
        events = parse_sse("".join(resp.iter_text()))

    sources = next(data["sources"] for kind, data in events if kind == "sources")
    answer = "".join(data["content"] for kind, data in events if kind == "delta")
    assert sources == []
    assert "没有找到" in answer
    assert events[-1][0] == "done"
