/// 文件职责：聊天消息气泡 + 引用来源列表。
///
/// 引用展示为什么重要：知识库问答和普通聊天的核心区别就是"回答有出处"。
/// 后端在回答正文里用 [1][2] 标注引用编号，同时通过 SSE 的 sources
/// 事件把每条引用对应的文档名、页码、相关度和原文片段发过来。
/// 这里把它们渲染在回答下方，点开能看到原文片段，方便核对 AI 有没有瞎编。
library;

import 'package:flutter/material.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';

import '../models/models.dart';

class MessageBubble extends StatelessWidget {
  const MessageBubble({super.key, required this.message});

  final ChatMessage message;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isUser = message.isUser;

    final bubble = Container(
      constraints: BoxConstraints(
        maxWidth: MediaQuery.sizeOf(context).width * 0.85,
      ),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: isUser
            ? theme.colorScheme.primaryContainer
            : theme.colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.only(
          topLeft: const Radius.circular(16),
          topRight: const Radius.circular(16),
          bottomLeft: Radius.circular(isUser ? 16 : 4),
          bottomRight: Radius.circular(isUser ? 4 : 16),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (isUser)
            SelectableText(message.content)
          else if (message.content.isEmpty && message.isStreaming)
            // 还没收到第一个字时显示"思考中"，避免用户以为卡死了。
            const Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
                SizedBox(width: 8),
                Text('正在检索知识库并生成回答…'),
              ],
            )
          else
            // AI 回答是 Markdown 格式（标题、列表、代码块），用
            // MarkdownBody 渲染；流式输出时内容不断增长，它会跟着重绘，
            // 形成打字机效果。
            MarkdownBody(
              data: message.isStreaming
                  ? '${message.content} ▍'
                  : message.content,
              selectable: true,
              styleSheet: MarkdownStyleSheet.fromTheme(theme).copyWith(
                p: theme.textTheme.bodyMedium,
                code: theme.textTheme.bodySmall?.copyWith(
                  fontFamily: 'monospace',
                  backgroundColor: theme.colorScheme.surfaceContainerHighest,
                ),
              ),
            ),
          if (!isUser && message.sources.isNotEmpty)
            SourceList(sources: message.sources),
        ],
      ),
    );

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Row(
        mainAxisAlignment:
            isUser ? MainAxisAlignment.end : MainAxisAlignment.start,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (!isUser) ...[
            CircleAvatar(
              radius: 14,
              backgroundColor: theme.colorScheme.primary,
              child: const Icon(Icons.smart_toy, size: 16, color: Colors.white),
            ),
            const SizedBox(width: 8),
          ],
          Flexible(child: bubble),
        ],
      ),
    );
  }
}

/// 回答下方的引用来源：默认折叠，点开逐条看文档名 / 页码 / 原文片段。
class SourceList extends StatelessWidget {
  const SourceList({super.key, required this.sources});

  final List<Source> sources;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Theme(
        // 去掉 ExpansionTile 默认的分割线，让它融入气泡。
        data: theme.copyWith(dividerColor: Colors.transparent),
        // ExpansionTile 内部是 ListTile，需要 Material 祖先画点击水波纹；
        // 气泡是带背景色的 Container，所以补一层透明 Material。
        child: Material(
          type: MaterialType.transparency,
          child: ExpansionTile(
            tilePadding: EdgeInsets.zero,
            childrenPadding: EdgeInsets.zero,
            dense: true,
            title: Text(
              '引用来源（${sources.length}）',
              style: theme.textTheme.labelLarge
                  ?.copyWith(color: theme.colorScheme.primary),
            ),
            children: [
              for (final s in sources)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '[${s.index}] ${s.filename}'
                        '${s.page != null ? ' · 第 ${s.page} 页' : ''}'
                        ' · 相关度 ${(s.score * 100).toStringAsFixed(0)}%',
                        style: theme.textTheme.labelMedium
                            ?.copyWith(fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        s.snippet,
                        style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant),
                        maxLines: 4,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
