import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { extractConversationsFromZip } from "../app/static/zip_import.js";

test("extractConversationsFromZip extracts only sharded conversations JSONs", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "casper-zip-"));
  const zipPath = path.join(dir, "export.zip");
  try {
    execFileSync(
      path.join(process.cwd(), ".venv", "Scripts", "python.exe"),
      [
        "-c",
        `import zipfile, sys
with zipfile.ZipFile(sys.argv[1], "w", compression=zipfile.ZIP_DEFLATED) as z:
    z.writestr("conversations-000.json", '[{"id":"a"}]')
    z.writestr("conversations-001.json", '[{"id":"b"}]')
    z.writestr("conversation_summaries.json", '{}')
    z.writestr("media/photo.bin", b"x" * 2048)
`,
        zipPath,
      ],
    );
    const bytes = fs.readFileSync(zipPath);
    const fakeFile = new Blob([bytes]);
    const extracted = [];
    for await (const part of extractConversationsFromZip(fakeFile)) extracted.push(part);
    assert.deepEqual(extracted.map((item) => item.name), ["conversations-000.json", "conversations-001.json"]);
    assert.deepEqual(JSON.parse(await extracted[0].blob.text()), [{ id: "a" }]);
    assert.deepEqual(JSON.parse(await extracted[1].blob.text()), [{ id: "b" }]);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
