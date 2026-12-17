/// 文件职责：服务器地址设置弹窗。
///
/// 为什么地址要可改：同一个 App 在不同环境连的后端不同——
/// iOS 模拟器/macOS 用 http://127.0.0.1:8000，Android 模拟器必须用
/// http://10.0.2.2:8000（模拟器里的 127.0.0.1 指它自己，不是你的 Mac），
/// 真机要用 Mac 的局域网 IP，部署上云后换成 https 域名。
/// 保存后会立刻刷新健康状态，让用户马上知道填对没有。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../providers/providers.dart';
import '../services/storage.dart';
import 'health_indicator.dart';

Future<void> showSettingsDialog(BuildContext context) {
  return showDialog<void>(
    context: context,
    builder: (_) => const _SettingsDialog(),
  );
}

class _SettingsDialog extends ConsumerStatefulWidget {
  const _SettingsDialog();

  @override
  ConsumerState<_SettingsDialog> createState() => _SettingsDialogState();
}

class _SettingsDialogState extends ConsumerState<_SettingsDialog> {
  late final TextEditingController _controller;

  @override
  void initState() {
    super.initState();
    _controller =
        TextEditingController(text: ref.read(settingsProvider).baseUrl);
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final url = _controller.text.trim();
    if (url.isEmpty) return;
    await ref.read(settingsProvider.notifier).setBaseUrl(url);
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('服务器地址已保存，正在重新检测连接…')),
      );
      Navigator.of(context).pop();
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('服务器设置'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TextField(
            controller: _controller,
            keyboardType: TextInputType.url,
            autocorrect: false,
            decoration: const InputDecoration(
              labelText: '后端地址',
              hintText: 'http://127.0.0.1:8000',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 12),
          Text(
            '本机默认地址：${defaultBaseUrl()}\n'
            '· iOS 模拟器 / macOS：http://127.0.0.1:8000\n'
            '· Android 模拟器：http://10.0.2.2:8000\n'
            '· 真机：http://<Mac 的局域网 IP>:8000',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 12),
          const HealthIndicator(),
        ],
      ),
      actions: [
        TextButton(
          onPressed: () => _controller.text = defaultBaseUrl(),
          child: const Text('恢复默认'),
        ),
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: _save, child: const Text('保存')),
      ],
    );
  }
}
