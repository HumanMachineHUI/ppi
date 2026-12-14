import json

from app.checks import topic_list

SAMPLE_BODY = "把最想说的一点写在前面，其余留给图片。"
SAMPLE_TOPICS = ["生活记录", "日常", "分享"]


def fixed_suggestion(work: dict, platform: dict) -> dict:
    theme = work["theme"].strip()
    source_title = work["title"].strip()
    source_body = work["body"].strip()
    topics = topic_list(work["topics"])

    if source_title:
        title = source_title
    elif theme:
        title = theme
    else:
        title = "今日记录"
    title = title[: platform["title_limit"]]

    if source_body:
        body = source_body
    elif theme:
        body = f"{theme}\n\n{SAMPLE_BODY}"
    else:
        body = SAMPLE_BODY
    body = body[: platform["body_limit"]]

    if not topics:
        topics = SAMPLE_TOPICS.copy()
    topics = topics[: platform["topic_suggest_max"]]
    return {"title": title, "body": body, "topics": topics}


def topics_json(topics: list[str]) -> str:
    return json.dumps(topics, ensure_ascii=False)
