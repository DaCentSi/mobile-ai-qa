/// Widget 冒烟测试：登录页能渲染、演示账号按钮存在、引用来源能展开。
/// 健康状态用 override 注入假数据，测试不依赖真实后端。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_ai_qa/models/models.dart';
import 'package:mobile_ai_qa/providers/providers.dart';
import 'package:mobile_ai_qa/screens/login_screen.dart';
import 'package:mobile_ai_qa/services/storage.dart';
import 'package:mobile_ai_qa/widgets/message_bubble.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('登录页渲染：标题、演示账号、健康状态', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final storage = await AppStorage.create();

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          storageProvider.overrideWithValue(storage),
          healthProvider.overrideWith(
            (ref) async => const Health(
              status: 'ok',
              model: 'mock',
              embeddingModel: 'mock',
              mock: true,
              database: 'postgres',
            ),
          ),
        ],
        child: const MaterialApp(home: LoginScreen()),
      ),
    );
    await tester.pump();

    expect(find.text('知识库问答'), findsOneWidget);
    expect(find.text('填充演示账号 demo@example.com'), findsOneWidget);
    expect(find.textContaining('Mock 演示模型'), findsOneWidget);

    // 点演示账号按钮应自动填充邮箱密码。
    await tester.tap(find.text('填充演示账号 demo@example.com'));
    await tester.pump();
    expect(find.text('demo@example.com'), findsOneWidget);
  });

  testWidgets('AI 消息气泡渲染 Markdown 和引用来源', (tester) async {
    const message = ChatMessage(
      id: 'm1',
      role: 'assistant',
      content: '这是**答案** [1]',
      sources: [
        Source(
          index: 1,
          documentId: 'd1',
          filename: '手册.pdf',
          page: 3,
          chunkId: 'c1',
          score: 0.9,
          snippet: '原文片段内容',
        ),
      ],
    );

    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(body: MessageBubble(message: message)),
      ),
    );
    await tester.pump();

    expect(find.textContaining('引用来源（1）'), findsOneWidget);
    await tester.tap(find.textContaining('引用来源（1）'));
    await tester.pumpAndSettle();
    expect(find.textContaining('手册.pdf'), findsOneWidget);
    expect(find.textContaining('第 3 页'), findsOneWidget);
    expect(find.textContaining('原文片段内容'), findsOneWidget);
  });
}
