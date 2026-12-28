# -*- coding: utf-8 -*-
"""翻译历史、生词本、用量统计：本地 JSON 存储，支持导出 CSV / Anki TSV。

这些文件都放在 settings.json 同目录：
  history.json  翻译历史（最新在前）
  vocab.json    生词本（单词解释）
  usage.json    按日用量（请求数 / 输入字符 / 输出字符）
"""
import csv
import json
import logging
import os
import threading
import time

log = logging.getLogger("transbubble")

HISTORY_LIMIT = 500
VOCAB_LIMIT = 1000
USAGE_KEEP_DAYS = 60


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _today():
    return time.strftime("%Y-%m-%d")


def _atomic_write(path, obj):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        log.warning("写入 %s 失败：%r", path, e)     # 之前是静默吞掉，数据丢了也没人知道
        try:
            os.remove(tmp)
        except OSError:
            pass


def _quarantine(path, reason):
    """文件在但读不出来/格式不对：改名留一份备份，免得下一次写入把数据冲掉。"""
    if not os.path.exists(path):
        return
    backup = "%s.corrupt-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    try:
        os.replace(path, backup)
        log.warning("%s 读不出来（%s），已备份为 %s", path, reason, backup)
    except OSError:
        log.warning("%s 读不出来（%s）", path, reason)


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        _quarantine(path, repr(e))
        return default
    if isinstance(obj, type(default)):
        return obj
    if isinstance(obj, dict) and isinstance(default, list) and isinstance(obj.get("entries"), list):
        return obj["entries"]              # 兼容 {"entries": [...]} 形状
    _quarantine(path, "内容格式不对（%s）" % type(obj).__name__)
    return default


def _flat(text, limit=100000):
    """把换行压成空格，用来写 CSV/TSV 的单行单元格。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return text[:limit]


def _anki_cell(text):
    return _flat(text).replace("\t", " ").replace("\n", "<br>")


class HistoryStore:
    """翻译历史：最新在前，按原文+译文+模型去重，最多 capacity 条。"""

    def __init__(self, path, capacity=HISTORY_LIMIT):
        self.path = path
        self.capacity = int(capacity)
        self._lock = threading.RLock()
        self.entries = []
        raw = _read_json(path, [])
        if isinstance(raw, dict):
            raw = raw.get("entries") or []
        for item in raw:
            if isinstance(item, dict) and item.get("source") and item.get("translation"):
                self.entries.append(item)
        self.entries = self.entries[:self.capacity]

    def add(self, source, translation, model="", src="", tgt="", ts=None):
        source = (source or "").strip()
        translation = (translation or "").strip()
        if not source or not translation:
            return None
        entry = {
            "time": ts or _now(),
            "source": source[:2000],
            "translation": translation[:4000],
            "model": model or "",
            "from": src or "",
            "to": tgt or "",
        }
        with self._lock:
            self.entries = [e for e in self.entries
                            if not (e.get("source") == entry["source"]
                                    and e.get("translation") == entry["translation"]
                                    and e.get("model") == entry["model"])]
            self.entries.insert(0, entry)
            del self.entries[self.capacity:]
            self._save()
        return entry

    def list(self):
        with self._lock:
            return list(self.entries)

    def __len__(self):
        with self._lock:
            return len(self.entries)

    def clear(self):
        with self._lock:
            self.entries = []
            _atomic_write(self.path, [])

    def _save(self):
        _atomic_write(self.path, self.entries)

    def export_csv(self, path):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["时间", "原文", "译文", "模型", "源语言", "目标语言"])
            for e in self.list():
                w.writerow([e.get("time", ""), _flat(e.get("source")), _flat(e.get("translation")),
                            e.get("model", ""), e.get("from", ""), e.get("to", "")])
        return path

    def export_anki(self, path):
        """Anki 导入用 TSV：正面=原文，背面=译文。"""
        with open(path, "w", encoding="utf-8", newline="") as f:
            for e in self.list():
                f.write("%s\t%s\n" % (_anki_cell(e.get("source")), _anki_cell(e.get("translation"))))
        return path


class VocabBook:
    """生词本：按单词去重（不区分大小写），保留最近的句子和解释，最多 capacity 条。"""

    def __init__(self, path, capacity=VOCAB_LIMIT):
        self.path = path
        self.capacity = int(capacity)
        self._lock = threading.RLock()
        self.entries = []
        raw = _read_json(path, [])
        if isinstance(raw, dict):
            raw = raw.get("entries") or []
        for item in raw:
            if isinstance(item, dict) and item.get("word"):
                self.entries.append(item)
        self.entries = self.entries[:self.capacity]

    def add(self, word, sentence="", explanation="", ts=None):
        word = (word or "").strip()
        if not word:
            return None
        explanation = (explanation or "").strip()
        entry = {
            "time": ts or _now(),
            "word": word[:120],
            "sentence": (sentence or "").strip()[:2000],
            "explanation": explanation[:2000],
        }
        key = word.lower()
        with self._lock:
            self.entries = [e for e in self.entries if (e.get("word") or "").lower() != key]
            self.entries.insert(0, entry)
            del self.entries[self.capacity:]
            self._save()
        return entry

    def list(self):
        with self._lock:
            return list(self.entries)

    def __len__(self):
        with self._lock:
            return len(self.entries)

    def clear(self):
        with self._lock:
            self.entries = []
            _atomic_write(self.path, [])

    def _save(self):
        _atomic_write(self.path, self.entries)

    def export_csv(self, path):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["时间", "单词", "句子", "解释"])
            for e in self.list():
                w.writerow([e.get("time", ""), _flat(e.get("word")),
                            _flat(e.get("sentence")), _flat(e.get("explanation"))])
        return path

    def export_anki(self, path):
        """Anki 导入用 TSV：正面=单词（+句子），背面=解释。"""
        with open(path, "w", encoding="utf-8", newline="") as f:
            for e in self.list():
                front = _anki_cell(e.get("word"))
                sentence = _anki_cell(e.get("sentence"))
                if sentence:
                    front += "<br><small>" + sentence + "</small>"
                f.write("%s\t%s\n" % (front, _anki_cell(e.get("explanation"))))
        return path


class UsageStats:
    """按日统计：请求次数、输入字符数、输出字符数。"""

    def __init__(self, path, keep_days=USAGE_KEEP_DAYS):
        self.path = path
        self.keep_days = int(keep_days)
        self._lock = threading.RLock()
        raw = _read_json(path, {})
        if not (isinstance(raw, dict) and isinstance(raw.get("days"), dict)):
            if raw not in ({}, None):
                _quarantine(path, "缺少 days 字段")      # 不是本程序写出来的用量文件
            raw = {"days": {}}
        self.data = raw

    def _bucket(self, day=None):
        days = self.data["days"]
        d = day or _today()
        b = days.get(d)
        if not isinstance(b, dict):
            b = {"requests": 0, "chars_in": 0, "chars_out": 0}
            days[d] = b
        for k in ("requests", "chars_in", "chars_out"):
            try:
                b[k] = int(b.get(k, 0) or 0)
            except (TypeError, ValueError):
                b[k] = 0
        return b

    def add(self, chars_in=0, chars_out=0, requests=0):
        """累加今日用量。

        允许传负数：请求发出时先预扣，取消、失败或命中缓存时退回；各项不会小于 0。
        """
        with self._lock:
            b = self._bucket()
            for key, delta in (("requests", requests), ("chars_in", chars_in),
                               ("chars_out", chars_out)):
                try:
                    b[key] = max(0, b[key] + int(delta))
                except (TypeError, ValueError):
                    pass
            self._prune()
            _atomic_write(self.path, self.data)
            return dict(b)

    def today(self):
        with self._lock:
            return dict(self._bucket())

    def total(self):
        with self._lock:
            out = {"requests": 0, "chars_in": 0, "chars_out": 0}
            for b in self.data["days"].values():
                if isinstance(b, dict):
                    for k in out:
                        try:
                            out[k] += int(b.get(k, 0) or 0)
                        except (TypeError, ValueError):
                            pass
            return out

    def reset_today(self):
        with self._lock:
            self.data["days"][_today()] = {"requests": 0, "chars_in": 0, "chars_out": 0}
            _atomic_write(self.path, self.data)

    def would_exceed(self, daily_limit_chars, extra_chars=0):
        """今天再翻译 extra_chars 个字符会不会超过每日上限；0 表示不限。"""
        try:
            limit = int(daily_limit_chars or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit <= 0:
            return False
        today = self.today()
        return today["chars_in"] + int(extra_chars) > limit

    def estimate_cost(self, price_per_million_chars):
        """按「输入+输出字符总数 × 单价(元/百万字符)」估算今日费用。"""
        try:
            price = float(price_per_million_chars or 0)
        except (TypeError, ValueError):
            price = 0.0
        b = self.today()
        return (b["chars_in"] + b["chars_out"]) * price / 1_000_000.0

    def _prune(self):
        days = self.data["days"]
        if len(days) <= self.keep_days:
            return
        for day in sorted(days)[:-self.keep_days]:
            days.pop(day, None)
