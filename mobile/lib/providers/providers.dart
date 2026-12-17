/// 文件职责：全局状态管理（Riverpod）—— 设置、登录态、列表数据。
///
/// 为什么用 Riverpod：它把"数据从哪来、何时刷新"声明式地写清楚。
/// - FutureProvider：异步拉取的数据（知识库列表、文档列表），
///   UI 用 .when() 处理 loading / error / data 三种状态；
///   数据变了就 ref.invalidate(provider) 触发重新拉取。
/// - StateNotifierProvider：有状态的逻辑（登录态、服务器地址）。
/// - autoDispose：页面关掉后自动释放，下次进来重新拉最新数据。
/// - family：同一类数据按参数区分（每个知识库的文档列表互不干扰）。
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../services/storage.dart';

/// 在 main() 里被 override 成真实存储实例；直接读它会抛错，属正常设计。
final storageProvider = Provider<AppStorage>(
  (_) => throw UnimplementedError('storageProvider must be overridden'),
);

final apiClientProvider = Provider<ApiClient>((ref) {
  final storage = ref.watch(storageProvider);
  final api = ApiClient(baseUrl: storage.baseUrl)..token = storage.token;
  api.onUnauthorized = () => ref.read(authProvider.notifier).forceLogout();
  return api;
});

// --- settings ---------------------------------------------------------------
class SettingsState {
  const SettingsState(this.baseUrl);
  final String baseUrl;
}

class SettingsNotifier extends StateNotifier<SettingsState> {
  SettingsNotifier(this._ref)
      : super(SettingsState(_ref.read(storageProvider).baseUrl));

  final Ref _ref;

  Future<void> setBaseUrl(String url) async {
    final cleaned = url.trim().replaceAll(RegExp(r'/+$'), '');
    await _ref.read(storageProvider).setBaseUrl(cleaned);
    _ref.read(apiClientProvider).baseUrl = cleaned;
    state = SettingsState(cleaned);
    _ref.invalidate(healthProvider);
  }
}

final settingsProvider = StateNotifierProvider<SettingsNotifier, SettingsState>(
  (ref) => SettingsNotifier(ref),
);

/// 后端健康状态；服务器地址变化时自动重新检测，也可手动刷新。
final healthProvider = FutureProvider.autoDispose<Health>((ref) {
  ref.watch(settingsProvider);
  return ref.watch(apiClientProvider).health();
});

// --- auth ---------------------------------------------------------------------
enum AuthStatus { checking, loggedOut, loggedIn }

class AuthState {
  const AuthState(this.status, {this.user});

  final AuthStatus status;
  final AppUser? user;
}

class AuthNotifier extends StateNotifier<AuthState> {
  AuthNotifier(this._ref) : super(const AuthState(AuthStatus.checking)) {
    _restore();
  }

  final Ref _ref;

  ApiClient get _api => _ref.read(apiClientProvider);
  AppStorage get _storage => _ref.read(storageProvider);

  Future<void> _restore() async {
    final token = _storage.token;
    if (token == null || token.isEmpty) {
      state = const AuthState(AuthStatus.loggedOut);
      return;
    }
    try {
      final user = await _api.me();
      state = AuthState(AuthStatus.loggedIn, user: user);
    } catch (_) {
      // token 过期或后端连不上：清掉 token 回登录页，
      // 让用户能检查服务器地址，而不是卡在空白主页。
      await _storage.setToken(null);
      _api.token = null;
      state = const AuthState(AuthStatus.loggedOut);
    }
  }

  Future<void> login(String email, String password) async {
    final result = await _api.login(email, password);
    await _apply(result);
  }

  Future<void> register(String email, String password, String name) async {
    final result = await _api.register(email, password, name);
    await _apply(result);
  }

  Future<void> _apply(AuthResult result) async {
    await _storage.setToken(result.accessToken);
    _api.token = result.accessToken;
    state = AuthState(AuthStatus.loggedIn, user: result.user);
  }

  Future<void> logout() async {
    await _storage.setToken(null);
    _api.token = null;
    state = const AuthState(AuthStatus.loggedOut);
  }

  /// 任意已登录请求返回 401 时调用：token 已失效，强制回登录页。
  void forceLogout() {
    if (state.status != AuthStatus.loggedIn) return;
    logout();
  }
}

final authProvider = StateNotifierProvider<AuthNotifier, AuthState>(
  (ref) => AuthNotifier(ref),
);

// --- knowledge bases / documents / conversations ------------------------------
final knowledgeBasesProvider =
    FutureProvider.autoDispose<List<KnowledgeBase>>((ref) {
  ref.watch(authProvider);
  return ref.watch(apiClientProvider).listKnowledgeBases();
});

final documentsProvider =
    FutureProvider.autoDispose.family<List<KbDocument>, String>((ref, kbId) {
  return ref.watch(apiClientProvider).listDocuments(kbId);
});

final conversationsProvider =
    FutureProvider.autoDispose.family<List<Conversation>, String>((ref, kbId) {
  return ref.watch(apiClientProvider).listConversations(kbId);
});
