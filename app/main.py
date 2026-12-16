import io
import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app.adapters import (
    LATER_PLATFORMS,
    PLATFORMS,
    XIAOHONGSHU,
    find_platform,
    platform_name,
)
from app.checks import check_image_version, topic_list
from app.db import (
    DATA,
    add_assets,
    create_work,
    delete_asset,
    get_asset,
    get_version,
    get_work,
    init_db,
    list_assets,
    list_works,
    mark_suggestion,
    move_source_asset,
    move_version_asset,
    parse_topics,
    pending_suggestion,
    replace_pending,
    now,
    save_publish_mark,
    save_version_stats,
    set_version_status,
    sync_version_assets,
    take_pending_suggestion,
    topics_text,
    update_image_work,
    update_source_fields,
    update_video_work,
    write_version_fields,
)
from app.media import (
    MAX_MB,
    MEDIA_TYPES,
    ImageRejected,
    display_name,
    inspect_image,
    original_path,
    remove_original,
    write_original,
)
from app.suggest import fixed_suggestion, topics_json

ROOT = Path(__file__).resolve().parent.parent
config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

init_db()

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=config["session_secret"])
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.auto_reload = True

TYPE_LABELS = {"image": "图文", "video": "视频"}
STATUS_LABELS = {
    "draft": "编辑中",
    "ready": "待发布",
    "published": "已标记发布",
}
UPLOAD_ERRORS = {
    "type": "只接收 jpg、png、webp。",
    "size": f"单张图片不能超过 {XIAOHONGSHU['image_max_mb']}MB。",
    "count": f"图文最多 {XIAOHONGSHU['image_max']} 张图片。",
    "read": "有图片无法读取。",
    "empty": "先选择要上传的图片。",
}


def logged_in(request: Request) -> bool:
    return request.session.get("user") == config["admin_username"]


def login_redirect():
    return RedirectResponse("/login", status_code=303)


def work_label(title: str, theme: str) -> str:
    return title.strip() or theme.strip() or "未命名"


def editor_redirect(work_id: int, *, saved: bool = False, error: str = ""):
    query = []
    if saved:
        query.append("saved=1")
    if error:
        query.append(f"error={error}")
    suffix = f"?{'&'.join(query)}" if query else ""
    return RedirectResponse(f"/works/{work_id}{suffix}", status_code=303)


def require_image(request: Request, work_id: int):
    if not logged_in(request):
        return login_redirect()
    work = get_work(work_id)
    if work is None or work["content_type"] != "image":
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    return None


def save_image_text(
    work_id: int,
    theme: str,
    title: str,
    body: str,
    topics: str,
    version_title: str,
    version_body: str,
    version_topics: str,
    *,
    include_version: bool,
) -> bool:
    source_topics = parse_topics(topics)
    if include_version:
        return update_image_work(
            work_id,
            XIAOHONGSHU["id"],
            theme.strip(),
            title.strip(),
            body.strip(),
            source_topics,
            version_title.strip(),
            version_body.strip(),
            parse_topics(version_topics),
        )
    return update_source_fields(
        work_id,
        theme.strip(),
        title.strip(),
        body.strip(),
        source_topics,
    )


def editor_context(work: dict, saved: bool, error_code: str) -> dict:
    work_id = work["id"]
    version = get_version(work_id, XIAOHONGSHU["id"])
    if version is None:
        raise HTTPException(status_code=404, detail="找不到小红书版本")
    version_assets = sync_version_assets(work_id, XIAOHONGSHU["id"])
    issues = check_image_version(version, version_assets, XIAOHONGSHU)
    ready = not any(item["level"] == "block" for item in issues)
    set_version_status(work_id, XIAOHONGSHU["id"], "ready" if ready else "draft")
    pending = pending_suggestion(version["id"])
    suggestion = None
    if pending is not None:
        suggestion = {
            "id": pending["id"],
            "title": pending["title"],
            "body": pending["body"],
            "topics_label": "、".join(topic_list(pending["topics"])),
        }
    return {
        "work": get_work(work_id),
        "version": get_version(work_id, XIAOHONGSHU["id"]),
        "source_topics": topics_text(get_work(work_id)["topics"]),
        "version_topics": topics_text(get_version(work_id, XIAOHONGSHU["id"])["topics"]),
        "platform": XIAOHONGSHU,
        "source_assets": list_assets(work_id),
        "version_assets": version_assets,
        "issues": issues,
        "ready": ready,
        "suggestion": suggestion,
        "max_mb": MAX_MB,
        "saved": saved,
        "error": UPLOAD_ERRORS.get(error_code, ""),
    }


@app.get("/")
def home(request: Request):
    if logged_in(request):
        return RedirectResponse("/works", status_code=303)
    return RedirectResponse("/login", status_code=303)


@app.get("/login")
def login_page(request: Request):
    if logged_in(request):
        return RedirectResponse("/works", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": ""})


@app.post("/login")
def login(request: Request, username: str = Form(), password: str = Form()):
    if username == config["admin_username"] and password == config["admin_password"]:
        request.session["user"] = username
        return RedirectResponse("/works", status_code=303)
    return templates.TemplateResponse(
        request,
        "login.html",
        {"error": "账号或密码不正确"},
        status_code=401,
    )


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


def count_text(value: int | None) -> str:
    return "" if value is None else str(value)


def parse_count(value: str) -> int | None:
    text = value.strip()
    if not text.isdigit() or len(text) > 9:
        return None
    return int(text)


def version_board(work: dict, version: dict) -> dict:
    return {
        "platform": version["platform"],
        "name": platform_name(version["platform"]),
        "status_label": STATUS_LABELS.get(version["status"], version["status"]),
        "checklist": work["content_type"] == "image"
        and version["status"] in {"ready", "published"},
        "view_count": count_text(version["view_count"]),
        "like_count": count_text(version["like_count"]),
        "collect_count": count_text(version["collect_count"]),
        "comment_count": count_text(version["comment_count"]),
        "share_count": count_text(version["share_count"]),
        "stats_at": version["stats_at"] or "",
        "notes_url": XIAOHONGSHU["notes_url"]
        if version["platform"] == XIAOHONGSHU["id"]
        else "",
    }


@app.get("/works")
def works_page(request: Request):
    if not logged_in(request):
        return login_redirect()
    works = []
    for work in list_works():
        works.append(
            {
                "id": work["id"],
                "type_label": TYPE_LABELS.get(work["content_type"], work["content_type"]),
                "label": work_label(work["title"], work["theme"]),
                "updated_at": work["updated_at"],
                "versions": [
                    version_board(work, version) for version in work["versions"]
                ],
            }
        )
    return templates.TemplateResponse(
        request,
        "works.html",
        {"works": works, "sync": LAST_SYNC, "notes_url": XIAOHONGSHU["notes_url"]},
    )


@app.get("/works/{work_id}/data")
def work_data_page(
    request: Request,
    work_id: int,
    saved: str = "",
    error: str = "",
    fetch: str = "",
    fetch_name: str = "",
):
    if not logged_in(request):
        return login_redirect()
    work = get_work(work_id)
    if work is None:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    stored = {
        version["platform"]: version
        for version in list_works()
        if version["id"] == work_id
        for version in version["versions"]
    }
    rows = []
    for platform in PLATFORMS + LATER_PLATFORMS:
        version = stored.get(platform["id"])
        if version is None:
            rows.append(
                {
                    "name": platform["name"],
                    "platform": platform["id"],
                    "ready": False,
                }
            )
            continue
        rows.append({"ready": True, **version_board(work, version)})
    return templates.TemplateResponse(
        request,
        "data.html",
        {
            "work": work,
            "label": work_label(work["title"], work["theme"]),
            "type_label": TYPE_LABELS.get(work["content_type"], work["content_type"]),
            "rows": rows,
            "saved": saved == "1",
            "error": error == "1",
            "sync": LAST_SYNC,
            "fetch": fetch
            if fetch in {"login", "empty", "done", "error", "browser", "missing", "unmatched"}
            else "",
            "fetch_name": fetch_name,
        },
    )


@app.post("/works/{work_id}/stats")
def save_work_stats(
    request: Request,
    work_id: int,
    platform: str = Form(""),
    view_count: str = Form(""),
    like_count: str = Form(""),
    collect_count: str = Form(""),
    comment_count: str = Form(""),
    share_count: str = Form("0"),
):
    if not logged_in(request):
        return login_redirect()
    if get_work(work_id) is None or get_version(work_id, platform) is None:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    counts = [
        parse_count(view_count),
        parse_count(like_count),
        parse_count(collect_count),
        parse_count(comment_count),
        parse_count(share_count),
    ]
    if any(item is None for item in counts):
        return RedirectResponse(f"/works/{work_id}/data?error=1", status_code=303)
    save_version_stats(work_id, platform, *counts)
    return RedirectResponse(f"/works/{work_id}/data?saved=1", status_code=303)


NOTE_ID = re.compile(r"(?:explore|note)/([0-9a-f]{24})", re.I)
LAST_SYNC: dict = {}


def stat_value(value) -> int | None:
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 999_999_999 else None
    return parse_count(str(value))


def apply_synced_notes(platform_id: str, incoming: list) -> dict:
    versions = []
    for work in list_works():
        for version in work["versions"]:
            if version["platform"] != platform_id:
                continue
            versions.append({**version, "work_title": work["title"], "work_id": work["id"]})
    updated = []
    unmatched = []
    updated_ids = set()
    loose = []
    for note in incoming[:50]:
        if not isinstance(note, dict):
            continue
        counts = [
            stat_value(note.get("view_count")),
            stat_value(note.get("like_count")),
            stat_value(note.get("collect_count")),
            stat_value(note.get("comment_count")),
            stat_value(note.get("share_count")),
        ]
        if any(item is None for item in counts):
            continue
        raw_id = str(note.get("note_id") or "")
        found = NOTE_ID.search(raw_id)
        if found:
            note = {**note, "note_id": found.group(1)}
        matched = match_note(note, versions)
        label = str(note.get("title") or note.get("note_id") or "").strip()
        if matched is None:
            if not str(note.get("note_id") or "").strip():
                loose.append((counts, label))
            elif label:
                unmatched.append(label)
            continue
        save_version_stats(matched["work_id"], platform_id, *counts)
        updated_ids.add(matched["work_id"])
        updated.append(matched.get("work_title") or label)
    if len(loose) == 1:
        open_versions = [
            version
            for version in versions
            if str(version.get("note_url") or "").strip() and version["work_id"] not in updated_ids
        ]
        if len(open_versions) == 1:
            counts, label = loose[0]
            save_version_stats(open_versions[0]["work_id"], platform_id, *counts)
            updated.append(open_versions[0].get("work_title") or label)
        elif open_versions and loose[0][1]:
            unmatched.append(loose[0][1])
    else:
        for _, label in loose:
            if label:
                unmatched.append(label)
    LAST_SYNC.clear()
    LAST_SYNC.update(
        {
            "at": now(),
            "updated": updated,
            "unmatched": unmatched,
            "empty": len(incoming) == 0,
        }
    )
    return LAST_SYNC


def match_note(note: dict, versions: list[dict]) -> dict | None:
    note_id = str(note.get("note_id") or "")
    title = str(note.get("title") or "").strip()
    if note_id:
        for version in versions:
            if note_id in str(version.get("note_url") or ""):
                return version
    if title:
        for version in versions:
            if title in {str(version.get("title") or "").strip(), str(version.get("work_title") or "").strip()}:
                return version
    return None


@app.post("/sync/xiaohongshu")
async def sync_xiaohongshu(request: Request):
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="只接受本机同步")
    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="同步内容无法读取")
    incoming = body.get("notes") if isinstance(body, dict) else None
    if not isinstance(incoming, list):
        raise HTTPException(status_code=400, detail="没有笔记列表")
    return apply_synced_notes(XIAOHONGSHU["id"], incoming)


@app.post("/works/{work_id}/fetch/{platform_id}")
def fetch_platform_data(request: Request, work_id: int, platform_id: str):
    if not logged_in(request):
        return login_redirect()
    if get_work(work_id) is None:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    platform = find_platform(platform_id)
    if platform is None:
        raise HTTPException(status_code=404, detail="没有这个平台")
    name = quote(platform["name"])
    target = f"/works/{work_id}/data"
    url = platform.get("notes_url") or ""
    if not url:
        return RedirectResponse(f"{target}?fetch=missing&fetch_name={name}", status_code=303)
    try:
        from app.fetch_notes import read_notes

        result = read_notes(platform_id, url)
    except Exception as exc:
        print(f"获取数据 {platform_id}: {exc}", flush=True)
        kind = "browser" if "没找到 Chrome" in str(exc) else "error"
        return RedirectResponse(f"{target}?fetch={kind}&fetch_name={name}", status_code=303)
    if result["need_login"]:
        return RedirectResponse(f"{target}?fetch=login&fetch_name={name}", status_code=303)
    summary = apply_synced_notes(platform_id, result["notes"])
    if summary["empty"]:
        return RedirectResponse(f"{target}?fetch=empty&fetch_name={name}", status_code=303)
    if not summary["updated"]:
        return RedirectResponse(f"{target}?fetch=unmatched&fetch_name={name}", status_code=303)
    return RedirectResponse(f"{target}?fetch=done&fetch_name={name}", status_code=303)


@app.get("/works/new")
def new_work_page(request: Request):
    if not logged_in(request):
        return login_redirect()
    return templates.TemplateResponse(request, "new.html", {})


@app.post("/works")
def create_work_route(request: Request, content_type: str = Form()):
    if not logged_in(request):
        return login_redirect()
    if content_type not in ("image", "video"):
        raise HTTPException(status_code=400, detail="未知的内容类型")
    platform_ids = [
        item["id"] for item in PLATFORMS if content_type in item["content_types"]
    ]
    work_id = create_work(content_type, platform_ids)
    return RedirectResponse(f"/works/{work_id}", status_code=303)


@app.get("/works/{work_id}/assets/{asset_id}")
def asset_file(request: Request, work_id: int, asset_id: int):
    if not logged_in(request):
        return login_redirect()
    asset = get_asset(work_id, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="找不到这张图片")
    path = original_path(work_id, asset["stored_name"])
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="找不到这张图片")
    return FileResponse(path, media_type=MEDIA_TYPES[path.suffix])


@app.get("/works/{work_id}")
def work_page(request: Request, work_id: int, saved: int = 0, error: str = ""):
    if not logged_in(request):
        return login_redirect()
    work = get_work(work_id)
    if work is None:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    if work["content_type"] == "video":
        return templates.TemplateResponse(
            request,
            "video.html",
            {"work": work, "saved": saved == 1},
        )
    return templates.TemplateResponse(
        request,
        "edit.html",
        editor_context(work, saved == 1, error),
    )


@app.post("/works/{work_id}")
def save_work(
    request: Request,
    work_id: int,
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
    version_title: str = Form(""),
    version_body: str = Form(""),
    version_topics: str = Form(""),
):
    if not logged_in(request):
        return login_redirect()
    work = get_work(work_id)
    if work is None:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    if work["content_type"] == "video":
        ok = update_video_work(work_id, theme.strip(), title.strip())
    else:
        ok = save_image_text(
            work_id,
            theme,
            title,
            body,
            topics,
            version_title,
            version_body,
            version_topics,
            include_version=True,
        )
    if not ok:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    return editor_redirect(work_id, saved=True)


@app.post("/works/{work_id}/assets")
async def upload_assets(
    request: Request,
    work_id: int,
    files: list[UploadFile] = File(default=[]),
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
    version_title: str = Form(""),
    version_body: str = Form(""),
    version_topics: str = Form(""),
):
    blocked = require_image(request, work_id)
    if blocked:
        return blocked
    if not save_image_text(
        work_id,
        theme,
        title,
        body,
        topics,
        version_title,
        version_body,
        version_topics,
        include_version=True,
    ):
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    selected = [item for item in files if item.filename]
    if not selected:
        return editor_redirect(work_id, saved=True, error="empty")
    prepared = []
    try:
        for item in selected:
            data = await item.read()
            ext, width, height = inspect_image(data)
            prepared.append(
                {
                    "data": data,
                    "ext": ext,
                    "width": width,
                    "height": height,
                    "original_name": display_name(item.filename or ""),
                }
            )
    except ImageRejected as exc:
        return editor_redirect(work_id, saved=True, error=exc.code)
    if len(list_assets(work_id)) + len(prepared) > XIAOHONGSHU["image_max"]:
        return editor_redirect(work_id, saved=True, error="count")
    stored_names: list[str] = []
    try:
        for item in prepared:
            stored_name = write_original(work_id, item["data"], item["ext"])
            item["stored_name"] = stored_name
            stored_names.append(stored_name)
        add_assets(work_id, XIAOHONGSHU["id"], prepared)
    except Exception:
        for stored_name in stored_names:
            remove_original(work_id, stored_name)
        raise
    return editor_redirect(work_id, saved=True)


@app.post("/works/{work_id}/assets/{asset_id}/delete")
def remove_asset(
    request: Request,
    work_id: int,
    asset_id: int,
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
    version_title: str = Form(""),
    version_body: str = Form(""),
    version_topics: str = Form(""),
):
    blocked = require_image(request, work_id)
    if blocked:
        return blocked
    if not save_image_text(
        work_id,
        theme,
        title,
        body,
        topics,
        version_title,
        version_body,
        version_topics,
        include_version=True,
    ):
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    stored_name = delete_asset(work_id, asset_id, XIAOHONGSHU["id"])
    if stored_name is None:
        raise HTTPException(status_code=404, detail="找不到这张图片")
    remove_original(work_id, stored_name)
    return editor_redirect(work_id, saved=True)


@app.post("/works/{work_id}/assets/{asset_id}/move/{direction}")
def move_asset(
    request: Request,
    work_id: int,
    asset_id: int,
    direction: str,
    scope: str = Form(),
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
    version_title: str = Form(""),
    version_body: str = Form(""),
    version_topics: str = Form(""),
):
    blocked = require_image(request, work_id)
    if blocked:
        return blocked
    if direction not in {"up", "down"} or scope not in {"source", "version"}:
        raise HTTPException(status_code=400, detail="无法调整这张图片")
    if not save_image_text(
        work_id,
        theme,
        title,
        body,
        topics,
        version_title,
        version_body,
        version_topics,
        include_version=True,
    ):
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    if scope == "source":
        moved = move_source_asset(work_id, asset_id, direction)
    else:
        moved = move_version_asset(work_id, XIAOHONGSHU["id"], asset_id, direction)
    if not moved:
        raise HTTPException(status_code=404, detail="找不到这张图片")
    return editor_redirect(work_id, saved=True)


@app.post("/works/{work_id}/suggestion")
def generate_suggestion(
    request: Request,
    work_id: int,
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
    version_title: str = Form(""),
    version_body: str = Form(""),
    version_topics: str = Form(""),
):
    blocked = require_image(request, work_id)
    if blocked:
        return blocked
    if not save_image_text(
        work_id,
        theme,
        title,
        body,
        topics,
        version_title,
        version_body,
        version_topics,
        include_version=True,
    ):
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    work = get_work(work_id)
    version = get_version(work_id, XIAOHONGSHU["id"])
    if work is None or version is None:
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    payload = fixed_suggestion(work, XIAOHONGSHU)
    replace_pending(
        version["id"],
        payload["title"],
        payload["body"],
        topics_json(payload["topics"]),
    )
    return editor_redirect(work_id, saved=True)


@app.post("/works/{work_id}/suggestion/{suggestion_id}/accept")
def accept_suggestion(
    request: Request,
    work_id: int,
    suggestion_id: int,
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
):
    blocked = require_image(request, work_id)
    if blocked:
        return blocked
    if not save_image_text(
        work_id,
        theme,
        title,
        body,
        topics,
        "",
        "",
        "",
        include_version=False,
    ):
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    version = get_version(work_id, XIAOHONGSHU["id"])
    if version is None:
        raise HTTPException(status_code=404, detail="找不到小红书版本")
    suggestion = take_pending_suggestion(suggestion_id, version["id"])
    if suggestion is not None:
        write_version_fields(
            work_id,
            XIAOHONGSHU["id"],
            suggestion["title"],
            suggestion["body"],
            suggestion["topics"],
        )
        mark_suggestion(suggestion_id, "accepted")
    return editor_redirect(work_id, saved=True)


@app.post("/works/{work_id}/suggestion/{suggestion_id}/discard")
def discard_suggestion(
    request: Request,
    work_id: int,
    suggestion_id: int,
    theme: str = Form(""),
    title: str = Form(""),
    body: str = Form(""),
    topics: str = Form(""),
    version_title: str = Form(""),
    version_body: str = Form(""),
    version_topics: str = Form(""),
):
    blocked = require_image(request, work_id)
    if blocked:
        return blocked
    if not save_image_text(
        work_id,
        theme,
        title,
        body,
        topics,
        version_title,
        version_body,
        version_topics,
        include_version=True,
    ):
        raise HTTPException(status_code=404, detail="找不到这篇图文")
    version = get_version(work_id, XIAOHONGSHU["id"])
    if version is None:
        raise HTTPException(status_code=404, detail="找不到小红书版本")
    suggestion = take_pending_suggestion(suggestion_id, version["id"])
    if suggestion is not None:
        mark_suggestion(suggestion_id, "discarded")
    return editor_redirect(work_id, saved=True)


def publish_gate(request: Request, work_id: int):
    if not logged_in(request):
        return login_redirect()
    work = get_work(work_id)
    if work is None:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    if work["content_type"] != "image":
        return RedirectResponse(f"/works/{work_id}", status_code=303)
    version = get_version(work_id, XIAOHONGSHU["id"])
    if version is None:
        raise HTTPException(status_code=404, detail="找不到小红书版本")
    assets = sync_version_assets(work_id, XIAOHONGSHU["id"])
    blocked = any(
        item["level"] == "block"
        for item in check_image_version(version, assets, XIAOHONGSHU)
    )
    if version["status"] != "published":
        if blocked:
            return RedirectResponse(f"/works/{work_id}", status_code=303)
        set_version_status(work_id, XIAOHONGSHU["id"], "ready")
        version = get_version(work_id, XIAOHONGSHU["id"])
    return {"work": work, "version": version, "assets": assets}


def write_ordered_export(work_id: int, assets: list[dict]) -> Path:
    folder = (DATA / "publish" / str(work_id)).resolve()
    root = (DATA / "publish").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if folder.parent != root:
        raise HTTPException(status_code=404, detail="找不到这篇作品")
    expected: set[str] = set()
    for index, asset in enumerate(assets, start=1):
        source = original_path(work_id, asset["stored_name"])
        if source is None or not source.is_file():
            raise HTTPException(status_code=404, detail="有图片文件找不到了")
        name = f"{index:02d}{source.suffix.lower()}"
        expected.add(name)
        shutil.copyfile(source, folder / name)
    for child in folder.iterdir():
        if child.is_file() and child.name not in expected:
            child.unlink()
    return folder


def download_filename(title: str) -> str:
    cleaned = "".join(ch for ch in title.strip() if ch not in '\\/:*?"<>|\r\n\t')
    cleaned = cleaned[:40] or "素材"
    return f"{cleaned}-小红书.zip"


def valid_note_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


@app.get("/works/{work_id}/publish")
def publish_page(
    request: Request,
    work_id: int,
    marked: str = "",
    error: str = "",
    opened: str = "",
):
    result = publish_gate(request, work_id)
    if isinstance(result, RedirectResponse):
        return result
    version = result["version"]
    return templates.TemplateResponse(
        request,
        "publish.html",
        {
            "work": result["work"],
            "version": version,
            "assets": result["assets"],
            "topics": topic_list(version["topics"]),
            "platform": XIAOHONGSHU,
            "image_warnings": [
                item["message"]
                for item in check_image_version(version, result["assets"], XIAOHONGSHU)
                if item["level"] == "warn" and item["message"].startswith("第 ")
            ],
            "opened": opened == "1",
            "marked": marked if marked in {"ready", "published"} else "",
            "error": {
                "url": "请粘贴以 http 或 https 开头的笔记链接。",
                "folder": "图片文件夹没能打开，可以改用下载压缩包。",
            }.get(error, ""),
        },
    )


@app.post("/works/{work_id}/publish")
def save_publish(request: Request, work_id: int, note_url: str = Form("")):
    result = publish_gate(request, work_id)
    if isinstance(result, RedirectResponse):
        return result
    note_url = note_url.strip()
    if not note_url:
        save_publish_mark(work_id, XIAOHONGSHU["id"], "", "ready")
        return RedirectResponse(f"/works/{work_id}/publish?marked=ready", status_code=303)
    if not valid_note_url(note_url):
        return RedirectResponse(f"/works/{work_id}/publish?error=url", status_code=303)
    save_publish_mark(work_id, XIAOHONGSHU["id"], note_url, "published")
    return RedirectResponse(f"/works/{work_id}/publish?marked=published", status_code=303)


@app.post("/works/{work_id}/open-folder")
def open_image_folder(request: Request, work_id: int):
    result = publish_gate(request, work_id)
    if isinstance(result, RedirectResponse):
        return result
    try:
        folder = write_ordered_export(work_id, result["assets"])
        startfile = getattr(os, "startfile", None)
        if startfile is None:
            raise OSError("当前系统打不开文件夹")
        startfile(folder)
    except OSError:
        return RedirectResponse(f"/works/{work_id}/publish?error=folder", status_code=303)
    return RedirectResponse(f"/works/{work_id}/publish?opened=1", status_code=303)


@app.get("/works/{work_id}/download")
def download_assets(request: Request, work_id: int):
    result = publish_gate(request, work_id)
    if isinstance(result, RedirectResponse):
        return result
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, asset in enumerate(result["assets"], start=1):
            path = original_path(work_id, asset["stored_name"])
            if path is None or not path.exists():
                raise HTTPException(status_code=404, detail="有图片文件找不到了")
            archive.write(path, arcname=f"{index:02d}{path.suffix.lower()}")
    filename = download_filename(result["version"]["title"] or result["work"]["title"])
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
