import re
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from .model import city_name
from .search_saved import matching_term


ITEM_URL = re.compile(r"https://jobs\.ivyea\.com/jobs/[0-9]+")
SITE = "https://jobs.ivyea.com"


def read_feed(path):
    xml = path.read_text(encoding="utf-8-sig")
    if "<!DOCTYPE" in xml.upper():
        raise ValueError("招聘 RSS 不应包含文档类型声明")
    root = ElementTree.fromstring(xml)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None or (channel.findtext("link") or "").rstrip("/") != SITE:
        raise ValueError("请提供 Ivyea Jobs 的 RSS 快照")
    feed_title = channel.findtext("title") or ""
    if not feed_title:
        raise ValueError("招聘 RSS 缺少频道名")
    items = {}
    for entry in channel.findall("item"):
        url = entry.findtext("link") or ""
        if not ITEM_URL.fullmatch(url) or entry.findtext("guid") != url:
            raise ValueError("招聘 RSS 含有无法校验的索引条目")
        if url in items:
            raise ValueError("招聘 RSS 出现重复条目标识")
        try:
            published = parsedate_to_datetime(entry.findtext("pubDate") or "").isoformat()
        except (TypeError, ValueError, OverflowError):
            published = None
        title = entry.findtext("title") or ""
        body = entry.findtext("description") or ""
        items[url] = {"title": title, "text": body, "feedPublishedAt": published}
    return feed_title, items


def read_leads(path, city, terms, *, previous_path=None, recruit_type=None, title_any=()):
    city = city_name(city)
    terms = tuple(dict.fromkeys(" ".join(term.split()) for term in terms))
    titles = tuple(dict.fromkeys(" ".join(term.split()) for term in title_any))
    if not city or not terms or any(not term for term in (*terms, *titles)):
        raise ValueError("招聘 RSS 检索需要城市及非空短语")
    feed, items = read_feed(path)
    comparison = None
    previous = {}
    if previous_path is not None:
        prior_feed, previous = read_feed(previous_path)
        if prior_feed != feed:
            raise ValueError("只能比较同一招聘 RSS 频道的快照")
        earlier, today = set(previous), set(items)
        comparison = {"previousEntries": len(previous), "addedToFeed": len(today - earlier),
                      "noLongerInFeed": len(earlier - today),
                      "changedInFeed": sum(previous[url] != items[url] for url in earlier & today)}
    leads = []
    for url, item in items.items():
        location, _, body = item["text"].partition("\n")
        cities, _, job_type = location.strip().partition(" · ")
        if city not in {city_name(place) for place in re.split(r"[,，、/／]", cities)}:
            continue
        if recruit_type and job_type != recruit_type:
            continue
        title = item["title"]
        if titles and not any(matching_term(term, title) for term in titles):
            continue
        evidence = {term: [field for field, value in (("title", title), ("feed_description", body))
                           if matching_term(term, value)] for term in terms}
        evidence = {term: fields for term, fields in evidence.items() if fields}
        if not evidence:
            continue
        lead = {"indexUrl": url, "title": title, "locationText": location, "recruitType": job_type or None,
                "feedPublishedAt": item["feedPublishedAt"], "matches": evidence}
        if comparison is not None:
            lead["newToFeed"] = url not in previous
        leads.append(lead)
    return {"feed": feed, "city": city, "entryCount": len(items), "leadCount": len(leads),
            "comparison": comparison, "leads": leads}
