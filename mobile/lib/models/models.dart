/// 文件职责：数据模型层，与后端 docs/API.md 的 JSON 结构一一对应。
///
/// 为什么要写 fromJson 而不是直接用 Map：字段名写错、类型不对
/// 在编译期就能发现；UI 层拿到的是强类型对象，不用到处判空转换。
/// 解析时做了防御处理（数字可能是 int/double、字段可能缺失），
/// 因为后端返回什么不完全由前端控制，宁可降级也不要崩溃。
library;

int _asInt(Object? v) => v is num ? v.toInt() : int.tryParse('$v') ?? 0;
double _asDouble(Object? v) =>
    v is num ? v.toDouble() : double.tryParse('$v') ?? 0;

class Health {
  const Health({
    required this.status,
    required this.model,
    required this.embeddingModel,
    required this.mock,
    required this.database,
  });

  final String status;
  final String model;
  final String embeddingModel;
  final bool mock;
  final String database;

  factory Health.fromJson(Map<String, dynamic> json) => Health(
        status: json['status'] as String? ?? 'unknown',
        model: json['model'] as String? ?? '',
        embeddingModel: json['embedding_model'] as String? ?? '',
        mock: json['mock'] as bool? ?? false,
        database: json['database'] as String? ?? '',
      );
}

class AppUser {
  const AppUser({required this.id, required this.email, this.displayName});

  final String id;
  final String email;
  final String? displayName;

  String get label =>
      (displayName != null && displayName!.isNotEmpty) ? displayName! : email;

  factory AppUser.fromJson(Map<String, dynamic> json) => AppUser(
        id: '${json['id']}',
        email: json['email'] as String? ?? '',
        displayName: json['display_name'] as String?,
      );
}

class AuthResult {
  const AuthResult({required this.accessToken, required this.user});

  final String accessToken;
  final AppUser user;

  factory AuthResult.fromJson(Map<String, dynamic> json) => AuthResult(
        accessToken: json['access_token'] as String? ?? '',
        user: AppUser.fromJson(
          (json['user'] as Map?)?.cast<String, dynamic>() ?? const {},
        ),
      );
}

class KnowledgeBase {
  const KnowledgeBase({
    required this.id,
    required this.name,
    required this.description,
    required this.documentCount,
    required this.chunkCount,
    this.createdAt,
    this.updatedAt,
  });

  final String id;
  final String name;
  final String description;
  final int documentCount;
  final int chunkCount;
  final String? createdAt;
  final String? updatedAt;

  factory KnowledgeBase.fromJson(Map<String, dynamic> json) => KnowledgeBase(
        id: '${json['id']}',
        name: json['name'] as String? ?? '',
        description: json['description'] as String? ?? '',
        documentCount: _asInt(json['document_count']),
        chunkCount: _asInt(json['chunk_count']),
        createdAt: json['created_at'] as String?,
        updatedAt: json['updated_at'] as String?,
      );
}

enum DocumentStatus { pending, processing, ready, failed, unknown }

class KbDocument {
  const KbDocument({
    required this.id,
    required this.knowledgeBaseId,
    required this.filename,
    required this.contentType,
    required this.sizeBytes,
    required this.status,
    required this.chunkCount,
    this.error,
    this.createdAt,
  });

  final String id;
  final String knowledgeBaseId;
  final String filename;
  final String contentType;
  final int sizeBytes;
  final DocumentStatus status;
  final int chunkCount;
  final String? error;
  final String? createdAt;

  bool get isIngesting =>
      status == DocumentStatus.pending || status == DocumentStatus.processing;

  String get statusLabel => switch (status) {
        DocumentStatus.pending => '排队中',
        DocumentStatus.processing => '解析中',
        DocumentStatus.ready => '已就绪',
        DocumentStatus.failed => '失败',
        DocumentStatus.unknown => '未知',
      };

  String get sizeLabel {
    if (sizeBytes < 1024) return '$sizeBytes B';
    if (sizeBytes < 1024 * 1024) {
      return '${(sizeBytes / 1024).toStringAsFixed(1)} KB';
    }
    return '${(sizeBytes / 1024 / 1024).toStringAsFixed(1)} MB';
  }

  factory KbDocument.fromJson(Map<String, dynamic> json) => KbDocument(
        id: '${json['id']}',
        knowledgeBaseId: '${json['knowledge_base_id']}',
        filename: json['filename'] as String? ?? '',
        contentType: json['content_type'] as String? ?? '',
        sizeBytes: _asInt(json['size_bytes']),
        status: switch (json['status']) {
          'pending' => DocumentStatus.pending,
          'processing' => DocumentStatus.processing,
          'ready' => DocumentStatus.ready,
          'failed' => DocumentStatus.failed,
          _ => DocumentStatus.unknown,
        },
        chunkCount: _asInt(json['chunk_count']),
        error: json['error'] as String?,
        createdAt: json['created_at'] as String?,
      );
}

/// One retrieved chunk cited by an assistant answer.
class Source {
  const Source({
    required this.index,
    required this.documentId,
    required this.filename,
    required this.page,
    required this.chunkId,
    required this.score,
    required this.snippet,
  });

  final int index;
  final String documentId;
  final String filename;
  final int? page;
  final String chunkId;
  final double score;
  final String snippet;

  factory Source.fromJson(Map<String, dynamic> json) => Source(
        index: _asInt(json['index']),
        documentId: '${json['document_id']}',
        filename: json['filename'] as String? ?? '',
        page: json['page'] == null ? null : _asInt(json['page']),
        chunkId: '${json['chunk_id']}',
        score: _asDouble(json['score']),
        snippet: json['snippet'] as String? ?? '',
      );
}

class Conversation {
  const Conversation({
    required this.id,
    required this.knowledgeBaseId,
    required this.title,
    this.createdAt,
    this.updatedAt,
  });

  final String id;
  final String knowledgeBaseId;
  final String title;
  final String? createdAt;
  final String? updatedAt;

  factory Conversation.fromJson(Map<String, dynamic> json) => Conversation(
        id: '${json['id']}',
        knowledgeBaseId: '${json['knowledge_base_id']}',
        title: json['title'] as String? ?? '新对话',
        createdAt: json['created_at'] as String?,
        updatedAt: json['updated_at'] as String?,
      );
}

class ChatMessage {
  const ChatMessage({
    required this.id,
    required this.role,
    required this.content,
    this.sources = const [],
    this.createdAt,
    this.isStreaming = false,
  });

  final String id;

  /// 'user' or 'assistant'
  final String role;
  final String content;
  final List<Source> sources;
  final String? createdAt;
  final bool isStreaming;

  bool get isUser => role == 'user';

  ChatMessage copyWith({
    String? id,
    String? content,
    List<Source>? sources,
    bool? isStreaming,
  }) =>
      ChatMessage(
        id: id ?? this.id,
        role: role,
        content: content ?? this.content,
        sources: sources ?? this.sources,
        createdAt: createdAt,
        isStreaming: isStreaming ?? this.isStreaming,
      );

  factory ChatMessage.fromJson(Map<String, dynamic> json) => ChatMessage(
        id: '${json['id']}',
        role: json['role'] as String? ?? 'assistant',
        content: json['content'] as String? ?? '',
        sources: ((json['sources'] as List?) ?? const [])
            .map((e) => Source.fromJson((e as Map).cast<String, dynamic>()))
            .toList(),
        createdAt: json['created_at'] as String?,
      );
}
