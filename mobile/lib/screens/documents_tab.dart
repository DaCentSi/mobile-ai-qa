/// 文件职责：知识库详情页的「文档」标签 —— 上传、状态、删除。
///
/// 文档上传后后端是异步处理的：解析文本 → 切分片段 → 向量化入库，
/// 状态会经历 pending（排队）→ processing（解析中）→ ready / failed。
/// 所以这里每 3 秒自动刷新一次列表，直到没有文档处于处理中为止；
/// 状态变 ready 后才能在问答里被检索到。
library;

import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/models.dart';
import '../providers/providers.dart';

class DocumentsTab extends ConsumerStatefulWidget {
  const DocumentsTab({super.key, required this.kb});

  final KnowledgeBase kb;

  @override
  ConsumerState<DocumentsTab> createState() => _DocumentsTabState();
}

class _DocumentsTabState extends ConsumerState<DocumentsTab> {
  Timer? _pollTimer;
  bool _uploading = false;

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  /// 有文档在处理中就每 3 秒轮询一次，全部完成后自动停。
  void _syncPolling(List<KbDocument> docs) {
    final ingesting = docs.any((d) => d.isIngesting);
    if (ingesting && _pollTimer == null) {
      _pollTimer = Timer.periodic(const Duration(seconds: 3), (_) {
        if (mounted) ref.invalidate(documentsProvider(widget.kb.id));
      });
    } else if (!ingesting) {
      _pollTimer?.cancel();
      _pollTimer = null;
    }
  }

  Future<void> _upload() async {
    // withData: true 直接拿到文件字节，三端（iOS/Android/macOS）行为一致，
    // 不用处理各平台文件路径权限的差异。代价是大文件会占内存，演示够用。
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['pdf', 'docx', 'md', 'txt'],
      withData: true,
    );
    final file = result?.files.single;
    if (file == null || file.bytes == null) return;

    setState(() => _uploading = true);
    try {
      await ref.read(apiClientProvider).uploadDocument(
            widget.kb.id,
            filename: file.name,
            bytes: file.bytes!,
          );
      ref.invalidate(documentsProvider(widget.kb.id));
      ref.invalidate(knowledgeBasesProvider);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('上传成功，后端正在解析入库…')),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('上传失败：$e')));
      }
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final docs = ref.watch(documentsProvider(widget.kb.id));
    // 列表变化时同步轮询开关（build 里只做状态同步，不直接 setState）。
    docs.whenData(_syncPolling);

    return Scaffold(
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _uploading ? null : _upload,
        icon: _uploading
            ? const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : const Icon(Icons.upload_file),
        label: Text(_uploading ? '上传中…' : '上传文档'),
      ),
      body: RefreshIndicator(
        onRefresh: () async => ref.invalidate(documentsProvider(widget.kb.id)),
        child: docs.when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (e, _) => ListView(
            children: [
              const SizedBox(height: 140),
              const Icon(Icons.cloud_off, size: 56),
              const SizedBox(height: 16),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 32),
                child: Text('$e', textAlign: TextAlign.center),
              ),
            ],
          ),
          data: (items) {
            if (items.isEmpty) {
              return ListView(
                children: const [
                  SizedBox(height: 140),
                  Icon(Icons.description_outlined, size: 64),
                  SizedBox(height: 16),
                  Center(child: Text('还没有文档')),
                  SizedBox(height: 8),
                  Center(child: Text('支持 PDF / Word（docx）/ Markdown / TXT')),
                  SizedBox(height: 4),
                  Center(child: Text('上传后等状态变成「已就绪」，就能去问答了')),
                ],
              );
            }
            return ListView.builder(
              padding: const EdgeInsets.fromLTRB(12, 12, 12, 96),
              itemCount: items.length,
              itemBuilder: (context, i) =>
                  _DocumentCard(kbId: widget.kb.id, doc: items[i]),
            );
          },
        ),
      ),
    );
  }
}

class _DocumentCard extends ConsumerWidget {
  const _DocumentCard({required this.kbId, required this.doc});

  final String kbId;
  final KbDocument doc;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final (chipColor, chipIcon) = switch (doc.status) {
      DocumentStatus.ready => (Colors.green, Icons.check_circle),
      DocumentStatus.failed => (Colors.red, Icons.error),
      DocumentStatus.processing => (Colors.orange, Icons.hourglass_top),
      DocumentStatus.pending => (Colors.grey, Icons.schedule),
      DocumentStatus.unknown => (Colors.grey, Icons.help_outline),
    };

    return Card(
      child: ListTile(
        leading: const Icon(Icons.description_outlined, size: 32),
        title: Text(doc.filename, maxLines: 1, overflow: TextOverflow.ellipsis),
        subtitle: Text(
          [
            '${doc.sizeLabel} · ${doc.chunkCount} 个片段',
            if (doc.status == DocumentStatus.failed &&
                (doc.error?.isNotEmpty ?? false))
              '失败原因：${doc.error}',
          ].join('\n'),
          style: doc.status == DocumentStatus.failed
              ? TextStyle(color: theme.colorScheme.error)
              : null,
        ),
        isThreeLine: doc.status == DocumentStatus.failed,
        trailing: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Chip(
              avatar: doc.isIngesting
                  ? const SizedBox(
                      width: 14,
                      height: 14,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : Icon(chipIcon, size: 16, color: chipColor),
              label: Text(doc.statusLabel),
              visualDensity: VisualDensity.compact,
            ),
            IconButton(
              icon: const Icon(Icons.delete_outline),
              tooltip: '删除文档',
              onPressed: () => _confirmDelete(context, ref),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _confirmDelete(BuildContext context, WidgetRef ref) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text('删除「${doc.filename}」？'),
        content: const Text('文档和它的向量片段会一起删除，之后问答将检索不到它。'),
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
      await ref.read(apiClientProvider).deleteDocument(doc.id);
      ref.invalidate(documentsProvider(kbId));
      ref.invalidate(knowledgeBasesProvider);
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('$e')));
      }
    }
  }
}
