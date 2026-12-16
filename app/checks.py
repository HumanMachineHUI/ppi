import json


def image_shape_warnings(index: int, width: int, height: int, platform: dict) -> list[dict]:
    warnings = []
    if width <= 0 or height <= 0:
        return warnings
    ratio = width / height
    if ratio < platform["ratio_min"] or ratio > platform["ratio_max"]:
        warnings.append(
            {
                "level": "warn",
                "message": (
                    f"第 {index} 张不在建议的 3:4 到 2:1 之间，"
                    f"现在是 {width}×{height}"
                ),
            }
        )
    short_side, long_side = sorted((width, height))
    short_min = platform["short_side_min"]
    long_min = platform["long_side_min"]
    if short_side < short_min or long_side < long_min:
        warnings.append(
            {
                "level": "warn",
                "message": (
                    f"第 {index} 张分辨率偏低，较短边建议不低于 {short_min}、"
                    f"较长边不低于 {long_min}，现在是 {width}×{height}"
                ),
            }
        )
    return warnings


def topic_list(raw: str) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def check_image_version(version: dict, assets: list[dict], platform: dict) -> list[dict]:
    issues: list[dict] = []
    title = version["title"].strip()
    body = version["body"].strip()
    topics = topic_list(version["topics"])
    title_limit = platform["title_limit"]
    body_limit = platform["body_limit"]
    topic_limit = platform["topic_limit"]
    topic_min = platform["topic_suggest_min"]
    topic_max = platform["topic_suggest_max"]

    if not title:
        issues.append({"level": "block", "message": "标题还是空的"})
    elif len(title) > title_limit:
        issues.append(
            {
                "level": "block",
                "message": f"标题超过 {title_limit} 字，现在是 {len(title)} 字",
            }
        )

    if not body:
        issues.append({"level": "block", "message": "正文还是空的"})
    elif len(body) > body_limit:
        issues.append(
            {
                "level": "block",
                "message": f"正文超过 {body_limit} 字，现在是 {len(body)} 字",
            }
        )

    count = len(topics)
    if count > topic_limit:
        issues.append(
            {
                "level": "block",
                "message": f"话题超过 {topic_limit} 个，现在是 {count} 个",
            }
        )
    elif count < topic_min or count > topic_max:
        issues.append(
            {
                "level": "warn",
                "message": f"话题建议 {topic_min} 到 {topic_max} 个，现在是 {count} 个",
            }
        )

    image_count = len(assets)
    image_min = platform["image_min"]
    image_max = platform["image_max"]
    if image_count < image_min:
        issues.append(
            {
                "level": "block",
                "message": f"至少需要 {image_min} 张图片，现在是 {image_count} 张",
            }
        )
    elif image_count > image_max:
        issues.append(
            {
                "level": "block",
                "message": f"最多 {image_max} 张图片，现在是 {image_count} 张",
            }
        )

    for index, asset in enumerate(assets, start=1):
        issues.extend(
            image_shape_warnings(index, asset["width"], asset["height"], platform)
        )
    return issues
