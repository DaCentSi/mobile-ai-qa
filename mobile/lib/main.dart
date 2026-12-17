/// 文件职责：App 入口。
///
/// 启动时先把本地存储（服务器地址、登录 token）读出来再 runApp，
/// 这样第一帧就能知道该连哪个后端、是否已登录，避免页面闪烁。
/// Riverpod 的 ProviderScope 是全局状态容器，storageProvider
/// 在这里被 override 成真实实例（见 providers.dart 里的说明）。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app.dart';
import 'providers/providers.dart';
import 'services/storage.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final storage = await AppStorage.create();
  runApp(
    ProviderScope(
      overrides: [storageProvider.overrideWithValue(storage)],
      child: const MobileAiQaApp(),
    ),
  );
}
