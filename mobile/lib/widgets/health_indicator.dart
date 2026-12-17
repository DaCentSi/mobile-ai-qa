/// 文件职责：后端健康状态指示器。
///
/// 为什么需要它：小白最常见的卡点是"后端没启动 / 地址填错"，但 App
/// 只会报网络错误。这个小组件直接调用 GET /health，用绿点/红点 +
/// 模型名告诉用户后端通不通、当前用的是真实模型还是 Mock 演示模型。
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../providers/providers.dart';

class HealthIndicator extends ConsumerWidget {
  const HealthIndicator({super.key, this.compact = false});

  /// compact=true 时只显示状态点（放在 AppBar 里），否则显示文字说明。
  final bool compact;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final health = ref.watch(healthProvider);
    final theme = Theme.of(context);

    final (color, label) = health.when(
      data: (h) => (
        Colors.green,
        h.mock ? '后端已连接 · Mock 演示模型（未配 API Key）' : '后端已连接 · 模型 ${h.model}',
      ),
      loading: () => (Colors.orange, '正在连接后端…'),
      error: (_, __) => (Colors.red, '后端未连接，请确认已启动且地址正确'),
    );

    final dot = Container(
      width: 10,
      height: 10,
      decoration: BoxDecoration(color: color, shape: BoxShape.circle),
    );

    if (compact) {
      return Tooltip(
        message: label,
        child: Padding(padding: const EdgeInsets.all(8), child: dot),
      );
    }
    return InkWell(
      // 点一下手动刷新，方便用户启动后端后立刻确认。
      onTap: () => ref.invalidate(healthProvider),
      borderRadius: BorderRadius.circular(8),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            dot,
            const SizedBox(width: 8),
            Flexible(
              child: Text(
                label,
                style: theme.textTheme.bodySmall,
                overflow: TextOverflow.ellipsis,
              ),
            ),
            const SizedBox(width: 4),
            const Icon(Icons.refresh, size: 14),
          ],
        ),
      ),
    );
  }
}
