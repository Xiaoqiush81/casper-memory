const CONVERSATIONS_NAME_RE = /^conversations(?:[-_]\d+)?\.json$/i;
const EOCD_SIG = 0x06054b50;
const ZIP64_LOCATOR_SIG = 0x07064b50;
const ZIP64_EOCD_SIG = 0x06064b50;
const CD_ENTRY_SIG = 0x02014b50;
const LOCAL_HEADER_SIG = 0x04034b50;
const MAX_U32 = 0xffffffff;

const utf8 = new TextDecoder("utf-8");

function basename(path) {
  const parts = path.split(/[\\/]/);
  return parts[parts.length - 1] || "";
}

async function sliceView(file, start, end) {
  const buffer = await file.slice(start, end).arrayBuffer();
  return { buffer, view: new DataView(buffer) };
}

function parseZip64Extra(view, start, length, needUncomp, needComp, needOffset) {
  let pos = start;
  const end = start + length;
  while (pos + 4 <= end) {
    const id = view.getUint16(pos, true);
    const size = view.getUint16(pos + 2, true);
    pos += 4;
    if (id === 0x0001 && pos + size <= end) {
      let cursor = pos;
      const result = {};
      if (needUncomp && cursor + 8 <= pos + size) {
        result.uncompressedSize = Number(view.getBigUint64(cursor, true));
        cursor += 8;
      }
      if (needComp && cursor + 8 <= pos + size) {
        result.compressedSize = Number(view.getBigUint64(cursor, true));
        cursor += 8;
      }
      if (needOffset && cursor + 8 <= pos + size) {
        result.localHeaderOffset = Number(view.getBigUint64(cursor, true));
      }
      return result;
    }
    pos += size;
  }
  return {};
}

async function locateCentralDirectory(file) {
  const tailSize = Math.min(file.size, 65557);
  const tailStart = file.size - tailSize;
  const { view } = await sliceView(file, tailStart, file.size);

  let eocdPos = -1;
  for (let i = tailSize - 22; i >= 0; i--) {
    if (view.getUint32(i, true) === EOCD_SIG && i + 22 + view.getUint16(i + 20, true) === tailSize) {
      eocdPos = i;
      break;
    }
  }
  if (eocdPos < 0) throw new Error("无效的 ZIP 文件（未找到中央目录）");

  let cdSize = view.getUint32(eocdPos + 12, true);
  let cdOffset = view.getUint32(eocdPos + 16, true);

  if (cdSize === MAX_U32 || cdOffset === MAX_U32) {
    const locatorPos = eocdPos - 20;
    if (locatorPos < 0 || view.getUint32(locatorPos, true) !== ZIP64_LOCATOR_SIG) {
      throw new Error("无效的 ZIP64 文件（缺少定位器）");
    }
    const zip64EocdOffset = Number(view.getBigUint64(locatorPos + 8, true));
    const { view: z64 } = await sliceView(file, zip64EocdOffset, zip64EocdOffset + 56);
    if (z64.byteLength < 56 || z64.getUint32(0, true) !== ZIP64_EOCD_SIG) {
      throw new Error("无效的 ZIP64 中央目录记录");
    }
    cdSize = Number(z64.getBigUint64(40, true));
    cdOffset = Number(z64.getBigUint64(48, true));
  }
  return { cdOffset, cdSize };
}

/**
 * Random-access ZIP/ZIP64 reader: extracts only conversations*.json entries
 * without reading or uploading gigabytes of media attachments.
 */
export async function* extractConversationsFromZip(file) {
  const { cdOffset, cdSize } = await locateCentralDirectory(file);
  const { buffer, view } = await sliceView(file, cdOffset, cdOffset + cdSize);

  const entries = [];
  let pos = 0;
  while (pos + 46 <= view.byteLength) {
    if (view.getUint32(pos, true) !== CD_ENTRY_SIG) break;
    const method = view.getUint16(pos + 10, true);
    let compressedSize = view.getUint32(pos + 20, true);
    let uncompressedSize = view.getUint32(pos + 24, true);
    const nameLen = view.getUint16(pos + 28, true);
    const extraLen = view.getUint16(pos + 30, true);
    const commentLen = view.getUint16(pos + 32, true);
    let localHeaderOffset = view.getUint32(pos + 42, true);

    const name = utf8.decode(new Uint8Array(buffer, pos + 46, nameLen));
    const shortName = basename(name);
    if (CONVERSATIONS_NAME_RE.test(shortName)) {
      if (compressedSize === MAX_U32 || uncompressedSize === MAX_U32 || localHeaderOffset === MAX_U32) {
        const z64 = parseZip64Extra(
          view,
          pos + 46 + nameLen,
          extraLen,
          uncompressedSize === MAX_U32,
          compressedSize === MAX_U32,
          localHeaderOffset === MAX_U32,
        );
        if (z64.compressedSize !== undefined) compressedSize = z64.compressedSize;
        if (z64.uncompressedSize !== undefined) uncompressedSize = z64.uncompressedSize;
        if (z64.localHeaderOffset !== undefined) localHeaderOffset = z64.localHeaderOffset;
      }
      entries.push({ name, shortName, method, compressedSize, localHeaderOffset });
    }
    pos += 46 + nameLen + extraLen + commentLen;
  }

  if (!entries.length) {
    throw new Error("ZIP 中没有找到 conversations.json");
  }
  entries.sort((a, b) => a.name.localeCompare(b.name));

  for (const entry of entries) {
    const { view: lh } = await sliceView(file, entry.localHeaderOffset, entry.localHeaderOffset + 30);
    if (lh.byteLength < 30 || lh.getUint32(0, true) !== LOCAL_HEADER_SIG) {
      throw new Error(`ZIP 条目头损坏：${entry.shortName}`);
    }
    const dataStart = entry.localHeaderOffset + 30 + lh.getUint16(26, true) + lh.getUint16(28, true);
    const compressedSlice = file.slice(dataStart, dataStart + entry.compressedSize);

    let blob;
    if (entry.method === 0) {
      blob = new Blob([compressedSlice], { type: "application/json" });
    } else if (entry.method === 8) {
      if (typeof DecompressionStream !== "function") {
        throw new Error("当前浏览器不支持流式解压，请改用本地命令导入");
      }
      const stream = compressedSlice.stream().pipeThrough(new DecompressionStream("deflate-raw"));
      blob = await new Response(stream, { headers: { "Content-Type": "application/json" } }).blob();
    } else {
      throw new Error(`不支持的 ZIP 压缩方式（${entry.method}），请改用本地命令导入`);
    }
    yield { name: entry.shortName, blob, total: entries.length };
  }
}

export async function importChatGPT(file, api, label) {
  const items = file.name.toLowerCase().endsWith(".zip")
    ? extractConversationsFromZip(file)
    : [{ name: file.name, blob: file, total: 1 }];
  const totals = { conversations: 0, messages: 0, duplicates: 0 };
  let index = 0;
  for await (const { name, blob, total } of items) {
    label.textContent = `正在合并 ${++index}/${total}…`;
    const form = new FormData();
    form.append("file", blob, name);
    const result = await api("/api/import/chatgpt", { method: "POST", body: form });
    for (const key of Object.keys(totals)) totals[key] += result[key];
  }
  return totals;
}
