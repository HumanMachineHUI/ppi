XIAOHONGSHU = {
    "id": "xiaohongshu",
    "name": "小红书",
    "content_types": ["image", "video"],
    "title_limit": 20,
    "body_limit": 1000,
    "topic_suggest_min": 3,
    "topic_suggest_max": 5,
    "topic_limit": 10,
    "image_min": 1,
    "image_max": 18,
    "publish_url": "https://creator.xiaohongshu.com",
}

PLATFORMS = [XIAOHONGSHU]


def platform_name(platform_id: str) -> str:
    for item in PLATFORMS:
        if item["id"] == platform_id:
            return item["name"]
    return platform_id
