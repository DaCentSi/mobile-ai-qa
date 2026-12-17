/// 文件职责：知识库详情页的「问答」标签 —— 流式聊天界面。
///
/// 提问后后端通过 SSE（Server-Sent Events）一段段推送回答，
/// chat_controller.dart 负责接收并拼接到最后一条 AI 消息上，
/// 这里只负责渲染 + 输入 + 停止/重试按钮，状态逻辑不在 UI 层。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/models.dart';
import '../providers/chat_controller.dart';
import '../providers/providers.dart';
import '../widgets/message_bubble.dart';

const _exampleQuestions = [
  '总结一下这个知识库的主要内容',
  '文档里提到了哪些关键结论？',
  '有哪些需要注意的事项？',
];

class ChatTab extends ConsumerStatefulWidget {
  const ChatTab({super.key, required this.kb});

  final KnowledgeBase kb;

  @override
  ConsumerState<ChatTab> createState() => _ChatTabState();
}

class _ChatTabState extends ConsumerState<ChatTab> {
  final _input = TextEditingController();
  final _scroll = ScrollController();

  @override
  void dispose() {
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 200),
          curve: Curves.easeOut,
        );
      }
    });
  }

  void _send([String? preset]) {
    final text = (preset ?? _input.text).trim();
    if (text.isEmpty) return;
    _input.clear();
    ref.read(chatControllerProvider(widget.kb.id).notifier).send(text);
  }

  @override
  Widget build(BuildContext context) {
    final chat = ref.watch(chatControllerProvider(widget.kb.id));
    final controller = ref.read(chatControllerProvider(widget.kb.id).notifier);

    // 消息条数或最后一条内容变化（流式输出）时滚到底部。
    ref.listen(chatControllerProvider(widget.kb.id), (prev, next) {
      if (prev?.messages.length != next.messages.length ||
          prev?.messages.lastOrNull?.content !=
              next.messages.lastOrNull?.content) {
        _scrollToBottom();
      }
    });

    return Column(
      children: [
        _ConversationBar(kb: widget.kb),
        const Divider(height: 1),
        Expanded(
          child: chat.isLoadingHistory
              ? const Center(child: CircularProgressIndicator())
              : chat.messages.isEmpty
                  ? _EmptyState(onPick: _send)
                  : ListView.builder(
                      controller: _scroll,
                      padding: const EdgeInsets.symmetric(vertical: 8),
                      itemCount: chat.messages.length,
                      itemBuilder: (context, i) =>
                          MessageBubble(message: chat.messages[i]),
                    ),
        ),
        if (chat.error != null)
          MaterialBanner(
            content: Text(chat.error!),
            actions: [
              if (chat.failedMessage != null)
                TextButton(
                  onPressed: controller.retry,
                  child: const Text('重试'),
                ),
              TextButton(
                onPressed: () =>
                    ref.invalidate(chatControllerProvider(widget.kb.id)),
                child: const Text('知道了'),
              ),
            ],
          ),
        SafeArea(
          top: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: TextField(
                    controller: _input,
                    minLines: 1,
                    maxLines: 4,
                    textInputAction: TextInputAction.send,
                    onSubmitted: (_) => _send(),
                    decoration: const InputDecoration(
                      hintText: '基于知识库提问…',
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.all(Radius.circular(24)),
                      ),
                      contentPadding: EdgeInsets.symmetric(
                        horizontal: 16,
                        vertical: 10,
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                // 生成中显示"停止"，否则显示"发送"。停止是通过取消
                // dio 的 CancelToken 中断 SSE 连接实现的。
                chat.isStreaming
                    ? FilledButton.tonalIcon(
                        onPressed: controller.stop,
                        icon: const Icon(Icons.stop),
                        label: const Text('停止'),
                      )
                    : IconButton.filled(
                        onPressed: () => _send(),
                        icon: const Icon(Icons.send),
                        tooltip: '发送',
                      ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// 顶部对话切换栏：当前对话标题 + 新对话 + 历史列表（底部弹窗）。
class _ConversationBar extends ConsumerWidget {
  const _ConversationBar({required this.kb});

  final KnowledgeBase kb;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final chat = ref.watch(chatControllerProvider(kb.id));
    final conversations = ref.watch(conversationsProvider(kb.id));

    final currentTitle = conversations.maybeWhen(
      data: (items) {
        for (final c in items) {
          if (c.id == chat.conversationId) return c.title;
        }
        return '新对话';
      },
      orElse: () => '新对话',
    );

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Row(
        children: [
          Expanded(
            child: Text(
              currentTitle,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: Theme.of(context).textTheme.titleSmall,
            ),
          ),
          IconButton(
            icon: const Icon(Icons.add_comment_outlined),
            tooltip: '新对话',
            onPressed: () => ref
                .read(chatControllerProvider(kb.id).notifier)
                .newConversation(),
          ),
          IconButton(
            icon: const Icon(Icons.history),
            tooltip: '历史对话',
            onPressed: () => _showHistory(context, ref),
          ),
        ],
      ),
    );
  }

  void _showHistory(BuildContext context, WidgetRef ref) {
    showModalBottomSheet<void>(
      context: context,
      builder: (sheetContext) => Consumer(
        builder: (context, ref, _) {
          final conversations = ref.watch(conversationsProvider(kb.id));
          final controller = ref.read(chatControllerProvider(kb.id).notifier);
          return SafeArea(
            child: conversations.when(
              loading: () => const Padding(
                padding: EdgeInsets.all(32),
                child: Center(child: CircularProgressIndicator()),
              ),
              error: (e, _) => Padding(
                padding: const EdgeInsets.all(24),
                child: Text('$e'),
              ),
              data: (items) {
                if (items.isEmpty) {
                  return const Padding(
                    padding: EdgeInsets.all(32),
                    child: Center(child: Text('还没有历史对话')),
                  );
                }
                return ListView.builder(
                  shrinkWrap: true,
                  itemCount: items.length,
                  itemBuilder: (context, i) {
                    final c = items[i];
                    return ListTile(
                      leading: const Icon(Icons.chat_bubble_outline),
                      title: Text(
                        c.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      trailing: IconButton(
                        icon: const Icon(Icons.delete_outline),
                        tooltip: '删除对话',
                        onPressed: () async {
                          await controller.deleteConversation(c.id);
                        },
                      ),
                      onTap: () {
                        Navigator.of(sheetContext).pop();
                        controller.selectConversation(c.id);
                      },
                    );
                  },
                );
              },
            ),
          );
        },
      ),
    );
  }
}

class _EmptyState extends StatelessWidget {
  const _EmptyState({required this.onPick});

  final void Function(String) onPick;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.question_answer_outlined, size: 56),
            const SizedBox(height: 16),
            const Text('向这个知识库提问'),
            const SizedBox(height: 8),
            const Text(
              '回答会标注引用来源；知识库里没有的内容会明确说明，不会瞎编。\n'
              '如果还没上传文档，先去「文档」标签上传并等它变成「已就绪」。',
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 20),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              alignment: WrapAlignment.center,
              children: [
                for (final q in _exampleQuestions)
                  ActionChip(label: Text(q), onPressed: () => onPick(q)),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
