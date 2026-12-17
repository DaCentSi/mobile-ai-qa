/// 文件职责：知识库详情页外壳 —— 「文档」和「问答」两个标签页。
library;

import 'package:flutter/material.dart';

import '../models/models.dart';
import 'chat_tab.dart';
import 'documents_tab.dart';

class KbDetailScreen extends StatelessWidget {
  const KbDetailScreen({super.key, required this.kb});

  final KnowledgeBase kb;

  @override
  Widget build(BuildContext context) {
    return DefaultTabController(
      length: 2,
      child: Scaffold(
        appBar: AppBar(
          title: Text(kb.name, maxLines: 1, overflow: TextOverflow.ellipsis),
          bottom: const TabBar(
            tabs: [
              Tab(icon: Icon(Icons.description_outlined), text: '文档'),
              Tab(icon: Icon(Icons.question_answer_outlined), text: '问答'),
            ],
          ),
        ),
        body: TabBarView(
          children: [
            DocumentsTab(kb: kb),
            ChatTab(kb: kb),
          ],
        ),
      ),
    );
  }
}
