# API Contract

Base URL: `http://127.0.0.1:8000` (local). All endpoints are under `/api/v1`
except `GET /health`. Authenticated endpoints require
`Authorization: Bearer <access_token>`.

## Health

`GET /health` → `{status, model, embedding_model, mock, database}`

## Auth

- `POST /api/v1/auth/register` `{email, password, display_name}`
  → `{access_token, token_type: "bearer", user: {id, email, display_name}}`
- `POST /api/v1/auth/login` `{email, password}` → same shape
- `GET /api/v1/auth/me` → `{id, email, display_name}`

Demo account (after running the seed script): `demo@example.com` / `demo123456`.

## Knowledge bases

- `POST /api/v1/knowledge-bases` `{name, description}` → knowledge base object
- `GET /api/v1/knowledge-bases` → `{items: [knowledge base, ...]}`
- `GET /api/v1/knowledge-bases/{id}` → knowledge base object
- `DELETE /api/v1/knowledge-bases/{id}` → `{deleted: true}`

Knowledge base object:
`{id, name, description, document_count, chunk_count, created_at, updated_at}`

## Documents

- `POST /api/v1/knowledge-bases/{id}/documents` multipart form, field `file`
  (PDF / DOCX / MD / TXT) → document object; ingestion runs asynchronously,
  poll the list endpoint until `status` is `ready` or `failed`.
- `GET /api/v1/knowledge-bases/{id}/documents` → `{items: [document, ...]}`
- `DELETE /api/v1/documents/{id}` → `{deleted: true}`

Document object:
`{id, knowledge_base_id, filename, content_type, size_bytes, status,
chunk_count, error, created_at}` where status is one of
`pending | processing | ready | failed`.

## Retrieval debug

- `POST /api/v1/knowledge-bases/{id}/search` `{query, top_k}`
  → `{results: [source, ...]}`

Source object:
`{index, document_id, filename, page, chunk_id, score, snippet}`
(`page` may be null for non-PDF files.)

## Conversations

- `POST /api/v1/conversations` `{knowledge_base_id, title?}` → conversation
- `GET /api/v1/conversations?knowledge_base_id={id}` → `{items: [...]}`
- `GET /api/v1/conversations/{id}` → conversation + `messages`
- `DELETE /api/v1/conversations/{id}` → `{deleted: true}`

Message object: `{id, role, content, sources, created_at}` where `sources`
is a list of source objects (empty for user messages).

## Chat (streaming)

`POST /api/v1/chat/stream` `{knowledge_base_id, conversation_id?, message}`

Server-Sent Events, in order:

```
event: meta     data: {"conversation_id": "...", "model": "..."}
event: sources  data: {"sources": [source, ...]}
event: delta    data: {"content": "partial text"}
event: done     data: {"conversation_id": "...", "message_id": "..."}
event: error    data: {"message": "..."}
```

The assistant answer cites sources inline as `[1]`, `[2]`, matching the
`index` field of the sources event. When nothing relevant is found, the
answer says the knowledge base does not contain the information instead of
hallucinating.
