import queue
import re
import threading

from app.db import DATA

_jobs: queue.Queue = queue.Queue()
_sessions: dict = {}
_playwright = None
_started = False
_start_lock = threading.Lock()

SCRAPE = """
() => {
  const dateRe = /\\d{4}-\\d{2}-\\d{2}\\s+\\d{2}:\\d{2}/;
  const idRe = /[0-9a-f]{24}/i;
  const skipTitle = new Set(["全部", "已发布", "审核中", "未通过", "平台", "笔记管理"]);
  function nodes(root) {
    const found = [];
    const stack = [root];
    while (stack.length) {
      const current = stack.pop();
      if (!current) continue;
      if (current.shadowRoot) stack.push(current.shadowRoot);
      const children = current.childNodes || [];
      for (const child of children) {
        if (child.nodeType === Node.TEXT_NODE) found.push(child);
        else if (child.nodeType === Node.ELEMENT_NODE) stack.push(child);
      }
    }
    return found;
  }
  function counts(root) {
    const found = [];
    for (const node of nodes(root)) {
      const text = node.textContent.trim();
      if (!/^\\d{1,9}$/.test(text)) continue;
      const around = (node.parentElement && node.parentElement.innerText || "").trim();
      if (dateRe.test(around) && around.length < 24) continue;
      found.push(Number(text));
    }
    return found;
  }
  function titleOf(root) {
    let best = "";
    for (const node of nodes(root)) {
      const text = node.textContent.trim();
      if (text.length < 2 || text.length > 40) continue;
      if (/^\\d{1,9}$/.test(text) || dateRe.test(text) || skipTitle.has(text)) continue;
      if (text.length > best.length) best = text;
    }
    return best;
  }
  const candidates = [];
  const seenEl = new Set();
  function consider(el) {
    if (!el || seenEl.has(el)) return;
    seenEl.add(el);
    const text = (el.innerText || "").trim();
    if (text.length < 8 || text.length > 240) return;
    if (!dateRe.test(text)) return;
    if (counts(el).length < 4 || !titleOf(el)) return;
    candidates.push(el);
    if (el.shadowRoot) {
      for (const child of el.shadowRoot.querySelectorAll("div, li, article, a")) consider(child);
    }
  }
  for (const el of document.querySelectorAll("div, li, article, a")) consider(el);
  const notes = [];
  const seen = new Set();
  for (const el of candidates) {
    if (candidates.some((other) => other !== el && el.contains(other))) continue;
    const values = counts(el);
    const name = titleOf(el);
    const idMatch = (el.outerHTML || "").match(idRe);
    const noteId = idMatch ? idMatch[0].toLowerCase() : "";
    const key = noteId || name;
    if (seen.has(key)) continue;
    seen.add(key);
    notes.push({
      note_id: noteId,
      title: name,
      view_count: values[0],
      comment_count: values[1],
      like_count: values[2],
      collect_count: values[3],
      share_count: values[4] || 0
    });
  }
  return notes;
}
"""

_NOTE_ID = re.compile(r"^[0-9a-f]{24}$")
_COUNT_FIELDS = {
    "view_count": (
        "view_count",
        "viewCount",
        "view_num",
        "read_count",
        "readCount",
        "reads",
        "impression_count",
    ),
    "comment_count": (
        "comments_count",
        "comment_count",
        "commentCount",
        "comment_num",
        "comments",
    ),
    "like_count": (
        "likes",
        "like_count",
        "liked_count",
        "likeCount",
        "like_num",
        "nice_count",
    ),
    "collect_count": (
        "collected_count",
        "collect_count",
        "collectCount",
        "fav_count",
        "collect_num",
        "collected",
    ),
    "share_count": (
        "shared_count",
        "share_count",
        "shareCount",
        "share_num",
        "shares",
    ),
}

LOGIN_WORDS = (
    "短信登录",
    "扫码登录",
    "手机号登录",
    "密码登录",
    "验证码登录",
    "登录后推荐",
    "登录后查看",
    "请登录",
    "立即登录",
)


def _ensure_worker() -> None:
    global _started
    with _start_lock:
        if _started:
            return
        threading.Thread(target=_worker, name="note-fetch", daemon=True).start()
        _started = True


def _worker() -> None:
    while True:
        platform_id, url, done = _jobs.get()
        try:
            done.put(_read(platform_id, url))
        except Exception as exc:
            done.put(exc)


def _launch(platform_id: str, playwright):
    profile = DATA / "browsers" / platform_id
    profile.mkdir(parents=True, exist_ok=True)
    last_error = None
    for channel in ("chrome", "msedge"):
        try:
            context = playwright.chromium.launch_persistent_context(
                str(profile),
                channel=channel,
                headless=False,
                locale="zh-CN",
                viewport={"width": 1280, "height": 900},
            )
            page = context.pages[0] if context.pages else context.new_page()
            return {"context": context, "page": page}
        except Exception as exc:
            last_error = exc
    raise RuntimeError("没找到 Chrome 或 Edge") from last_error


def _browser():
    global _playwright
    if _playwright is None:
        from playwright.sync_api import sync_playwright

        _playwright = sync_playwright().start()
    return _playwright


def _drop(platform_id: str) -> None:
    session = _sessions.pop(platform_id, None)
    if session is None:
        return
    try:
        session["context"].close()
    except Exception:
        pass


def _closed(exc: Exception) -> bool:
    text = str(exc)
    return "has been closed" in text or "Target closed" in text or "Browser closed" in text


def _read(platform_id: str, url: str) -> dict:
    try:
        return _read_open(platform_id, url)
    except Exception as exc:
        if not _closed(exc):
            raise
        _drop(platform_id)
        return _read_open(platform_id, url)


def _watch(session) -> None:
    if session.get("watched"):
        return
    session["payloads"] = []

    def on_response(response) -> None:
        ctype = (response.headers.get("content-type") or "").lower()
        if "json" not in ctype:
            return
        try:
            session["payloads"].append(response.json())
        except Exception:
            pass

    session["page"].on("response", on_response)
    session["watched"] = True


def _read_open(platform_id: str, url: str) -> dict:
    session = _sessions.get(platform_id)
    if session is None:
        session = _launch(platform_id, _browser())
        _sessions[platform_id] = session
    page = session["page"]
    try:
        if page.is_closed():
            page = session["context"].new_page()
            session["page"] = page
            session["watched"] = False
        _watch(session)
        session["payloads"] = []
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.bring_to_front()
    except Exception:
        _drop(platform_id)
        raise
    notes = []
    for _ in range(8):
        try:
            if _needs_login(page):
                return {"need_login": True, "notes": []}
            notes = _merge(_notes_from_payloads(session.get("payloads") or []), page.evaluate(SCRAPE))
            if notes:
                break
        except Exception as exc:
            if not _page_moved(exc):
                raise
        page.wait_for_timeout(1000)
    if _needs_login(page):
        return {"need_login": True, "notes": []}
    if not notes:
        _remember(page, session.get("payloads") or [])
    return {"need_login": False, "notes": notes}


def _as_int(value):
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 999_999_999 else None
    if isinstance(value, str) and value.isdigit() and len(value) <= 9:
        return int(value)
    return None


def _note_dict(obj: dict) -> dict | None:
    pool: dict = {}
    for key, value in obj.items():
        pool.setdefault(key, value)
        if isinstance(value, dict):
            for child_key, child in value.items():
                pool.setdefault(child_key, child)
    note_id = ""
    for value in pool.values():
        if isinstance(value, str) and _NOTE_ID.match(value):
            note_id = value
            break
    if not note_id:
        return None
    counts = {}
    for name, keys in _COUNT_FIELDS.items():
        for key in keys:
            number = _as_int(pool.get(key))
            if number is not None:
                counts[name] = number
                break
    if len(counts) < 3:
        return None
    title = ""
    for key in ("display_title", "title", "name"):
        value = pool.get(key)
        if isinstance(value, str) and value.strip() and not _NOTE_ID.match(value.strip()):
            title = value.strip()
            break
    return {
        "note_id": note_id,
        "title": title,
        "view_count": counts.get("view_count", 0),
        "comment_count": counts.get("comment_count", 0),
        "like_count": counts.get("like_count", 0),
        "collect_count": counts.get("collect_count", 0),
        "share_count": counts.get("share_count", 0),
    }


def _notes_from_payloads(payloads: list) -> list:
    found = []
    seen = set()

    def walk(node) -> None:
        if isinstance(node, dict):
            note = _note_dict(node)
            if note and note["note_id"] not in seen:
                seen.add(note["note_id"])
                found.append(note)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for payload in payloads:
        walk(payload)
    return found


def _same_counts(left: dict, right: dict) -> bool:
    return all(
        left.get(name) == right.get(name)
        for name in ("view_count", "comment_count", "like_count", "collect_count", "share_count")
    )


def _merge(primary: list, extra: list) -> list:
    notes = list(primary)
    seen = {note.get("note_id") or note.get("title") for note in notes}
    for note in extra:
        if not note.get("note_id") and any(_same_counts(note, existing) for existing in notes):
            continue
        key = note.get("note_id") or note.get("title")
        if key and key not in seen:
            seen.add(key)
            notes.append(note)
    return notes


def _remember(page, payloads: list) -> None:
    try:
        text = page.locator("body").inner_text(timeout=3000)[:800]
    except Exception:
        text = ""
    lines = [page.url, "", text, ""]
    for payload in payloads[:6]:
        lines.append(_keys(payload))
    try:
        (DATA / "fetch-last.txt").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


def _keys(node, path: str = "$", rows: list | None = None, depth: int = 0) -> str:
    if rows is None:
        rows = []
    if len(rows) >= 40 or depth > 6:
        return "\n".join(rows)
    if isinstance(node, dict):
        ints = {key: value for key, value in node.items() if _as_int(value) is not None}
        has_id = any(isinstance(value, str) and _NOTE_ID.match(value) for value in node.values())
        if ints or has_id:
            rows.append(f"{path} id={has_id} {ints}")
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                _keys(value, f"{path}.{key}", rows, depth + 1)
    elif isinstance(node, list) and node:
        _keys(node[0], path + "[]", rows, depth + 1)
    return "\n".join(rows)


def _page_moved(exc: Exception) -> bool:
    text = str(exc)
    return (
        "Execution context was destroyed" in text
        or "navigation" in text.lower()
        or "Target closed" in text
    )


def _needs_login(page) -> bool:
    if "login" in page.url.lower():
        return True
    try:
        body = page.locator("body").inner_text(timeout=3000)[:2000]
    except Exception:
        return False
    return any(word in body for word in LOGIN_WORDS)


def read_notes(platform_id: str, url: str) -> dict:
    _ensure_worker()
    done: queue.Queue = queue.Queue(1)
    _jobs.put((platform_id, url, done))
    result = done.get()
    if isinstance(result, Exception):
        raise result
    return result
