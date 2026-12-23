"""Small, dependency-free text and hashing helpers used by the offline engine."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter

import numpy as np


ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


QUERY_EXPANSIONS: dict[tuple[str, ...], str] = {
    ("连不上", "连接不上", "无法连接", "掉线", "失联", "断网", "上不了网"): "离线 无法上线 网络未连接",
    ("升级", "更新固件", "刷机", "更新版本"): "固件升级 升级失败",
    ("红灯快闪", "红灯快速闪烁", "红灯一直闪", "红灯闪得快"): "红灯快闪 升级失败 系统自检异常",
    ("红灯慢闪", "红灯慢速闪烁", "红灯慢慢闪"): "红灯慢闪 升级中",
    ("橙灯慢闪", "橙灯闪烁", "橙灯一直闪", "橙灯一亮一灭", "橙灯闪"): "橙灯慢闪 未连接网络 未注册",
    ("蓝灯常亮", "蓝灯一直亮"): "蓝灯常亮 正常",
    ("不亮", "没反应", "不通电", "没电"): "供电 电源 指示灯不亮",
    ("在保吗", "还在保", "保修状态", "保修到期", "过保"): "保修状态 保修截止 是否在保",
    ("收费", "多少钱", "费用", "报价"): "保外维修 收费标准 检测费",
    ("到哪了", "进度", "处理到哪", "什么状态", "怎么样了"): "工单状态 处理中 进度",
    ("建单", "报修", "创建工单", "建个工单", "建一个工单"): "创建维修工单 草稿 人工审批",
    ("能不能上门", "上门", "多久到", "多久能来"): "上门服务 响应时效",
    ("恢复出厂", "重置", "忘记密码", "复位"): "恢复出厂设置 RESET 重置",
    ("硬盘", "录像", "存不了", "没有录像"): "硬盘 存储 录像丢失",
    ("反复重启", "总是重启", "不断重启", "频繁重启"): "供电 电源 适配器 反复重启",
    ("时间不准", "录像时间", "慢了几分钟", "时间慢了", "时间比实际慢", "时间偏差", "时间不同步"): "NTP 时间同步 时间服务器 校准 时区 网络",
    ("completed", "closed", "in_progress", "waiting_parts", "pending_acceptance", "draft", "工单状态"): "工单状态 定义 已完成 已关闭 处理中 等待配件 草稿 待受理",
    ("红灯常亮", "红灯一直亮"): "硬盘 存储 自检告警 红灯常亮",
}


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip().lower()


def expand_query(query: str) -> str:
    raw = normalize(query)
    parts = [query]
    for triggers, expansion in QUERY_EXPANSIONS.items():
        if any(trigger in raw for trigger in triggers):
            parts.append(expansion)
    return " ".join(parts)


def ascii_tokens(text: str) -> list[str]:
    text = normalize(text)
    tokens: list[str] = []
    for token in ASCII_TOKEN_RE.findall(text):
        tokens.append(token)
        if "-" in token or "_" in token:
            tokens.extend(re.split(r"[-_]", token))
    return tokens


def cjk_runs(text: str) -> list[str]:
    return CJK_RUN_RE.findall(normalize(text))


def embedding_features(text: str, *, is_query: bool = False) -> dict[str, float]:
    """Feature hashing vocabulary: word tokens + CJK 2/3-grams.

    This is a deterministic offline embedding. It is not a pretrained semantic
    model; reports explicitly disclose that limitation.
    """

    source = expand_query(text) if is_query else text
    raw = normalize(source)
    features: dict[str, float] = {}

    for token in ascii_tokens(raw):
        features[f"w:{token}"] = features.get(f"w:{token}", 0.0) + 1.4
    for run in cjk_runs(raw):
        for ch in run:
            features[f"c1:{ch}"] = features.get(f"c1:{ch}", 0.0) + 0.25
        for n, weight in ((2, 1.0), (3, 1.25)):
            for i in range(max(0, len(run) - n + 1)):
                key = f"c{n}:{run[i:i+n]}"
                features[key] = features.get(key, 0.0) + weight
    return features


def hashed_embedding(text: str, dim: int = 384, *, is_query: bool = False) -> list[float]:
    """Signed feature hashing -> L2-normalised dense vector."""

    vec = np.zeros(dim, dtype=np.float32)
    for feature, weight in embedding_features(text, is_query=is_query).items():
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest[:8], "little", signed=False)
        index = value % dim
        sign = 1.0 if (digest[0] & 1) == 0 else -1.0
        # Sublinear TF damps repeated boilerplate.
        vec[index] += sign * (1.0 + math.log1p(weight))
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return [round(float(x), 7) for x in vec]


def bm25_tokens(text: str, *, is_query: bool = False) -> list[str]:
    source = expand_query(text) if is_query else text
    raw = normalize(source)
    tokens: list[str] = []
    for token in ascii_tokens(raw):
        tokens.append(token)
        if "-" in token or "_" in token:
            tokens.extend(re.split(r"[-_]", token))
    for run in cjk_runs(raw):
        tokens.extend(list(run))
        tokens.extend(run[i : i + 2] for i in range(max(0, len(run) - 1)))
    return tokens


class BM25Index:
    """Compact Okapi BM25 implementation for a small in-memory corpus."""

    def __init__(self, token_docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.n_docs = len(token_docs)
        self.doc_lengths = [len(tokens) for tokens in token_docs]
        self.avg_length = sum(self.doc_lengths) / max(1, self.n_docs)
        self.term_freqs = [Counter(tokens) for tokens in token_docs]
        df: Counter[str] = Counter()
        for tf in self.term_freqs:
            df.update(tf.keys())
        self.idf = {
            term: math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def scores(self, query_tokens: list[str]) -> list[float]:
        result = [0.0] * self.n_docs
        for term in set(query_tokens):
            if term not in self.idf:
                continue
            idf = self.idf[term]
            for i, tf in enumerate(self.term_freqs):
                freq = tf.get(term, 0)
                if not freq:
                    continue
                norm = freq + self.k1 * (
                    1 - self.b + self.b * self.doc_lengths[i] / max(1e-9, self.avg_length)
                )
                result[i] += idf * (freq * (self.k1 + 1) / norm)
        return result


def estimate_tokens(text: str) -> int:
    """Rough, deterministic token estimate used only for local-mode telemetry."""

    if not text:
        return 0
    cjk = len(CJK_RUN_RE.findall(text))
    other = len(text) - cjk
    return max(1, int(cjk * 0.75 + other * 0.28))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
