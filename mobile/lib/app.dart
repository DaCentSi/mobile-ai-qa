/// 文件职责：App 根组件 —— 主题 + 登录态路由守卫。
///
/// 不用路由表做登录跳转，而是监听 authProvider 的状态：
/// checking 显示加载圈，loggedOut 显示登录页，loggedIn 显示主页。
/// 这样 token 过期被后端返回 401 时，状态一变页面自动回到登录页，
/// 不需要在每个请求失败的地方手动 Navigator 跳转。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'providers/providers.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';

class MobileAiQaApp extends ConsumerWidget {
  const MobileAiQaApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final auth = ref.watch(authProvider);

    return MaterialApp(
      title: '知识库问答',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: Colors.teal),
      ),
      darkTheme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: Colors.teal,
          brightness: Brightness.dark,
        ),
      ),
      home: switch (auth.status) {
        AuthStatus.checking => const Scaffold(
            body: Center(child: CircularProgressIndicator()),
          ),
        AuthStatus.loggedOut => const LoginScreen(),
        AuthStatus.loggedIn => const HomeScreen(),
      },
    );
  }
}
