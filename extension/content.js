const NOTE_ID = /(?:explore|note)\/([0-9a-f]{24})/i;

function numberNodes(root) {
  const found = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const text = node.textContent.trim();
    if (/^\d{1,9}$/.test(text)) {
      found.push(Number(text));
    }
  }
  return found;
}

function titleIn(root) {
  let best = "";
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const text = node.textContent.trim();
    if (text.length < 2 || text.length > 40) {
      continue;
    }
    if (/^\d{1,9}$/.test(text) || /^\d{4}-\d{2}-\d{2}/.test(text)) {
      continue;
    }
    if (text.length > best.length) {
      best = text;
    }
  }
  return best;
}

function fromAnchor(anchor) {
  const match = anchor.href.match(NOTE_ID);
  if (!match) {
    return null;
  }
  let node = anchor;
  for (let depth = 0; depth < 8 && node; depth += 1) {
    const nums = numberNodes(node);
    const title = titleIn(node);
    if (nums.length >= 4 && title) {
      return {
        note_id: match[1],
        title,
        view_count: nums[0],
        comment_count: nums[1],
        like_count: nums[2],
        collect_count: nums[3],
        share_count: nums[4] || 0,
      };
    }
    node = node.parentElement;
  }
  return null;
}

function scrape() {
  const notes = [];
  const seen = new Set();
  for (const anchor of document.querySelectorAll("a[href]")) {
    const note = fromAnchor(anchor);
    if (!note || seen.has(note.note_id)) {
      continue;
    }
    seen.add(note.note_id);
    notes.push(note);
  }
  return notes;
}

async function run() {
  let notes = [];
  for (let attempt = 0; attempt < 8; attempt += 1) {
    notes = scrape();
    if (notes.length) {
      break;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  chrome.runtime.sendMessage({ type: "notes", notes });
}

run();
