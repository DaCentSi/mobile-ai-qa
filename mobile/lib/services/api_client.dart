/// 文件职责：网络层 —— 所有后端 API 调用的唯一入口。
///
/// 为什么集中在一个类：baseUrl、token 注入、401 处理、错误信息
/// 中文化都只写一遍。UI 和状态层只调用语义化方法（login、
/// listDocuments、streamChat…），不直接碰 dio 和 URL 字符串。
/// 后端接口定义见仓库根目录 docs/API.md，这里与它严格对应。
library;

import 'dart:convert';

import 'package:dio/dio.dart';

import '../models/models.dart';
import 'sse_parser.dart';

/// 给用户看的 API 错误：中文、能指导下一步怎么做（比如检查后端是否启动）。
class ApiException implements Exception {
  const ApiException(this.message, {this.statusCode});

  final String message;
  final int? statusCode;

  @override
  String toString() => message;
}

/// 中央 HTTP 客户端：地址、token 注入、401 处理都在这里。
class ApiClient {
  ApiClient({required String baseUrl, this.onUnauthorized})
      : _dio = Dio(BaseOptions(
          baseUrl: baseUrl,
          connectTimeout: const Duration(seconds: 10),
          receiveTimeout: const Duration(seconds: 60),
        )) {
    _dio.interceptors.add(InterceptorsWrapper(
      onRequest: (options, handler) {
        final token = _token;
        if (token != null && token.isNotEmpty) {
          options.headers['Authorization'] = 'Bearer $token';
        }
        handler.next(options);
      },
      onError: (error, handler) {
        final isAuthCall = error.requestOptions.path.contains('/auth/');
        if (error.response?.statusCode == 401 && !isAuthCall) {
          onUnauthorized?.call();
        }
        handler.next(error);
      },
    ));
  }

  final Dio _dio;
  String? _token;

  /// 已登录请求返回 401（token 过期）时的回调，由状态层接管回登录页。
  void Function()? onUnauthorized;

  String get baseUrl => _dio.options.baseUrl;
  set baseUrl(String url) =>
      _dio.options.baseUrl = url.trim().replaceAll(RegExp(r'/+$'), '');

  set token(String? token) => _token = token;

  // --- 错误映射：把 dio 的技术错误翻译成用户能看懂的话 -------------------
  ApiException _mapError(Object error) {
    if (error is ApiException) return error;
    if (error is DioException) {
      final status = error.response?.statusCode;
      final detail = _extractDetail(error.response?.data);
      if (detail != null && detail.isNotEmpty) {
        return ApiException(detail, statusCode: status);
      }
      return switch (error.type) {
        DioExceptionType.connectionTimeout ||
        DioExceptionType.sendTimeout ||
        DioExceptionType.receiveTimeout =>
          const ApiException('连接服务器超时，请确认后端已启动、地址正确'),
        DioExceptionType.connectionError =>
          ApiException('无法连接服务器（$baseUrl），请确认后端已启动'),
        DioExceptionType.cancel => const ApiException('已取消'),
        _ => ApiException(
            status == null ? '网络请求失败：${error.message}' : '请求失败（HTTP $status）',
            statusCode: status,
          ),
      };
    }
    return ApiException('请求失败：$error');
  }

  String? _extractDetail(Object? data) {
    if (data is Map) {
      final detail = data['detail'];
      if (detail is String) return detail;
      if (detail is List && detail.isNotEmpty) {
        // FastAPI 参数校验错误格式：[{loc, msg, type}, ...]，拼出 msg 即可
        return detail
            .map((e) => e is Map ? '${e['msg'] ?? e}' : '$e')
            .join('；');
      }
      final message = data['message'];
      if (message is String) return message;
    }
    if (data is String && data.isNotEmpty && data.length < 300) return data;
    return null;
  }

  Future<T> _guard<T>(Future<T> Function() run) async {
    try {
      return await run();
    } catch (e) {
      throw _mapError(e);
    }
  }

  Map<String, dynamic> _asMap(Object? data) =>
      (data as Map).cast<String, dynamic>();

  List<Map<String, dynamic>> _asItems(Object? data) =>
      (((data as Map)['items'] as List?) ?? const [])
          .map((e) => (e as Map).cast<String, dynamic>())
          .toList();

  // --- health -------------------------------------------------------------
  Future<Health> health() => _guard(() async {
        final resp = await _dio.get<Object?>('/health');
        return Health.fromJson(_asMap(resp.data));
      });

  // --- auth ---------------------------------------------------------------
  Future<AuthResult> login(String email, String password) => _guard(() async {
        final resp = await _dio.post<Object?>(
          '/api/v1/auth/login',
          data: {'email': email, 'password': password},
        );
        return AuthResult.fromJson(_asMap(resp.data));
      });

  Future<AuthResult> register(
    String email,
    String password,
    String displayName,
  ) =>
      _guard(() async {
        final resp = await _dio.post<Object?>(
          '/api/v1/auth/register',
          data: {
            'email': email,
            'password': password,
            'display_name': displayName,
          },
        );
        return AuthResult.fromJson(_asMap(resp.data));
      });

  Future<AppUser> me() => _guard(() async {
        final resp = await _dio.get<Object?>('/api/v1/auth/me');
        return AppUser.fromJson(_asMap(resp.data));
      });

  // --- knowledge bases ------------------------------------------------------
  Future<List<KnowledgeBase>> listKnowledgeBases() => _guard(() async {
        final resp = await _dio.get<Object?>('/api/v1/knowledge-bases');
        return _asItems(resp.data).map(KnowledgeBase.fromJson).toList();
      });

  Future<KnowledgeBase> createKnowledgeBase(
    String name,
    String description,
  ) =>
      _guard(() async {
        final resp = await _dio.post<Object?>(
          '/api/v1/knowledge-bases',
          data: {'name': name, 'description': description},
        );
        return KnowledgeBase.fromJson(_asMap(resp.data));
      });

  Future<void> deleteKnowledgeBase(String id) => _guard(() async {
        await _dio.delete<Object?>('/api/v1/knowledge-bases/$id');
      });

  // --- documents ------------------------------------------------------------
  Future<List<KbDocument>> listDocuments(String kbId) => _guard(() async {
        final resp =
            await _dio.get<Object?>('/api/v1/knowledge-bases/$kbId/documents');
        return _asItems(resp.data).map(KbDocument.fromJson).toList();
      });

  Future<KbDocument> uploadDocument(
    String kbId, {
    required String filename,
    required List<int> bytes,
  }) =>
      _guard(() async {
        final form = FormData.fromMap({
          'file': MultipartFile.fromBytes(bytes, filename: filename),
        });
        final resp = await _dio.post<Object?>(
          '/api/v1/knowledge-bases/$kbId/documents',
          data: form,
          options: Options(
            sendTimeout: const Duration(minutes: 2),
            receiveTimeout: const Duration(minutes: 2),
          ),
        );
        return KbDocument.fromJson(_asMap(resp.data));
      });

  Future<void> deleteDocument(String id) => _guard(() async {
        await _dio.delete<Object?>('/api/v1/documents/$id');
      });

  // --- conversations ----------------------------------------------------------
  Future<List<Conversation>> listConversations(String kbId) => _guard(() async {
        final resp = await _dio.get<Object?>(
          '/api/v1/conversations',
          queryParameters: {'knowledge_base_id': kbId},
        );
        return _asItems(resp.data).map(Conversation.fromJson).toList();
      });

  Future<List<ChatMessage>> conversationMessages(String conversationId) =>
      _guard(() async {
        final resp =
            await _dio.get<Object?>('/api/v1/conversations/$conversationId');
        final messages = (_asMap(resp.data)['messages'] as List?) ?? const [];
        return messages
            .map(
                (e) => ChatMessage.fromJson((e as Map).cast<String, dynamic>()))
            .toList();
      });

  Future<void> deleteConversation(String id) => _guard(() async {
        await _dio.delete<Object?>('/api/v1/conversations/$id');
      });

  // --- chat streaming -----------------------------------------------------------
  /// 流式问答：POST /api/v1/chat/stream，逐条产出 SSE 事件。
  /// 事件顺序是 meta（对话 id）→ sources（引用）→ delta（回答片段）×N
  /// → done / error。传 cancelToken 可实现"停止生成"按钮：
  /// 取消会直接断开 HTTP 连接，后端感知断开后停止调用大模型，省钱。
  Stream<SseEvent> streamChat({
    required String knowledgeBaseId,
    String? conversationId,
    required String message,
    CancelToken? cancelToken,
  }) async* {
    final Response<ResponseBody> resp;
    try {
      resp = await _dio.post<ResponseBody>(
        '/api/v1/chat/stream',
        data: {
          'knowledge_base_id': knowledgeBaseId,
          if (conversationId != null) 'conversation_id': conversationId,
          'message': message,
        },
        cancelToken: cancelToken,
        options: Options(
          responseType: ResponseType.stream,
          headers: {'Accept': 'text/event-stream'},
          receiveTimeout: const Duration(minutes: 5),
          // 非 200 也自己处理，否则 dio 抛错时读不到流式错误响应体
          validateStatus: (_) => true,
        ),
      );
    } catch (e) {
      throw _mapError(e);
    }

    final body = resp.data;
    if (body == null) {
      throw const ApiException('服务器没有返回数据');
    }
    if (resp.statusCode != 200) {
      final text = await utf8.decoder.bind(body.stream).join();
      Object? decoded;
      try {
        decoded = jsonDecode(text);
      } catch (_) {
        decoded = text;
      }
      if (resp.statusCode == 401) onUnauthorized?.call();
      throw ApiException(
        _extractDetail(decoded) ?? '请求失败（HTTP ${resp.statusCode}）',
        statusCode: resp.statusCode,
      );
    }
    yield* parseSse(body.stream);
  }
}
