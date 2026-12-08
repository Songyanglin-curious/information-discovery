import hashlib
import json
import re
from datetime import datetime
from html.parser import HTMLParser


JOB_URL = re.compile(r"https://www\.liepin\.com/(?:job/[0-9]+|a/[A-Za-z0-9]+)\.shtml")
CAMBRIAN_CONTEXT = "https://ziyuan.baidu.com/contexts/cambrian.jsonld"


class DetailMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.structured = []
        self.labels = {}
        self.capture = None
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if self.capture is not None:
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.capture = (tag, "structured")
        elif tag == "span" and "update-time" in classes:
            self.capture = (tag, "headerUpdateLabel")
        elif tag == "section" and "time-factor-wrap" in classes:
            self.capture = (tag, "footerUpdateLabel")

    def handle_data(self, data):
        if self.capture is not None:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if self.capture is None or tag != self.capture[0]:
            return
        field = self.capture[1]
        value = "".join(self.chunks).strip()
        self.capture = None
        self.chunks.clear()
        if not value:
            return
        if field == "structured":
            try:
                block = json.loads(value)
            except ValueError:
                return
            if isinstance(block, dict):
                self.structured.append(block)
        else:
            self.labels.setdefault(field, []).append(value)


def aware_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def read_date_evidence(url, title, captured_at, path):
    captured = aware_time(captured_at)
    if captured is None:
        raise ValueError(f"详情采集时间需为带时区的 ISO 8601 时间：{url}")
    if not JOB_URL.fullmatch(url):
        raise ValueError(f"详情证据需要猎聘原站职位 URL：{url}")
    raw = path.read_bytes()
    markup = DetailMarkup()
    markup.feed(raw.decode("utf-8-sig"))
    markup.close()

    postings = [block for block in markup.structured if block.get("@type") == "JobPosting" and block.get("url") == url]
    if len(postings) != 1 or postings[0].get("title") != title:
        raise ValueError(f"详情页需有唯一且与列表标题和 URL 一致的 JobPosting：{url}")
    posting = postings[0]
    cambrian = [block for block in markup.structured
                if block.get("@context") == CAMBRIAN_CONTEXT and block.get("@id") == url]
    fields = {}
    if isinstance(posting.get("datePosted"), str) and posting["datePosted"].strip():
        fields["JobPosting.datePosted"] = posting["datePosted"]
    if len(cambrian) == 1:
        for key in ("pubDate", "upDate"):
            value = cambrian[0].get(key)
            if isinstance(value, str) and value.strip():
                fields[f"Cambrian.{key}"] = value
    fields.update({key: values[0] for key, values in markup.labels.items() if len(values) == 1})
    if not fields:
        raise ValueError(f"详情页没有可追溯的日期字段：{url}")
    return {"capturedAt": captured.isoformat(), "htmlSha256": hashlib.sha256(raw).hexdigest(), "fields": fields}
