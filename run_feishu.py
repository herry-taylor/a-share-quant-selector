#!/usr/bin/env python3
# 飞书推送入口 + 并行全量初始化（不修改上游 main.py）
# 1) 先用飞书实现替换 utils.dingtalk_notifier.DingTalkNotifier，再 runpy 运行 main.py，
#    这样上游代码升级不会冲突；webhook 只读环境变量 FEISHU_WEBHOOK / FEISHU_SECRET。
# 2) init 改为并发抓取 + 跳过已有数据（断点续跑），避免单线程 5000 只股票跑 5 小时。
# 用法：
#   python run_feishu.py init [--max-stocks N]
#   python run_feishu.py run --b1-match
import os
import sys
import runpy
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))


def _patch_hardcoded_paths():
    # 上游把数据/配置路径硬编码成 /root/quant-csv，云端 runner 上没有该目录会直接崩，
    # 这里在导入前把源码里的前缀改成项目实际根目录（幂等，可重复执行）。
    targets = [
        'strategy/pattern_config.py',
        'strategy/pattern_library.py',
        'utils/kline_chart_fast.py',
    ]
    for rel in targets:
        path = ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding='utf-8')
        if '/root/quant-csv' in text:
            path.write_text(text.replace('/root/quant-csv', str(ROOT)), encoding='utf-8')
            print(f'已修正硬编码路径: {rel}')


_patch_hardcoded_paths()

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


def parallel_init(max_stocks=None):
    import pandas as pd
    import akshare as ak
    from utils.akshare_fetcher import AKShareFetcher
    from utils.csv_manager import CSVManager

    data_dir = os.environ.get('DATA_DIR', 'data')
    workers = int(os.environ.get('INIT_WORKERS', '8'))
    fetcher = AKShareFetcher(data_dir)
    cm = CSVManager(data_dir)

    stock_dict = fetcher.get_all_stock_codes()
    if not stock_dict:
        print('无法获取股票列表')
        return
    codes = list(stock_dict.keys())
    if max_stocks:
        codes = codes[:max_stocks]

    def has_data(code):
        path = cm.get_stock_path(code)
        return path.exists() and path.stat().st_size > 3000

    todo = [c for c in codes if not has_data(c)]
    print(f'股票池 {len(codes)} 只，已有数据 {len(codes) - len(todo)} 只，待抓取 {len(todo)} 只，并发 {workers}')
    if not todo:
        print('数据已完整，跳过抓取')
        return

    cap_map = {}
    try:
        spot = ak.stock_zh_a_spot_em()
        for _, row in spot.iterrows():
            code = str(row['代码']).zfill(6)
            cap = row['总市值']
            if pd.notna(cap) and cap > 0:
                cap_map[code] = int(cap * 1e8) if cap < 1e10 else int(cap)
        print(f'市值数据: {len(cap_map)} 只')
    except Exception as e:
        print(f'市值批量获取失败: {e}')

    ok = 0
    fail = 0

    def work(code):
        df = fetcher.fetch_stock_history(code, years=6)
        if df is None or df.empty or len(df) < 10 or df['close'].mean() <= 0:
            return 0
        if code in cap_map:
            df['market_cap'] = cap_map[code]
        cm.write_stock(code, df)
        return len(df)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, c): c for c in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            code = futures[fut]
            try:
                n = fut.result()
            except Exception as e:
                n = 0
                print(f'{code} 抓取异常: {e}')
            if n:
                ok += 1
            else:
                fail += 1
            if i % 100 == 0 or i == len(todo):
                print(f'--- 进度 {i}/{len(todo)} 成功 {ok} 失败 {fail} ---')

    print(f'初始化完成: 成功 {ok}, 失败 {fail}（失败的下次 init 会自动重试）')


def _get_max_stocks(args):
    if '--max-stocks' in args:
        i = args.index('--max-stocks')
        if i + 1 < len(args):
            try:
                return int(args[i + 1])
            except ValueError:
                return None
    return None


if __name__ == '__main__':
    args = sys.argv[1:] or ['run']
    if not os.environ.get('FEISHU_WEBHOOK'):
        print('未设置 FEISHU_WEBHOOK 环境变量，推送会失败')

    if args[0] == 'init':
        print(f'并行初始化启动，参数: {args}')
        parallel_init(_get_max_stocks(args))
    else:
        print(f"飞书模式启动: main.py {' '.join(args)}")
        sys.argv = ['main.py'] + args
        runpy.run_path(str(ROOT / 'main.py'), run_name='__main__')
