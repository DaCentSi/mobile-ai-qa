/// SSE 解析器单元测试：覆盖正常事件、分包、CRLF、心跳、多行 data 等边界。
library;

import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:mobile_ai_qa/services/sse_parser.dart';

Stream<List<int>> bytesOf(List<String> chunks) =>
    Stream.fromIterable(chunks.map(utf8.encode));

void main() {
  test('解析 meta/sources/delta/done 完整事件序列', () async {
    final events = await parseSse(bytesOf([
      'event: meta\ndata: {"conversation_id": "c1", "model": "mock"}\n\n',
      'event: sources\ndata: {"sources": []}\n\n',
      'event: delta\ndata: {"content": "你好"}\n\n',
      'event: delta\ndata: {"content": "世界"}\n\n',
      'event: done\ndata: {"conversation_id": "c1", "message_id": "m1"}\n\n',
    ])).toList();

    expect(events.map((e) => e.event),
        ['meta', 'sources', 'delta', 'delta', 'done']);
    expect(events[2].json['content'], '你好');
    expect(events[0].json['conversation_id'], 'c1');
  });

  test('chunk 在行中间被切开也能正确拼接', () async {
    final events = await parseSse(bytesOf([
      'event: del',
      'ta\ndata: {"con',
      'tent": "abc"}\n',
      '\n',
    ])).toList();
    expect(events, hasLength(1));
    expect(events.single.event, 'delta');
    expect(events.single.json['content'], 'abc');
  });

  test('汉字 UTF-8 字节被切在两个 chunk 里不乱码', () async {
    final full = utf8.encode('event: delta\ndata: {"content": "知识库"}\n\n');
    // 在某个汉字的字节中间切一刀。
    final cut = full.length - 8;
    final events = await parseSse(
      Stream.fromIterable([full.sublist(0, cut), full.sublist(cut)]),
    ).toList();
    expect(events.single.json['content'], '知识库');
  });

  test('CRLF 换行和心跳注释行被正确处理', () async {
    final events = await parseSse(bytesOf([
      ': heartbeat\r\n\r\n',
      'event: delta\r\ndata: {"content": "x"}\r\n\r\n',
    ])).toList();
    expect(events, hasLength(1));
    expect(events.single.json['content'], 'x');
  });

  test('多行 data 用换行拼接', () async {
    final events = await parseSse(bytesOf([
      'event: delta\ndata: line1\ndata: line2\n\n',
    ])).toList();
    expect(events.single.data, 'line1\nline2');
  });

  test('没有结尾空行的最后一条事件不丢失', () async {
    final events = await parseSse(bytesOf([
      'event: done\ndata: {"message_id": "m9"}',
    ])).toList();
    expect(events, hasLength(1));
    expect(events.single.json['message_id'], 'm9');
  });

  test('error 事件可被识别', () async {
    final events = await parseSse(bytesOf([
      'event: error\ndata: {"message": "模型调用失败"}\n\n',
    ])).toList();
    expect(events.single.event, 'error');
    expect(events.single.json['message'], '模型调用失败');
  });
}
