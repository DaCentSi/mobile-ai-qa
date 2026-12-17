/// 文件职责：主页 —— 知识库列表（新建 / 删除 / 进入）。
///
/// 一个"知识库"就是一组文档的集合（比如"产品手册""公司制度"）。
/// 提问时只在选中的知识库里检索，所以不同主题的文档建议分开建库。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/models.dart';
import '../providers/providers.dart';
import '../widgets/health_indicator.dart';
import '../widgets/settings_dialog.dart';
import 'kb_detail_screen.dart';

class HomeScreen extends ConsumerWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final kbs = ref.watch(knowledgeBasesProvider);
    final user = ref.watch(authProvider).user;

    return Scaffold(
      appBar: AppBar(
        title: const Text('我的知识库'),
        actions: [
          const HealthIndicator(compact: true),
          IconButton(
            icon: const Icon(Icons.settings),
            tooltip: '服务器设置',
            onPressed: () => showSettingsDialog(context),
          ),
          PopupMenuButton<String>(
            tooltip: user?.label ?? '账号',
            onSelected: (value) {
              if (value == 'logout') {
                ref.read(authProvider.notifier).logout();
              }
            },
            itemBuilder: (_) => [
              PopupMenuItem(
                enabled: false,
                child: Text(user?.email ?? ''),
              ),
              const PopupMenuItem(value: 'logout', child: Text('退出登录')),
            ],
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _showCreateDialog(context, ref),
        icon: const Icon(Icons.add),
        label: const Text('新建知识库'),
      ),
      body: RefreshIndicator(
        onRefresh: () async => ref.invalidate(knowledgeBasesProvider),
        child: kbs.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (e, _) => _ErrorView(
            message: '$e',
            onRetry: () => ref.invalidate(knowledgeBasesProvider),
          ),
          data: (items) {
            if (items.isEmpty) {
              return ListView(
                children: const [
                  SizedBox(height: 160),
                  Icon(Icons.library_books_outlined, size: 64),
                  SizedBox(height: 16),
                  Center(child: Text('还没有知识库')),
                  SizedBox(height: 8),
                  Center(child: Text('点右下角新建一个，然后上传文档开始提问')),
                ],
              );
            }
            return ListView.builder(
              padding: const EdgeInsets.fromLTRB(12, 12, 12, 96),
              itemCount: items.length,
              itemBuilder: (context, i) => _KbCard(kb: items[i]),
            );
          },
        ),
      ),
    );
  }

  Future<void> _showCreateDialog(BuildContext context, WidgetRef ref) async {
    final nameController = TextEditingController();
    final descController = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('新建知识库'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: nameController,
              autofocus: true,
              decoration: const InputDecoration(
                labelText: '名称',
                hintText: '例如：产品手册',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: descController,
              decoration: const InputDecoration(
                labelText: '描述（可选）',
                border: OutlineInputBorder(),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('创建'),
          ),
        ],
      ),
    );
    if (ok != true || nameController.text.trim().isEmpty) return;
    try {
      await ref.read(apiClientProvider).createKnowledgeBase(
            nameController.text.trim(),
            descController.text.trim(),
          );
      ref.invalidate(knowledgeBasesProvider);
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('$e')));
      }
    }
  }
}

class _KbCard extends ConsumerWidget {
  const _KbCard({required this.kb});

  final KnowledgeBase kb;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    return Card(
      child: ListTile(
        leading: CircleAvatar(
          backgroundColor: theme.colorScheme.primaryContainer,
          child: const Icon(Icons.menu_book),
        ),
        title: Text(kb.name),
        subtitle: Text(
          [
            if (kb.description.isNotEmpty) kb.description,
            '${kb.documentCount} 个文档 · ${kb.chunkCount} 个文本片段',
          ].join('\n'),
        ),
        isThreeLine: kb.description.isNotEmpty,
        trailing: IconButton(
          icon: const Icon(Icons.delete_outline),
          tooltip: '删除知识库',
          onPressed: () => _confirmDelete(context, ref),
        ),
        onTap: () => Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => KbDetailScreen(kb: kb),
          ),
        ),
      ),
    );
  }

  Future<void> _confirmDelete(BuildContext context, WidgetRef ref) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('删除「${kb.name}」？'),
        content: const Text('知识库里的文档和对话记录会一起删除，无法恢复。'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('删除'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(apiClientProvider).deleteKnowledgeBase(kb.id);
      ref.invalidate(knowledgeBasesProvider);
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('$e')));
      }
    }
  }
}

class _ErrorView extends StatelessWidget {
  const _ErrorView({required this.message, required this.onRetry});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return ListView(
      children: [
        const SizedBox(height: 140),
        const Icon(Icons.cloud_off, size: 56),
        const SizedBox(height: 16),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 32),
          child: Text(message, textAlign: TextAlign.center),
        ),
        const SizedBox(height: 16),
        Center(
          child: FilledButton(onPressed: onRetry, child: const Text('重试')),
        ),
      ],
    );
  }
}
