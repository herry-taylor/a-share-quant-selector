#!/usr/bin/env python3
# 飞书推送入口：不修改上游 main.py 的包装层
# 做法：先把 utils.dingtalk_notifier.DingTalkNotifier 替换为飞书实现，再运行 main.py，
#       这样上游代码升级不会冲突；webhook 只读环境变量 FEISHU_WEBHOOK / FEISHU_SECRET，
#       不会被 config/config.yaml 中的钉钉配置覆盖。
# 用法：
#   python run_feishu.py run --b1-match
#   python run_feishu.py init
import os
import sys
import runpy
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

import utils.dingtalk_notifier as dt_module
from utils.feishu_notifier import FeishuNotifier


class FeishuNotifierForMain(FeishuNotifier):
    # 忽略 main.py 传入的钉钉 webhook，强制使用飞书环境变量
    def __init__(self, webhook_url=None, secret=None):
        super().__init__(
            os.environ.get('FEISHU_WEBHOOK'),
            os.environ.get('FEISHU_SECRET'),
        )


dt_module.DingTalkNotifier = FeishuNotifierForMain

if __name__ == '__main__':
    args = sys.argv[1:] or ['run']
    print(f"飞书模式启动: main.py {' '.join(args)}")
    if not os.environ.get('FEISHU_WEBHOOK'):
        print("未设置 FEISHU_WEBHOOK 环境变量，推送会失败")
    sys.argv = ['main.py'] + args
    runpy.run_path(str(ROOT / 'main.py'), run_name='__main__')
