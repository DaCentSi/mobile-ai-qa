/// 数据模型 JSON 解析测试：字段与 docs/API.md 对齐，缺失/类型差异不崩溃。
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_ai_qa/models/models.dart';

void main() {
  test('Health 解析', () {
    final h = Health.fromJson({
      'status': 'ok',
      'model': 'deepseek-chat',
      'embedding_model': 'text-embedding-v4',
      'mock': false,
      'database': 'postgres',
    });
    expect(h.model, 'deepseek-chat');
    expect(h.mock, isFalse);
  });

  test('AuthResult 解析', () {
    final r = AuthResult.fromJson({
      'access_token': 'tok123',
      'token_type': 'bearer',
      'user': {'id': 'u1', 'email': 'demo@example.com', 'display_name': '演示'},
    });
    expect(r.accessToken, 'tok123');
    expect(r.user.label, '演示');
  });

  test('KnowledgeBase 解析与计数', () {
    final kb = KnowledgeBase.fromJson({
      'id': 'kb1',
      'name': '产品手册',
      'description': 'desc',
      'document_count': 3,
      'chunk_count': 128,
      'created_at': '2026-12-17T10:00:00Z',
      'updated_at': '2026-12-17T11:00:00Z',
    });
    expect(kb.documentCount, 3);
    expect(kb.chunkCount, 128);
  });

  test('KbDocument 状态映射与大小格式化', () {
    final doc = KbDocument.fromJson({
      'id': 'd1',
      'knowledge_base_id': 'kb1',
      'filename': 'a.pdf',
      'content_type': 'application/pdf',
      'size_bytes': 2048,
      'status': 'processing',
      'chunk_count': 0,
      'error': null,
      'created_at': '2026-12-17T10:00:00Z',
    });
    expect(doc.status, DocumentStatus.processing);
    expect(doc.isIngesting, isTrue);
    expect(doc.statusLabel, '解析中');
    expect(doc.sizeLabel, '2.0 KB');
  });

  test('Source 页码可为 null（非 PDF）', () {
    final s = Source.fromJson({
      'index': 1,
      'document_id': 'd1',
      'filename': 'notes.md',
      'page': null,
      'chunk_id': 'c1',
      'score': 0.87,
      'snippet': '片段内容',
    });
    expect(s.page, isNull);
    expect(s.score, closeTo(0.87, 0.001));
  });

  test('ChatMessage 带引用来源解析', () {
    final m = ChatMessage.fromJson({
      'id': 'm1',
      'role': 'assistant',
      'content': '答案 [1]',
      'sources': [
        {
          'index': 1,
          'document_id': 'd1',
          'filename': 'a.pdf',
          'page': 3,
          'chunk_id': 'c1',
          'score': 0.9,
          'snippet': '原文',
        },
      ],
      'created_at': '2026-12-17T10:00:00Z',
    });
    expect(m.isUser, isFalse);
    expect(m.sources.single.page, 3);
  });

  test('字段缺失时防御性降级不崩溃', () {
    final kb = KnowledgeBase.fromJson({'id': 42});
    expect(kb.id, '42');
    expect(kb.name, '');
    expect(kb.documentCount, 0);
  });
}
