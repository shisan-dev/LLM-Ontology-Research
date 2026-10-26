// Credentials enter only through function arguments. No environment/header persistence.
import fs from "node:fs/promises";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath } from "node:url";
const root = fileURLToPath(new URL(".", import.meta.url));
const read = async (p) => JSON.parse(await fs.readFile(p, "utf8"));
async function save(p, v) {
  await fs.mkdir(path.dirname(p), { recursive: true });
  await fs.writeFile(p + ".tmp", JSON.stringify(v, null, 2) + "\n");
  await fs.rename(p + ".tmp", p);
}
export function sanitize(text, key) {
  return key ? String(text).split(key).join("[REDACTED]") : String(text);
}
function tokens(usage) {
  if (Number.isSafeInteger(usage?.total_tokens) && usage.total_tokens >= 0)
    return usage.total_tokens;
  const a = usage?.prompt_tokens ?? usage?.input_tokens,
    b = usage?.completion_tokens ?? usage?.output_tokens;
  return Number.isSafeInteger(a) && a >= 0 && Number.isSafeInteger(b) && b >= 0
    ? a + b
    : null;
}
export class Ledger {
  static async open(dir, limits) {
    await fs.mkdir(dir, { recursive: true });
    const x = new Ledger();
    x.dir = dir;
    x.limits = limits;
    x.entries = {};
    x.tail = Promise.resolve();
    try {
      x.entries = await read(path.join(dir, "ledger.json"));
    } catch (e) {
      if (e.code !== "ENOENT") throw e;
    }
    return x;
  }
  snapshot() {
    const entries = Object.values(this.entries);
    return {
      requests: entries.length,
      charged: entries.reduce((a, x) => a + (x.charged ?? x.reservation), 0),
      unknown: entries.filter((x) => x.charged == null || x.unknown).length,
      pending: entries.filter((x) => !x.finished).length,
      by_job: Object.fromEntries(
        Object.keys(this.limits.jobs).map((j) => {
          const es = entries.filter((e) => e.job_id === j);
          return [
            j,
            {
              requests: es.length,
              charged: es.reduce((a, e) => a + (e.charged ?? e.reservation), 0),
              unknown: es.filter((e) => e.charged == null || e.unknown).length,
            },
          ];
        }),
      ),
    };
  }
  atomic(fn) {
    const p = this.tail.then(fn);
    this.tail = p.catch(() => {});
    return p;
  }
  reserve(id, job, reservation, metadata = {}) {
    return this.atomic(async () => {
      if (this.entries[id]) throw Error("duplicate dispatch prohibited");
      const arm = this.limits.jobs[job];
      if (!arm) throw Error("unknown job");
      if (!Number.isSafeInteger(reservation) || reservation < 1)
        throw Error("invalid reservation");
      const s = this.snapshot(),
        j = s.by_job[job];
      if (
        s.requests + 1 > this.limits.global.max_attempts ||
        s.charged + reservation > this.limits.global.total_token_budget ||
        j.requests + 1 > arm.max_attempts ||
        j.charged + reservation > arm.total_token_budget
      )
        throw Error("physical budget exceeded");
      this.entries[id] = {
        ...metadata,
        request_id: id,
        job_id: job,
        reservation,
        started: new Date().toISOString(),
      };
      await save(path.join(this.dir, "ledger.json"), this.entries);
    });
  }
  finish(id, receipt) {
    return this.atomic(async () => {
      const e = this.entries[id];
      if (!e || e.finished) throw Error("invalid ledger finish");
      const used = tokens(receipt.usage);
      Object.assign(e, receipt, {
        settlement_index:
          Object.values(this.entries).filter((x) => x.finished).length + 1,
        charged: used ?? e.reservation,
        unknown: used === null,
        finished: new Date().toISOString(),
      });
      await save(path.join(this.dir, "ledger.json"), this.entries);
    });
  }
}
export function validateEmbeddings(raw, model, count) {
  if (raw.model !== model) throw Error("served embedding model mismatch");
  if (!Array.isArray(raw.data) || raw.data.length !== count)
    throw Error("missing embedding vectors");
  const result = Array(count);
  for (const x of raw.data) {
    if (
      !Number.isInteger(x.index) ||
      x.index < 0 ||
      x.index >= count ||
      result[x.index]
    )
      throw Error("invalid/duplicate embedding index");
    if (
      !Array.isArray(x.embedding) ||
      x.embedding.length !== 1024 ||
      !x.embedding.every(Number.isFinite)
    )
      throw Error("invalid embedding dimensions/components");
    result[x.index] = x.embedding;
  }
  return result;
}
async function validateFreeze(out, name = "frozen-inputs.json") {
  const manifest = await read(path.join(out, name));
  for (const [p, sha] of Object.entries(manifest.files)) {
    if (
      crypto
        .createHash("sha256")
        .update(await fs.readFile(p))
        .digest("hex") !== sha
    )
      throw Error("Frozen dependency changed: " + p);
  }
}
export async function start({
  key,
  out,
  baseUrl = "https://maas.qianwenaiapi.com/compatible-mode/v1",
  fetchImpl = fetch,
  intervalMs = 250,
  timeoutMs = 180000,
}) {
  if (!key || !out) throw Error("memory key and frozen output required");
  out = path.resolve(out);
  await validateFreeze(out);
  const config = await read(path.join(out, "phase.json"));
  if (
    config.provider_base_url &&
    config.provider_base_url !== baseUrl.replace(/\/$/, "")
  ) {
    throw Error("Provider base URL differs from frozen phase");
  }
  const ledger = await Ledger.open(path.join(out, "transport"), config.limits);
  let paused = false,
    stopped = false,
    halt = "",
    consecutive = 0;
  try {
    halt = (await read(path.join(out, "transport", "halt.json"))).reason || "";
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  const active = new Set();
  let stateTail = Promise.resolve();
  function refreshPhase() {
    consecutive = 0;
    const settled = Object.values(ledger.entries)
      .filter((x) => x.finished)
      .sort(
        (a, b) =>
          (a.settlement_index ?? 0) - (b.settlement_index ?? 0) ||
          a.finished.localeCompare(b.finished),
      );
    for (const receipt of settled) {
      if (receipt.fatal_reason) halt = halt || receipt.fatal_reason;
      if (receipt.http_status === 401 || receipt.http_status === 403)
        halt = halt || "credential_rejected";
      if (
        receipt.http_status === 200 &&
        receipt.served_model &&
        receipt.served_model !== receipt.requested_model
      )
        halt = halt || "served_model_mismatch";
      const anomaly = receipt.transport_anomaly ?? receipt.status !== "ok";
      consecutive = anomaly ? consecutive + 1 : 0;
      if (consecutive >= 3)
        halt = halt || "three_consecutive_transport_anomalies";
    }
    const totals = ledger.snapshot();
    if (
      totals.charged > config.limits.global.total_token_budget ||
      Object.entries(totals.by_job).some(
        ([job, used]) =>
          used.charged > config.limits.jobs[job].total_token_budget,
      )
    )
      halt = halt || "actual_token_overrun";
  }
  function persistPhase() {
    const pending = stateTail.then(async () => {
      await save(path.join(out, "transport", "phase-state.json"), {
        consecutive,
        halt,
      });
      if (halt)
        await save(path.join(out, "transport", "halt.json"), {
          reason: halt,
          at: new Date().toISOString(),
        });
    });
    stateTail = pending.catch(() => {});
    return pending;
  }
  async function setHalt(reason) {
    halt = halt || reason;
    await persistPhase();
  }
  refreshPhase();
  // Exclusive live pump lock; stale lock is never silently removed.
  const lock = await fs.open(path.join(out, "transport", "pump.lock"), "wx");
  await lock.writeFile(
    JSON.stringify({
      owner_id: crypto.randomUUID(),
      created_at: new Date().toISOString(),
    }),
  );
  await persistPhase();
  async function one(dir, request) {
    const id = path.basename(dir);
    if (active.has(id)) return;
    active.add(id);
    try {
      if (
        await fs.stat(path.join(dir, "response.json")).then(
          () => true,
          () => false,
        )
      )
        return;
      if (ledger.entries[id]) {
        const existing = ledger.entries[id];
        if (existing.finished && existing.status === "ok") {
          const provider = await read(path.join(dir, "provider.json"));
          if (
            provider.model !== request.model ||
            typeof provider.choices?.[0]?.message?.content !== "string"
          ) {
            throw Error(
              "Saved provider output does not match completed receipt",
            );
          }
          await save(path.join(dir, "response.json"), {
            raw: sanitize(provider.choices[0].message.content, key),
            meta: {
              ...existing,
              finish_reason: provider.choices[0].finish_reason,
            },
          });
          return;
        }
        if (!ledger.entries[id].finished)
          await ledger.finish(id, {
            status: "unknown_interrupted",
            unknown_outcome: true,
            error: "Prior dispatched request has unknown outcome; never resend",
          });
        refreshPhase();
        await persistPhase();
        await save(path.join(dir, "response.json"), {
          error: "Prior physical dispatch cannot be resent",
          meta: ledger.entries[id],
        });
        return;
      }
      if (paused || stopped || halt) return;
      if (
        Object.values(ledger.entries).some(
          (e) =>
            e.job_id === request.job_id && (!e.finished || e.unknown_outcome),
        )
      ) {
        await save(path.join(dir, "response.json"), {
          error:
            "State has unknown physical dispatch; automatic retry prohibited",
          meta: { dispatch: false, unknown_outcome: true },
        });
        return;
      }
      const job = config.jobs.find((x) => x.job_id === request.job_id);
      if (
        !job ||
        request.model !== job.model ||
        !Number.isInteger(request.max_tokens) ||
        request.max_tokens < 1 ||
        request.max_tokens > config.protocol.max_output_tokens
      )
        throw Error("invalid job/model/output cap");
      const generationManifest = await fs
        .stat(path.join(out, "generation-inputs.json"))
        .then(
          () => "generation-inputs.json",
          () => "frozen-inputs.json",
        );
      await validateFreeze(out, generationManifest);
      const reservation =
        Buffer.byteLength(request.prompt, "utf8") + request.max_tokens;
      try {
        await ledger.reserve(id, request.job_id, reservation);
      } catch (e) {
        await save(path.join(dir, "response.json"), {
          error: String(e),
          meta: { dispatch: false },
        });
        return;
      }
      let body = null,
        status = null,
        usage = null,
        error = "",
        raw = "",
        authoritativeResponse = false;
      const started = Date.now();
      try {
        const res = await fetchImpl(baseUrl + "/chat/completions", {
          method: "POST",
          headers: {
            Authorization: "Bearer " + key,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            model: request.model,
            messages: [{ role: "user", content: request.prompt }],
            max_tokens: request.max_tokens,
            temperature: 0.1,
            stream: false,
            enable_thinking: false,
          }),
          signal: AbortSignal.timeout(timeoutMs),
        });
        status = res.status;
        raw = sanitize(await res.text(), key);
        try {
          body = JSON.parse(raw);
        } catch {
          throw Error("Non-JSON provider response");
        }
        authoritativeResponse = !res.ok;
        usage = body.usage ?? null;
        if (!res.ok) throw Error("HTTP " + status + ": " + raw.slice(0, 1500));
        if (body.model !== request.model) {
          await setHalt("served_model_mismatch");
          throw Error(halt);
        }
        if (typeof body.choices?.[0]?.message?.content !== "string")
          throw Error("Missing completion content");
        authoritativeResponse = true;
      } catch (e) {
        error = sanitize(String(e), key);
        if (status === 401 || status === 403)
          await setHalt("credential_rejected");
      }
      const receipt = {
        status: error ? "error" : "ok",
        http_status: status,
        requested_model: request.model,
        served_model: body?.model ?? null,
        usage,
        elapsed_ms: Date.now() - started,
        error,
        unknown_outcome: !!error && !authoritativeResponse,
        transport_anomaly: !!error,
        fatal_reason: halt || null,
        base_url: baseUrl.replace(/\/$/, ""),
      };
      await save(path.join(dir, "provider.json"), body ?? { unparsed: raw });
      await ledger.finish(id, receipt);
      refreshPhase();
      await persistPhase();
      await save(
        path.join(dir, "response.json"),
        error
          ? { error, meta: receipt }
          : {
              raw: sanitize(body.choices[0].message.content, key),
              meta: {
                ...receipt,
                finish_reason: body.choices[0].finish_reason,
              },
            },
      );
    } catch (e) {
      await setHalt(sanitize(String(e), key));
      await save(path.join(dir, "response.json"), {
        error: halt,
        meta: { dispatch: false },
      });
    } finally {
      active.delete(id);
    }
  }
  const pump = async () => {
    if (stopped) return;
    try {
      if (!paused && !halt) {
        for (const name of (
          await fs
            .readdir(path.join(out, "transport", "requests"))
            .catch(() => [])
        ).sort()) {
          const dir = path.join(out, "transport", "requests", name);
          if (active.size >= config.protocol.concurrent_cells) break;
          if (active.has(name)) continue;
          if (
            await fs.stat(path.join(dir, "response.json")).then(
              () => true,
              () => false,
            )
          )
            continue;
          try {
            const request = await read(path.join(dir, "request.json"));
            void one(dir, request);
          } catch (e) {
            if (e.code !== "ENOENT") await setHalt(sanitize(String(e), key));
          }
        }
      }
      if (halt) await persistPhase();
    } finally {
      if (!stopped) timer = setTimeout(pump, intervalMs);
    }
  };
  let timer = setTimeout(pump, 0);
  let stopPromise;
  return {
    pause() {
      paused = true;
      return this.snapshot();
    },
    resume() {
      if (halt) throw Error("phase halted: " + halt);
      paused = false;
      return this.snapshot();
    },
    snapshot() {
      return {
        paused,
        stopped,
        halt,
        consecutive,
        active: active.size,
        ...ledger.snapshot(),
      };
    },
    async stop() {
      if (!stopPromise) {
        stopPromise = (async () => {
          paused = true;
          stopped = true;
          clearTimeout(timer);
          while (active.size) await new Promise((r) => setTimeout(r, 50));
          refreshPhase();
          await persistPhase();
          await lock.close();
          await fs.unlink(path.join(out, "transport", "pump.lock"));
          key = null;
          return this.snapshot();
        })();
      }
      return stopPromise;
    },
  };
}
export const startCoverageV2 = start;
export const pause = (runner) => runner.pause();
export const resume = (runner) => runner.resume();
export const snapshot = (runner) => runner.snapshot();
export const stop = (runner) => runner.stop();
async function embedMissingUnlocked({
  key,
  out,
  baseUrl = "https://maas.qianwenaiapi.com/compatible-mode/v1",
  fetchImpl = fetch,
  batchSize = 32,
}) {
  if (!key) throw Error("memory key required");
  await validateFreeze(out);
  const phase = await read(path.join(out, "phase.json")),
    dir = path.join(out, "evaluation"),
    target = path.join(dir, "embedding-cache.json");
  const stored = await read(target),
    texts = await read(path.join(dir, "embedding-texts.json"));
  const model = phase.protocol.embedding_model;
  if (
    phase.provider_base_url &&
    phase.provider_base_url !== baseUrl.replace(/\/$/, "")
  )
    throw Error("Provider base URL differs from frozen phase");
  if (stored.model !== model || texts.model !== model)
    throw Error("embedding cache model mismatch");
  const limits = phase.embedding_limits,
    ledger = await Ledger.open(path.join(dir, "embedding-ledger"), {
      global: limits,
      jobs: { embedding: limits },
    });
  function batchHash(texts) {
    return crypto
      .createHash("sha256")
      .update(JSON.stringify({ model, texts }))
      .digest("hex");
  }
  async function restoreBatch(id, entry) {
    let result;
    try {
      result = await read(
        path.join(dir, "new-embedding-requests", id + ".json"),
      );
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      throw Error(
        entry.finished
          ? "Completed embedding has no recoverable batch result; review required"
          : "Interrupted/failed embedding dispatch must be reviewed; automatic resend prohibited",
      );
    }
    if (entry.status === "error" || result.error)
      throw Error(
        "Interrupted/failed embedding dispatch must be reviewed; automatic resend prohibited",
      );
    if (
      result.request_id !== id ||
      !Array.isArray(entry.texts) ||
      result.model !== model ||
      entry.model !== model ||
      result.batch_sha256 !== entry.batch_sha256 ||
      batchHash(result.texts) !== entry.batch_sha256 ||
      JSON.stringify(result.texts) !== JSON.stringify(entry.texts) ||
      result.base_url !== entry.base_url
    )
      throw Error("Saved embedding batch does not match reservation");
    const vectors = validateEmbeddings(
      result.provider,
      model,
      result.texts.length,
    );
    if (entry.finished && tokens(entry.usage) !== tokens(result.provider.usage))
      throw Error("Saved embedding usage differs from settled receipt");
    result.texts.forEach((text, index) => {
      if (
        stored.vectors[text] &&
        JSON.stringify(stored.vectors[text]) !== JSON.stringify(vectors[index])
      )
        throw Error("Saved embedding conflicts with cache");
      stored.vectors[text] = vectors[index];
    });
    if (!entry.finished)
      await ledger.finish(id, {
        usage: result.provider.usage ?? null,
        status: "ok",
        error: "",
      });
    await save(target, stored);
  }
  for (const [id, entry] of Object.entries(ledger.entries))
    await restoreBatch(id, entry);
  if (ledger.snapshot().charged > limits.total_token_budget)
    throw Error("embedding actual token overrun");
  let index = Object.keys(ledger.entries).length;
  for (let start = 0; start < texts.texts.length; start += batchSize) {
    const batch = texts.texts
      .slice(start, start + batchSize)
      .filter((x) => !stored.vectors[x]);
    if (!batch.length) continue;
    const id = "embedding-" + String(++index).padStart(4, "0");
    await ledger.reserve(
      id,
      "embedding",
      batch.reduce((n, t) => n + Buffer.byteLength(t, "utf8"), 0),
      {
        texts: batch,
        model,
        batch_sha256: batchHash(batch),
        base_url: baseUrl.replace(/\/$/, ""),
      },
    );
    let usage = null,
      body = null,
      error = "";
    try {
      const res = await fetchImpl(baseUrl + "/embeddings", {
        method: "POST",
        headers: {
          Authorization: "Bearer " + key,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          model,
          input: batch,
          dimensions: 1024,
          encoding_format: "float",
        }),
        signal: AbortSignal.timeout(120000),
      });
      body = JSON.parse(sanitize(await res.text(), key));
      usage = body.usage ?? null;
      if (!res.ok)
        throw Error(
          "Embedding HTTP " +
            res.status +
            ": " +
            JSON.stringify(body).slice(0, 1000),
        );
      const vectors = validateEmbeddings(body, model, batch.length);
      batch.forEach((t, i) => (stored.vectors[t] = vectors[i]));
    } catch (e) {
      error = sanitize(String(e), key);
    }
    // Durable response and reserved-text fingerprint precede settlement/cache updates.
    await save(path.join(dir, "new-embedding-requests", id + ".json"), {
      request_id: id,
      texts: batch,
      model,
      batch_sha256: batchHash(batch),
      base_url: baseUrl.replace(/\/$/, ""),
      provider: body,
      error,
    });
    await ledger.finish(id, { usage, status: error ? "error" : "ok", error });
    await save(target, stored);
    if (error) throw Error(error);
    if (ledger.snapshot().charged > limits.total_token_budget)
      throw Error("embedding actual token overrun");
  }
  return ledger.snapshot();
}

export async function embedMissing(options) {
  if (!options.key || !options.out)
    throw Error("memory key and frozen output required");
  const batchSize = options.batchSize ?? 32;
  if (!Number.isInteger(batchSize) || batchSize < 1 || batchSize > 32) {
    throw Error("embedding batchSize must be 1..32");
  }
  const directory = path.join(path.resolve(options.out), "evaluation");
  await fs.mkdir(directory, { recursive: true });
  const lockPath = path.join(directory, "embedding.lock");
  const lock = await fs.open(lockPath, "wx");
  try {
    await lock.writeFile(
      JSON.stringify({
        owner_id: crypto.randomUUID(),
        created_at: new Date().toISOString(),
      }),
    );
    return await embedMissingUnlocked(options);
  } finally {
    await lock.close();
    await fs.unlink(lockPath);
  }
}
