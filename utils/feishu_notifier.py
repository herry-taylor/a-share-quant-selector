# -*- coding: utf-8 -*-
# 飞书群机器人通知模块（接口与 DingTalkNotifier 保持一致，由 run_feishu.py 注入）
# 说明：
#   1) 飞书自定义机器人无法直接发本地图片（需应用凭证换 image_key），因此以纯文本推送，
#      K线图改为文字摘要（价格 / J值 / 关键K线 / 入选理由）。
#   2) webhook 与 secret 优先读环境变量 FEISHU_WEBHOOK / FEISHU_SECRET，
#      不会被 config/config.yaml 里的钉钉配置覆盖。
import os
import time
import hmac
import hashlib
import base64
import requests
from datetime import datetime

import pandas as pd

MAX_CHUNK_LEN = 2800


class FeishuNotifier:

    def __init__(self, webhook_url=None, secret=None):
        self.webhook_url = webhook_url or os.environ.get('FEISHU_WEBHOOK', '')
        self.secret = secret or os.environ.get('FEISHU_SECRET', '')
        self.interval = float(os.environ.get('FEISHU_INTERVAL', '1.5'))

    # ---------- 底层发送 ----------
    def _build_payload(self, text):
        payload = {"msg_type": "text", "content": {"text": text}}
        if self.secret:
            timestamp = str(int(time.time()))
            string_to_sign = f"{timestamp}\n{self.secret}"
            hmac_code = hmac.new(string_to_sign.encode('utf-8'), digestmod=hashlib.sha256).digest()
            payload["timestamp"] = timestamp
            payload["sign"] = base64.b64encode(hmac_code).decode('utf-8')
        return payload

    def _post(self, text, max_retries=3):
        if not self.webhook_url:
            print("未配置飞书 webhook，跳过推送")
            return False
        for attempt in range(max_retries):
            try:
                resp = requests.post(
                    self.webhook_url,
                    json=self._build_payload(text),
                    timeout=15,
                    headers={"Content-Type": "application/json"}
                )
                data = resp.json()
                code = data.get("code", data.get("StatusCode", -1))
                if code == 0:
                    return True
                print(f"飞书返回错误: {data}")
                msg = str(data)
                if "frequency" in msg or "limit" in msg.lower() or code in (11232, 9499):
                    time.sleep(2 * (attempt + 1))
                    continue
                return False
            except Exception as e:
                print(f"飞书推送异常({attempt + 1}/{max_retries}): {e}")
                time.sleep(2 * (attempt + 1))
        return False

    @staticmethod
    def _split(text, limit=MAX_CHUNK_LEN):
        chunks, buf = [], ""
        for line in text.split("\n"):
            while len(line) > limit:
                if buf:
                    chunks.append(buf)
                    buf = ""
                chunks.append(line[:limit])
                line = line[limit:]
            if len(buf) + len(line) + 1 > limit:
                chunks.append(buf)
                buf = line
            else:
                buf = f"{buf}\n{line}" if buf else line
        if buf:
            chunks.append(buf)
        return chunks

    def send_text(self, content, part_info=""):
        chunks = self._split(content)
        ok = True
        for idx, chunk in enumerate(chunks, 1):
            prefix = f"[{idx}/{len(chunks)}] " if len(chunks) > 1 else ""
            ok = self._post(f"{prefix}{chunk}") and ok
            if idx < len(chunks):
                time.sleep(self.interval)
        return ok

    def send_markdown(self, title, content):
        return self.send_text(f"{title}\n\n{content}")

    def send_image(self, image_path: str, title: str = "K线图") -> bool:
        print(f"飞书模式跳过图片推送: {title}")
        return False

    # ---------- 业务格式 ----------
    @staticmethod
    def _now():
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    def format_stock_results(self, results, stock_names=None, category_filter='all'):
        stock_names = stock_names or {}
        category_names = {
            'bowl_center': '🥣 回落碗中',
            'near_duokong': '📊 靠近多空线',
            'near_short_trend': '📈 靠近短期趋势线'
        }
        filter_label = "全部" if category_filter == 'all' else category_names.get(category_filter, category_filter)

        content = "📊 A股量化选股结果\n\n"
        content += f"⏰ 时间: {self._now()}\n"
        content += f"🔍 筛选: {filter_label}\n"
        content += "━" * 20 + "\n\n"

        category_count = {'bowl_center': 0, 'near_duokong': 0, 'near_short_trend': 0}
        total_signals = 0

        for strategy_name, signals in results.items():
            content += f"🎯 {strategy_name}\n\n"
            if not signals:
                content += "暂无选股信号\n\n"
                continue

            category_groups = {}
            for signal in signals:
                for s in signal.get('signals', []):
                    cat = s.get('category', 'unknown')
                    if category_filter != 'all' and cat != category_filter:
                        continue
                    category_groups.setdefault(cat, []).append((signal, s))
                    category_count[cat] = category_count.get(cat, 0) + 1

            total_signals += sum(len(g) for g in category_groups.values())

            order = ['bowl_center', 'near_duokong', 'near_short_trend']
            if category_filter != 'all' and category_filter in order:
                order = [category_filter]

            for cat in order:
                if cat not in category_groups:
                    continue
                group = category_groups[cat]
                content += f"{category_names.get(cat, cat)} ({len(group)}只)\n"
                for i, (signal, s) in enumerate(group, 1):
                    code = signal.get('code', '')
                    name = signal.get('name', stock_names.get(code, '未知'))
                    close = s.get('close', '-')
                    j_val = s.get('J', '-')
                    key_date = s.get('key_candle_date', '-')
                    if isinstance(key_date, pd.Timestamp):
                        key_date = key_date.strftime("%m-%d")
                    reasons = ' '.join(s.get('reasons', []))
                    content += f"{i}. {code} {name}  价格:{close} J值:{j_val} 关键K线:{key_date}\n"
                    if reasons:
                        content += f"   📝 {reasons}\n"
                content += "\n"

        content += "📊 分类统计:\n"
        content += f"   🥣 回落碗中: {category_count.get('bowl_center', 0)} 只\n"
        content += f"   📊 靠近多空线: {category_count.get('near_duokong', 0)} 只\n"
        content += f"   📈 靠近短期趋势线: {category_count.get('near_short_trend', 0)} 只\n"
        content += f"   📈 共选出: {total_signals} 只\n\n"
        content += "⚠️ 结果仅供参考，不构成投资建议"
        return content

    def send_stock_selection(self, results, stock_names=None, category_filter='all'):
        return self.send_text(self.format_stock_results(results, stock_names, category_filter))

    def send_stock_selection_with_charts(self, results, stock_names=None, category_filter='all',
                                         stock_data_dict=None, params=None, send_text_first=True):
        return self.send_stock_selection(results, stock_names, category_filter)

    def send_b1_match_results(self, results: list, total_selected: int):
        if not results:
            return False
        try:
            from strategy.pattern_config import TOP_N_RESULTS
        except Exception:
            TOP_N_RESULTS = 15

        category_names = {
            'bowl_center': '[回落碗中]',
            'near_duokong': '[靠近多空线]',
            'near_short_trend': '[靠近短期趋势线]'
        }

        lines = [
            "选股结果（按B1完美图形相似度排序）",
            "",
            f"时间: {self._now()}",
            f"策略筛选: {total_selected} 只 | B1 Top匹配: {len(results)} 只",
            "━" * 20,
            "",
        ]

        for i, r in enumerate(results[:TOP_N_RESULTS], 1):
            breakdown = r.get('breakdown', {})
            lines.append(f"{i}. {r.get('stock_code', '')} {r.get('stock_name', '')}  相似度: {r.get('similarity_score', 0)}%")
            lines.append(f"   匹配案例: {r.get('matched_case', '')} ({r.get('matched_date', '')})")
            lines.append(
                f"   分项: 趋势{breakdown.get('trend_structure', 0)}% | KDJ{breakdown.get('kdj_state', 0)}% | "
                f"量能{breakdown.get('volume_pattern', 0)}% | 形态{breakdown.get('price_shape', 0)}%"
            )
            lines.append(
                f"   策略: {category_names.get(r.get('category', ''), r.get('category', ''))} | "
                f"价格: {r.get('close', '-')} | J值: {r.get('J', '-')}"
            )
            lines.append("")

        lines.append("---")
        lines.append("B1匹配逻辑: 双线+量比+形态+KDJ 四维相似度")
        lines.append("⚠️ 结果仅供参考，不构成投资建议")
        return self.send_text("\n".join(lines))
