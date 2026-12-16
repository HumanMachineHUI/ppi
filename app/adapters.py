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
    "image_max_mb": 32,
    "ratio_min": 3 / 4,
    "ratio_max": 2 / 1,
    "short_side_min": 720,
    "long_side_min": 960,
    "video_max_hours": 4,
    "video_max_gb": 20,
    "video_formats": ["mp4", "mov"],
    "image_publish_url": "https://creator.xiaohongshu.com/publish/publish?from=menu&target=image",
    "notes_url": "https://creator.xiaohongshu.com/new/note-manager",
}

PLATFORMS = [XIAOHONGSHU]
LATER_PLATFORMS = [
    {"id": "douyin", "name": "抖音", "notes_url": "https://creator.douyin.com/"},
    {"id": "kuaishou", "name": "快手", "notes_url": "https://cp.kuaishou.com/"},
]


def find_platform(platform_id: str) -> dict | None:
    for item in PLATFORMS + LATER_PLATFORMS:
        if item["id"] == platform_id:
            return item
    return None


def platform_name(platform_id: str) -> str:
    item = find_platform(platform_id)
    return item["name"] if item else platform_id
