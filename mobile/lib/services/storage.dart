/// 文件职责：本地持久化 —— 服务器地址和登录 token。
///
/// 用 shared_preferences 存两个字符串就够了，不需要数据库。
/// token 存在本地意味着关掉 App 再打开不用重新登录；
/// 它是 JWT，有过期时间，过期后后端返回 401，App 会自动回登录页。
library;

import 'dart:io' show Platform;

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:shared_preferences/shared_preferences.dart';

/// 按平台给出默认后端地址。
///
/// 关键知识：Android 模拟器是一个独立的虚拟机，它里面的 127.0.0.1
/// 指模拟器自己；想访问你 Mac 上跑的后端，要用特殊地址 10.0.2.2。
/// iOS 模拟器和 macOS App 与 Mac 共用网络，直接用 127.0.0.1 即可。
String defaultBaseUrl() {
  if (!kIsWeb && Platform.isAndroid) return 'http://10.0.2.2:8000';
  return 'http://127.0.0.1:8000';
}

/// SharedPreferences 的薄封装，只管服务器地址和 token 两件事。
class AppStorage {
  AppStorage(this._prefs);

  final SharedPreferences _prefs;

  static const _baseUrlKey = 'server_base_url';
  static const _tokenKey = 'access_token';

  static Future<AppStorage> create() async =>
      AppStorage(await SharedPreferences.getInstance());

  String get baseUrl => _prefs.getString(_baseUrlKey) ?? defaultBaseUrl();

  Future<void> setBaseUrl(String url) =>
      _prefs.setString(_baseUrlKey, url.trim().replaceAll(RegExp(r'/+$'), ''));

  String? get token => _prefs.getString(_tokenKey);

  Future<void> setToken(String? token) async {
    if (token == null || token.isEmpty) {
      await _prefs.remove(_tokenKey);
    } else {
      await _prefs.setString(_tokenKey, token);
    }
  }
}
