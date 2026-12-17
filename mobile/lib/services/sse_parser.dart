/// 文件职责：SSE（Server-Sent Events）流解析器。
///
/// 背景：AI 回答是流式生成的，后端不会等全部生成完才返回，
/// 而是像打字机一样一段段推送。SSE 就是这种推送的文本协议，格式如：
///   event: delta
///   data: {"content": "你好"}
///   （空行表示一条事件结束）
/// 为什么自己写解析器而不是用现成包：逻辑不复杂（几十行），
/// 自己写能完全掌控边界情况，也方便写单元测试（见 test/sse_parser_test.dart）。
library;

import 'dart:convert';

/// 一条 SSE 事件：事件名 + 拼接好的 data 内容。
class SseEvent {
  const SseEvent(this.event, this.data);

  final String event;
  final String data;

  /// 把 data 解码成 JSON 对象；不是 JSON 时返回空 Map，调用方防御处理。
  Map<String, dynamic> get json {
    try {
      final decoded = jsonDecode(data);
      if (decoded is Map) return decoded.cast<String, dynamic>();
    } catch (_) {
      // 解析失败返回空 Map，调用方对缺失字段做防御处理。
    }
    return const {};
  }

  @override
  String toString() => 'SseEvent($event, $data)';
}

/// 解析 SSE 字节流（dio 设置 ResponseType.stream 时拿到的数据）。
///
/// 难点不在协议本身，而在网络分包：一个 chunk 可能只到半行，
/// 一个汉字（UTF-8 三字节）可能被切在两个 chunk 里。
/// 所以先用 utf8.decoder 做增量解码（它会攒齐完整字符再输出），
/// 再用 buffer 攒行，只处理以换行结尾的完整行，剩下的留到下一轮。
/// 另外还要处理 CRLF 换行、以冒号开头的心跳注释行、多行 data。
Stream<SseEvent> parseSse(Stream<List<int>> bytes) async* {
  var buffer = '';
  var eventName = 'message';
  final dataLines = <String>[];

  SseEvent? dispatch() {
    if (dataLines.isEmpty && eventName == 'message') return null;
    final event = SseEvent(eventName, dataLines.join('\n'));
    eventName = 'message';
    dataLines.clear();
    return event;
  }

  void handleLine(String line, List<SseEvent> out) {
    if (line.isEmpty) {
      final event = dispatch();
      if (event != null) out.add(event);
      return;
    }
    if (line.startsWith(':')) return; // 注释/心跳行，直接忽略
    final colon = line.indexOf(':');
    final field = colon == -1 ? line : line.substring(0, colon);
    var value = colon == -1 ? '' : line.substring(colon + 1);
    if (value.startsWith(' ')) value = value.substring(1);
    switch (field) {
      case 'event':
        eventName = value;
      case 'data':
        dataLines.add(value);
      default:
        break; // id / retry 等字段本项目用不到，忽略
    }
  }

  await for (final text in utf8.decoder.bind(bytes)) {
    buffer += text;
    final out = <SseEvent>[];
    var newline = buffer.indexOf('\n');
    while (newline != -1) {
      var line = buffer.substring(0, newline);
      buffer = buffer.substring(newline + 1);
      if (line.endsWith('\r')) line = line.substring(0, line.length - 1);
      handleLine(line, out);
      newline = buffer.indexOf('\n');
    }
    for (final event in out) {
      yield event;
    }
  }

  // 流结束时把没有以空行结尾的最后一条事件也吐出来，避免丢数据。
  final out = <SseEvent>[];
  if (buffer.isNotEmpty) {
    var line = buffer;
    if (line.endsWith('\r')) line = line.substring(0, line.length - 1);
    handleLine(line, out);
  }
  final last = dispatch();
  if (last != null) out.add(last);
  for (final event in out) {
    yield event;
  }
}
