import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { Ledger, sanitize, validateEmbeddings } from "../transport.mjs";
test("pending reservations atomically enforce arm and global limits; resume unknown cannot resend", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-"));
  const limits = { max_attempts: 2, total_token_budget: 100 };
  const ledger = await Ledger.open(dir, {
    global: limits,
    jobs: { a: limits, b: limits },
  });
  await ledger.reserve("r1", "a", 60);
  await assert.rejects(ledger.reserve("r2", "b", 50), /budget/);
  await ledger.finish("r1", { usage: { total_tokens: 20 }, status: "ok" });
  await ledger.reserve("r2", "b", 50);
  const restored = await Ledger.open(dir, {
    global: limits,
    jobs: { a: limits, b: limits },
  });
  assert.equal(restored.snapshot().charged, 70);
  assert.equal(restored.snapshot().unknown, 1);
  await assert.rejects(restored.reserve("r2", "b", 1), /duplicate/);
  await fs.rm(dir, { recursive: true });
});
test("credential echoes sanitized and embedding dimensions indices/model validated", () => {
  assert.equal(sanitize("oops secret-key", "secret-key"), "oops [REDACTED]");
  const data = {
    model: "embed",
    data: [{ index: 0, embedding: Array(1024).fill(0.1) }],
  };
  assert.equal(validateEmbeddings(data, "embed", 1)[0].length, 1024);
  assert.throws(
    () => validateEmbeddings({ ...data, model: "wrong" }, "embed", 1),
    /model/,
  );
  assert.throws(
    () =>
      validateEmbeddings(
        { ...data, data: [data.data[0], data.data[0]] },
        "embed",
        2,
      ),
    /index/,
  );
});
test("concurrent reservations cannot overshoot request ceiling", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-"));
  const limits = { max_attempts: 1, total_token_budget: 1000 };
  const ledger = await Ledger.open(dir, {
    global: limits,
    jobs: { a: limits, b: limits },
  });
  const r = await Promise.allSettled([
    ledger.reserve("a", "a", 50),
    ledger.reserve("b", "b", 50),
  ]);
  assert.equal(r.filter((x) => x.status === "fulfilled").length, 1);
  assert.equal(ledger.snapshot().requests, 1);
  await fs.rm(dir, { recursive: true });
});
import http from "node:http";
import { start } from "../transport.mjs";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, ms = 2000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await fn()) return;
    await sleep(10);
  }
  assert.fail("timed out waiting for local transport");
}
test("local HTTP pump serves later requests after completed entries, supports pause/resume and never resends", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-http-"));
  let calls = 0;
  const server = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    calls++;
    assert.equal(req.headers.authorization, "Bearer local-secret");
    res.setHeader("content-type", "application/json");
    res.end(
      JSON.stringify({
        model: body.model,
        usage: { total_tokens: 2 },
        choices: [
          { message: { content: "ok local-secret" }, finish_reason: "stop" },
        ],
      }),
    );
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  let runner;
  try {
    await fs.mkdir(path.join(dir, "transport/requests"), { recursive: true });
    const limits = { max_attempts: 4, total_token_budget: 1000 };
    await fs.writeFile(
      path.join(dir, "phase.json"),
      JSON.stringify({
        protocol: { max_output_tokens: 12288, concurrent_cells: 1 },
        limits: { global: limits, jobs: { a: limits } },
        jobs: [{ job_id: "a", model: "m" }],
      }),
    );
    await fs.writeFile(
      path.join(dir, "frozen-inputs.json"),
      JSON.stringify({ files: {} }),
    );
    runner = await start({
      key: "local-secret",
      out: dir,
      baseUrl: `http://127.0.0.1:${server.address().port}`,
      intervalMs: 5,
    });
    runner.pause();
    async function queue(id) {
      const p = path.join(dir, "transport/requests", id);
      await fs.mkdir(p);
      await fs.writeFile(
        path.join(p, "request.json"),
        JSON.stringify({
          job_id: "a",
          model: "m",
          max_tokens: 10,
          prompt: "p",
        }),
      );
    }
    await queue("r1");
    await sleep(30);
    assert.equal(calls, 0);
    runner.resume();
    await waitFor(() => calls === 1);
    await waitFor(() =>
      fs.stat(path.join(dir, "transport/requests/r1/response.json")).then(
        () => true,
        () => false,
      ),
    );
    await queue("r2");
    await waitFor(() => calls === 2);
    await waitFor(() => runner.snapshot().active === 0);
    assert.equal(runner.snapshot().requests, 2);
    assert.equal(calls, 2);
    const raw = await fs.readFile(
      path.join(dir, "transport/requests/r1/provider.json"),
      "utf8",
    );
    assert.ok(!raw.includes("local-secret"));
    assert.ok(raw.includes("[REDACTED]"));
  } finally {
    if (runner) await runner.stop();
    await new Promise((r) => server.close(r));
    await fs.rm(dir, { recursive: true });
  }
});
test("unknown interrupted generation blocks later requests in the same state", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-unknown-"));
  const limits = { max_attempts: 4, total_token_budget: 1000 };
  await fs.mkdir(path.join(dir, "transport/requests"), { recursive: true });
  await fs.writeFile(
    path.join(dir, "phase.json"),
    JSON.stringify({
      protocol: { max_output_tokens: 12288, concurrent_cells: 1 },
      limits: { global: limits, jobs: { a: limits } },
      jobs: [{ job_id: "a", model: "m" }],
    }),
  );
  await fs.writeFile(
    path.join(dir, "frozen-inputs.json"),
    JSON.stringify({ files: {} }),
  );
  let calls = 0;
  const runner = await start({
    key: "local",
    out: dir,
    intervalMs: 5,
    fetchImpl: async () => {
      calls++;
      throw Error("unknown connection lost");
    },
  });
  try {
    for (const id of ["r1", "r2"]) {
      const p = path.join(dir, "transport/requests", id);
      await fs.mkdir(p);
      await fs.writeFile(
        path.join(p, "request.json"),
        JSON.stringify({
          job_id: "a",
          model: "m",
          max_tokens: 10,
          prompt: "p",
        }),
      );
      await waitFor(() =>
        fs.stat(path.join(p, "response.json")).then(
          () => true,
          () => false,
        ),
      );
    }
    assert.equal(calls, 1);
    assert.equal(runner.snapshot().requests, 1);
  } finally {
    await runner.stop();
    await fs.rm(dir, { recursive: true });
  }
});
import { embedMissing } from "../transport.mjs";
test("embedding resume refuses an unfinished batch without a second dispatch", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-embed-"));
  const limits = { max_attempts: 2, total_token_budget: 100 };
  await fs.mkdir(path.join(dir, "evaluation"), { recursive: true });
  await fs.writeFile(
    path.join(dir, "frozen-inputs.json"),
    JSON.stringify({ files: {} }),
  );
  await fs.writeFile(
    path.join(dir, "phase.json"),
    JSON.stringify({
      protocol: { embedding_model: "embed" },
      embedding_limits: limits,
    }),
  );
  await fs.writeFile(
    path.join(dir, "evaluation/embedding-cache.json"),
    JSON.stringify({ model: "embed", vectors: {} }),
  );
  await fs.writeFile(
    path.join(dir, "evaluation/embedding-texts.json"),
    JSON.stringify({ model: "embed", texts: ["actor"] }),
  );
  const ledger = await Ledger.open(
    path.join(dir, "evaluation/embedding-ledger"),
    { global: limits, jobs: { embedding: limits } },
  );
  await ledger.reserve("embedding-0001", "embedding", 5);
  let calls = 0;
  await assert.rejects(
    embedMissing({
      key: "local",
      out: dir,
      fetchImpl: async () => {
        calls++;
        throw Error("must not dispatch");
      },
    }),
    /Interrupted\/failed embedding dispatch/,
  );
  assert.equal(calls, 0);
  const restored = await Ledger.open(
    path.join(dir, "evaluation/embedding-ledger"),
    { global: limits, jobs: { embedding: limits } },
  );
  assert.equal(restored.snapshot().charged, 5);
  assert.equal(restored.snapshot().unknown, 1);
  await fs.rm(dir, { recursive: true });
});
test("completed receipt with saved provider output resumes without a duplicate request", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-resume-"));
  const limits = { max_attempts: 4, total_token_budget: 1000 };
  const p = path.join(dir, "transport/requests/r1");
  await fs.mkdir(p, { recursive: true });
  await fs.writeFile(
    path.join(dir, "phase.json"),
    JSON.stringify({
      protocol: { max_output_tokens: 12288, concurrent_cells: 1 },
      limits: { global: limits, jobs: { a: limits } },
      jobs: [{ job_id: "a", model: "m" }],
    }),
  );
  await fs.writeFile(
    path.join(dir, "frozen-inputs.json"),
    JSON.stringify({ files: {} }),
  );
  await fs.writeFile(
    path.join(p, "request.json"),
    JSON.stringify({ job_id: "a", model: "m", max_tokens: 10, prompt: "p" }),
  );
  const ledger = await Ledger.open(path.join(dir, "transport"), {
    global: limits,
    jobs: { a: limits },
  });
  await ledger.reserve("r1", "a", 11);
  await ledger.finish("r1", {
    status: "ok",
    usage: { total_tokens: 2 },
    served_model: "m",
  });
  await fs.writeFile(
    path.join(p, "provider.json"),
    JSON.stringify({
      model: "m",
      choices: [
        { message: { content: "preserved answer" }, finish_reason: "stop" },
      ],
    }),
  );
  let calls = 0;
  const runner = await start({
    key: "local",
    out: dir,
    intervalMs: 5,
    fetchImpl: async () => {
      calls++;
      throw Error("must not dispatch");
    },
  });
  try {
    await waitFor(() =>
      fs.stat(path.join(p, "response.json")).then(
        () => true,
        () => false,
      ),
    );
    const response = JSON.parse(
      await fs.readFile(path.join(p, "response.json"), "utf8"),
    );
    assert.equal(response.raw, "preserved answer");
    assert.equal(calls, 0);
    assert.equal(runner.snapshot().charged, 2);
  } finally {
    await runner.stop();
    await fs.rm(dir, { recursive: true });
  }
});
import crypto from "node:crypto";
test("changed frozen source halts before a later physical dispatch", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "e11-drift-"));
  const limits = { max_attempts: 4, total_token_budget: 1000 };
  await fs.mkdir(path.join(dir, "transport/requests"), { recursive: true });
  const source = path.join(dir, "source.py");
  await fs.writeFile(source, "original");
  await fs.writeFile(
    path.join(dir, "phase.json"),
    JSON.stringify({
      protocol: { max_output_tokens: 12288, concurrent_cells: 1 },
      limits: { global: limits, jobs: { a: limits } },
      jobs: [{ job_id: "a", model: "m" }],
    }),
  );
  await fs.writeFile(
    path.join(dir, "frozen-inputs.json"),
    JSON.stringify({
      files: {
        [source]: crypto.createHash("sha256").update("original").digest("hex"),
      },
    }),
  );
  let calls = 0;
  const runner = await start({
    key: "local",
    out: dir,
    intervalMs: 5,
    fetchImpl: async () => {
      calls++;
      return {
        status: 200,
        ok: true,
        text: async () =>
          JSON.stringify({
            model: "m",
            usage: { total_tokens: 2 },
            choices: [{ message: { content: "ok" }, finish_reason: "stop" }],
          }),
      };
    },
  });
  try {
    for (const id of ["r1", "r2"]) {
      if (id === "r2") await fs.writeFile(source, "changed");
      const p = path.join(dir, "transport/requests", id);
      await fs.mkdir(p);
      await fs.writeFile(
        path.join(p, "request.json"),
        JSON.stringify({
          job_id: "a",
          model: "m",
          max_tokens: 10,
          prompt: "p",
        }),
      );
      await waitFor(() =>
        fs.stat(path.join(p, "response.json")).then(
          () => true,
          () => false,
        ),
      );
    }
    assert.equal(calls, 1);
    assert.match(runner.snapshot().halt, /Frozen dependency changed/);
  } finally {
    await runner.stop();
    await fs.rm(dir, { recursive: true });
  }
});
