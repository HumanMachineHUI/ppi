chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || message.type !== "notes") {
    return;
  }
  fetch("http://127.0.0.1:8000/sync/xiaohongshu", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ notes: message.notes || [] }),
  })
    .then((response) => response.json())
    .then((data) => sendResponse(data))
    .catch((error) => sendResponse({ ok: false, error: String(error) }));
  return true;
});
