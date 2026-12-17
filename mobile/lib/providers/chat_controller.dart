/// 文件职责：聊天状态机 —— 一个知识库一份（family 按 kbId 区分）。
///
/// 核心流程（send 方法）：
/// 1. 先把用户消息和一条空的 AI 消息塞进列表，UI 立刻有反馈；
/// 2. 监听后端 SSE 事件：meta 拿到对话 id，sources 填引用，
///    delta 一段段拼接到 AI 消息内容上，形成打字机效果；
/// 3. done 收尾并刷新对话列表；error 保留已生成的部分并提供重试；
/// 4. 用户点"停止"就是取消 CancelToken 断开连接。
/// 状态用不可变对象（copyWith 生成新状态），Riverpod 才能感知变化刷新 UI。
library;

import 'package:dio/dio.dart' show CancelToken, DioException, DioExceptionType;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import 'providers.dart';

class ChatState {
  const ChatState({
    this.conversationId,
    this.messages = const [],
    this.isStreaming = false,
    this.isLoadingHistory = false,
    this.error,
    this.failedMessage,
  });

  final String? conversationId;
  final List<ChatMessage> messages;
  final bool isStreaming;
  final bool isLoadingHistory;

  /// 要在横幅里展示的错误；failedMessage 非空时可一键重试。
  final String? error;
  final String? failedMessage;

  ChatState copyWith({
    String? conversationId,
    bool clearConversationId = false,
    List<ChatMessage>? messages,
    bool? isStreaming,
    bool? isLoadingHistory,
    String? error,
    bool clearError = false,
    String? failedMessage,
  }) =>
      ChatState(
        conversationId: clearConversationId
            ? null
            : (conversationId ?? this.conversationId),
        messages: messages ?? this.messages,
        isStreaming: isStreaming ?? this.isStreaming,
        isLoadingHistory: isLoadingHistory ?? this.isLoadingHistory,
        error: clearError ? null : (error ?? this.error),
        failedMessage:
            clearError ? null : (failedMessage ?? this.failedMessage),
      );
}

/// 单个知识库的聊天状态：历史记录、SSE 流式、停止、重试。
class ChatController extends StateNotifier<ChatState> {
  ChatController(this._ref, this.knowledgeBaseId) : super(const ChatState());

  final Ref _ref;
  final String knowledgeBaseId;

  CancelToken? _cancelToken;
  int _tempId = 0;

  ApiClient get _api => _ref.read(apiClientProvider);

  void newConversation() {
    if (state.isStreaming) stop();
    state = const ChatState();
  }

  Future<void> selectConversation(String conversationId) async {
    if (state.isStreaming) stop();
    state = ChatState(
      conversationId: conversationId,
      isLoadingHistory: true,
    );
    try {
      final messages = await _api.conversationMessages(conversationId);
      if (!mounted || state.conversationId != conversationId) return;
      state = state.copyWith(messages: messages, isLoadingHistory: false);
    } catch (e) {
      if (!mounted) return;
      state = state.copyWith(isLoadingHistory: false, error: '$e');
    }
  }

  Future<void> deleteConversation(String conversationId) async {
    await _api.deleteConversation(conversationId);
    _ref.invalidate(conversationsProvider(knowledgeBaseId));
    if (state.conversationId == conversationId) newConversation();
  }

  void stop() {
    _cancelToken?.cancel('user stopped');
    _cancelToken = null;
  }

  Future<void> retry() async {
    final failed = state.failedMessage;
    if (failed == null || state.isStreaming) return;
    // 先移除失败的那一问一答，send() 会重新添加，避免重复气泡。
    final messages = [...state.messages];
    if (messages.isNotEmpty && !messages.last.isUser) messages.removeLast();
    if (messages.isNotEmpty && messages.last.isUser) messages.removeLast();
    state = state.copyWith(messages: messages, clearError: true);
    await send(failed);
  }

  Future<void> send(String text) async {
    final message = text.trim();
    if (message.isEmpty || state.isStreaming) return;

    final userMsg = ChatMessage(
      id: 'temp-user-${_tempId++}',
      role: 'user',
      content: message,
    );
    final assistantMsg = ChatMessage(
      id: 'temp-assistant-${_tempId++}',
      role: 'assistant',
      content: '',
      isStreaming: true,
    );
    state = state.copyWith(
      messages: [...state.messages, userMsg, assistantMsg],
      isStreaming: true,
      clearError: true,
    );

    void patchAssistant(ChatMessage Function(ChatMessage) update) {
      final messages = [...state.messages];
      final i = messages.indexWhere((m) => m.id == assistantMsg.id);
      if (i == -1) return;
      messages[i] = update(messages[i]);
      state = state.copyWith(messages: messages);
    }

    _cancelToken = CancelToken();
    var stopped = false;
    try {
      await for (final event in _api.streamChat(
        knowledgeBaseId: knowledgeBaseId,
        conversationId: state.conversationId,
        message: message,
        cancelToken: _cancelToken,
      )) {
        switch (event.event) {
          case 'meta':
            final id = event.json['conversation_id'] as String?;
            if (id != null) state = state.copyWith(conversationId: id);
          case 'sources':
            final sources = ((event.json['sources'] as List?) ?? const [])
                .map((e) => Source.fromJson((e as Map).cast<String, dynamic>()))
                .toList();
            patchAssistant((m) => m.copyWith(sources: sources));
          case 'delta':
            final delta = event.json['content'] as String? ?? '';
            patchAssistant((m) => m.copyWith(content: m.content + delta));
          case 'done':
            final messageId = event.json['message_id'] as String?;
            patchAssistant(
              (m) => m.copyWith(id: messageId ?? m.id, isStreaming: false),
            );
          case 'error':
            throw ApiException(
              event.json['message'] as String? ?? '生成回答时出错',
            );
        }
      }
    } on DioException catch (e) {
      if (e.type == DioExceptionType.cancel) {
        stopped = true;
      } else {
        _fail(message, '$e');
        return;
      }
    } catch (e) {
      // dio 不同版本取消流时抛的异常形态不一致；
      // 以"自己的 CancelToken 是否已取消"为准判断是不是用户主动停止。
      if (_cancelToken?.isCancelled ?? false) {
        stopped = true;
      } else {
        _fail(message, '$e');
        return;
      }
    } finally {
      _cancelToken = null;
    }

    patchAssistant((m) => m.copyWith(
          isStreaming: false,
          content: stopped && m.content.isEmpty
              ? '（已停止生成）'
              : (stopped ? '${m.content}\n\n（已停止生成）' : m.content),
        ));
    state = state.copyWith(isStreaming: false);
    // 对话标题（取首问）和排序可能变了，刷新列表与知识库计数。
    _ref.invalidate(conversationsProvider(knowledgeBaseId));
    _ref.invalidate(knowledgeBasesProvider);
  }

  void _fail(String message, String error) {
    final messages = [...state.messages];
    if (messages.isNotEmpty && !messages.last.isUser) {
      final last = messages.last;
      messages[messages.length - 1] = last.copyWith(
        isStreaming: false,
        content: last.content.isEmpty ? '（回答生成失败）' : last.content,
      );
    }
    state = state.copyWith(
      messages: messages,
      isStreaming: false,
      error: error,
      failedMessage: message,
    );
  }

  @override
  void dispose() {
    stop();
    super.dispose();
  }
}

final chatControllerProvider =
    StateNotifierProvider.autoDispose.family<ChatController, ChatState, String>(
  (ref, kbId) => ChatController(ref, kbId),
);
