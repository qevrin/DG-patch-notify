const GAMES = new Set(["valorant", "pubg", "overwatch"]);
const MAX_BODY_BYTES = 64 * 1024;
const MAX_BANNER_BYTES = 8 * 1024 * 1024;
const LOCK_SECONDS = 300;

class AppError extends Error {
  constructor(code, status = 400, uncertain = false, retryAfter = 60) {
    super(code);
    this.code = code;
    this.status = status;
    this.uncertain = uncertain;
    this.retryAfter = retryAfter;
  }
}

function nowSeconds() {
  return Math.floor(Date.now() / 1000);
}

function reply(data, status = 200) {
  return Response.json(data, {
    status,
    headers: { "Cache-Control": "no-store" }
  });
}

function httpsUrl(value) {
  if (typeof value !== "string") return false;

  try {
    const url = new URL(value);
    return (
      url.protocol === "https:" &&
      !url.username &&
      !url.password
    );
  } catch {
    return false;
  }
}

function validBannerUrl(value) {
  if (!httpsUrl(value)) return false;
  return new URL(value).hostname === "raw.githubusercontent.com";
}

function validEmbed(embed) {
  if (!embed || typeof embed !== "object" || Array.isArray(embed)) {
    return false;
  }

  const validText = (value, maximum) =>
    value === undefined ||
    (typeof value === "string" && value.length <= maximum);

  if (
    !validText(embed.title, 256) ||
    !validText(embed.description, 4096) ||
    (!embed.title && !embed.description)
  ) {
    return false;
  }

  if (embed.url !== undefined && !httpsUrl(embed.url)) {
    return false;
  }

  if (
    embed.color !== undefined &&
    (!Number.isInteger(embed.color) ||
      embed.color < 0 ||
      embed.color > 0xffffff)
  ) {
    return false;
  }

  let total =
    (embed.title || "").length +
    (embed.description || "").length;

  if (embed.fields !== undefined) {
    if (!Array.isArray(embed.fields) || embed.fields.length > 25) {
      return false;
    }

    for (const field of embed.fields) {
      if (
        !field ||
        typeof field.name !== "string" ||
        typeof field.value !== "string" ||
        !field.name ||
        !field.value ||
        field.name.length > 256 ||
        field.value.length > 1024 ||
        (field.inline !== undefined &&
          typeof field.inline !== "boolean")
      ) {
        return false;
      }

      total += field.name.length + field.value.length;
    }
  }

  for (const name of ["image", "thumbnail"]) {
    if (embed[name] !== undefined && !httpsUrl(embed[name]?.url)) {
      return false;
    }
  }

  if (embed.footer !== undefined) {
    if (
      !embed.footer ||
      typeof embed.footer.text !== "string" ||
      embed.footer.text.length > 2048
    ) {
      return false;
    }

    if (
      embed.footer.icon_url !== undefined &&
      !httpsUrl(embed.footer.icon_url)
    ) {
      return false;
    }

    total += embed.footer.text.length;
  }

  return total <= 6000;
}

function cleanPayload(payload) {
  if (
    !Array.isArray(payload?.embeds) ||
    payload.embeds.length !== 1 ||
    !validEmbed(payload.embeds[0])
  ) {
    throw new AppError("Invalid job fields");
  }

  const source = payload.embeds[0];
  const embed = {};

  for (const key of [
    "title",
    "description",
    "url",
    "color",
    "image",
    "thumbnail"
  ]) {
    if (source[key] !== undefined) {
      embed[key] = source[key];
    }
  }

  if (source.footer) {
    embed.footer = { text: source.footer.text };

    if (source.footer.icon_url) {
      embed.footer.icon_url = source.footer.icon_url;
    }
  }

  if (source.fields) {
    embed.fields = source.fields.map(field => ({
      name: field.name,
      value: field.value,
      inline: field.inline === true
    }));
  }

  return {
    embeds: [embed],
    allowed_mentions: { parse: [] }
  };
}

async function readJson(request) {
  if (!request.body) {
    throw new AppError("Invalid JSON");
  }

  const reader = request.body.getReader();
  const chunks = [];
  let length = 0;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    length += value.byteLength;

    if (length > MAX_BODY_BYTES) {
      await reader.cancel();
      throw new AppError("Request too large", 413);
    }

    chunks.push(value);
  }

  const bytes = new Uint8Array(length);
  let offset = 0;

  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }

  try {
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new AppError("Invalid JSON");
  }
}

function authenticate(request, secret) {
  if (!secret) {
    throw new AppError("Authentication not configured", 503);
  }

  if (request.headers.get("Authorization") !== `Bearer ${secret}`) {
    throw new AppError("Unauthorized", 401);
  }
}

function eventStatement(
  env,
  job,
  stage,
  outcome,
  messageId = null,
  errorCode = null
) {
  return env.DB.prepare(`
    INSERT INTO delivery_events (
      job_id, game, stage, outcome, message_id, error_code
    )
    VALUES (?, ?, ?, ?, ?, ?)
  `).bind(
    job.id,
    job.game,
    stage,
    outcome,
    messageId,
    errorCode
  );
}

async function checkedBatch(env, statements) {
  const results = await env.DB.batch(statements);

  if (results.some(result => !result.success)) {
    throw new AppError("DB_WRITE_FAILED", 503);
  }

  return results;
}

async function webhookFor(env, game) {
  const names = {
    valorant: "DISCORD_WEBHOOK_VALORANT",
    pubg: "DISCORD_WEBHOOK_PUBG",
    overwatch: "DISCORD_WEBHOOK_OVERWATCH"
  };

  const value = env[names[game]];

  if (!httpsUrl(value)) {
    throw new AppError("WEBHOOK_MISSING_OR_INVALID", 503);
  }

  const url = new URL(value);

  if (
    !["discord.com", "discordapp.com"].includes(url.hostname) ||
    !url.pathname.startsWith("/api/webhooks/")
  ) {
    throw new AppError("WEBHOOK_MISSING_OR_INVALID", 503);
  }

  // Discord가 생성한 메시지 ID를 응답하도록 요청합니다.
  const channels={valorant:"1512795084272173196",pubg:"1512795151985279136",overwatch:"1537369161666134046"};
  return verifiedWebhook(value,channels[game],"1312428444465762446");
}

async function postDiscord(webhook, body, isJson) {
  let response;

  try {
    response = await fetch(webhook, {
      method: "POST",
      headers: isJson
        ? { "Content-Type": "application/json" }
        : undefined,
      body: isJson ? JSON.stringify(body) : body,
      redirect: "manual",
      signal: AbortSignal.timeout(20000)
    });
  } catch {
    // 요청은 전달됐지만 응답만 유실됐을 수도 있습니다.
    throw new AppError("DISCORD_RESPONSE_UNKNOWN", 503, true);
  }

  if (response.status === 429) {
    let retryAfter = 60;

    try {
      const data = await response.json();
      const seconds = Number(data.retry_after);

      if (Number.isFinite(seconds) && seconds > 0) {
        retryAfter = Math.max(1, Math.ceil(seconds));
      }
    } catch {
      // 기본 대기 시간 사용
    }

    throw new AppError(
      "DISCORD_RATE_LIMITED",
      429,
      false,
      retryAfter
    );
  }

  if (!response.ok) {
    throw new AppError(
      `DISCORD_HTTP_${response.status}`,
      502,
      response.status >= 500
    );
  }

  try {
    const data = await response.json();

    if (typeof data.id !== "string") {
      throw new Error("메시지 ID 없음");
    }

    return data.id;
  } catch {
    throw new AppError("DISCORD_RESPONSE_UNKNOWN", 503, true);
  }
}

async function prepareBanner(url) {
  if (!validBannerUrl(url)) {
    throw new AppError("BANNER_URL_INVALID");
  }

  let response;
  let bytes;

  try {
    response = await fetch(url, {
      redirect: "manual",
      signal: AbortSignal.timeout(20000)
    });

    if (!response.ok) {
      throw new AppError(`BANNER_HTTP_${response.status}`, 502);
    }

    const type = response.headers.get("Content-Type") || "";

    if (!type.toLowerCase().startsWith("image/")) {
      throw new AppError("BANNER_NOT_IMAGE");
    }

    const declaredSize = Number(
      response.headers.get("Content-Length") || 0
    );

    if (declaredSize > MAX_BANNER_BYTES) {
      throw new AppError("BANNER_TOO_LARGE", 413);
    }

    bytes = await response.arrayBuffer();

    if (!bytes.byteLength || bytes.byteLength > MAX_BANNER_BYTES) {
      throw new AppError("BANNER_TOO_LARGE_OR_EMPTY", 413);
    }

    const form = new FormData();

    form.append(
      "payload_json",
      JSON.stringify({
        allowed_mentions: { parse: [] }
      })
    );

    form.append(
      "files[0]",
      new Blob([bytes], { type }),
      "banner.png"
    );

    return form;
  } catch (error) {
    if (error instanceof AppError) throw error;
    throw new AppError("BANNER_FETCH_FAILED", 502);
  }
}

async function acquireGameLock(env, game, owner) {
  const now = nowSeconds();

  return env.DB.prepare(`
    INSERT INTO delivery_locks (lock_key, owner, expires_at)
    VALUES (?, ?, ?)
    ON CONFLICT(lock_key) DO UPDATE SET
      owner = excluded.owner,
      expires_at = excluded.expires_at
    WHERE delivery_locks.expires_at <= ?
    RETURNING lock_key
  `).bind(
    `game:${game}`,
    owner,
    now + LOCK_SECONDS,
    now
  ).first();
}

async function releaseGameLock(env, game, owner) {
  await env.DB.prepare(`
    DELETE FROM delivery_locks
    WHERE lock_key = ? AND owner = ?
  `).bind(`game:${game}`, owner).run();
}

async function sendOneJob(env, jobId, confirmation, deadline = Infinity) {
  let job = await env.DB.prepare(`
    SELECT * FROM notification_jobs WHERE id = ?
  `).bind(jobId).first();

  if (!job) {
    throw new AppError("JOB_NOT_FOUND", 404);
  }

  if (
    confirmation?.confirm !== "SEND" ||
    confirmation?.article_url !== job.article_url
  ) {
    throw new AppError("JOB_CONFIRMATION_REQUIRED");
  }

  if (!GAMES.has(job.game)) {
    throw new AppError("INVALID_GAME");
  }

  const owner = crypto.randomUUID();
  const lock = await acquireGameLock(env, job.game, owner);

  if (!lock) {
    throw new AppError("GAME_DELIVERY_IN_PROGRESS", 409);
  }

  let claimed = false;
  let stage = "prepare";
  let sentButNotRecorded = false;

  try {
    job = await env.DB.prepare(`
      SELECT * FROM notification_jobs WHERE id = ?
    `).bind(jobId).first();

    if (job.status === "sent") {
      return {
        ok: true,
        job_id: jobId,
        status: "already_sent"
      };
    }

    if (job.status === "sending") {
      if (Number(job.locked_until) <= nowSeconds()) {
        await checkedBatch(env, [
          env.DB.prepare(`
            UPDATE notification_jobs
            SET status = 'uncertain',
                locked_until = 0,
                last_error = 'PREVIOUS_DELIVERY_INTERRUPTED'
            WHERE id = ? AND status = 'sending'
          `).bind(jobId),
          eventStatement(
            env,
            job,
            "unknown",
            "uncertain",
            null,
            "PREVIOUS_DELIVERY_INTERRUPTED"
          )
        ]);
      }

      throw new AppError("PREVIOUS_DELIVERY_REQUIRES_REVIEW", 409);
    }

    if (job.status === "uncertain") {
      throw new AppError("DELIVERY_REQUIRES_REVIEW", 409);
    }

    if (!["pending", "failed"].includes(job.status)) {
      throw new AppError("JOB_NOT_SENDABLE", 409);
    }

    if (Number(job.next_attempt_at) > nowSeconds()) {
      throw new AppError("RETRY_NOT_DUE", 409);
    }

    const claim = await env.DB.prepare(`
      UPDATE notification_jobs
      SET status = 'sending',
          attempts = attempts + 1,
          locked_until = ?,
          last_error = NULL
      WHERE id = ?
        AND status IN ('pending', 'failed')
        AND next_attempt_at <= ?
      RETURNING id
    `).bind(
      nowSeconds() + LOCK_SECONDS,
      jobId,
      nowSeconds()
    ).first();

    if (!claim) {
      throw new AppError("JOB_ALREADY_CLAIMED", 409);
    }

    claimed = true;
    let payload;

    try {
      payload = cleanPayload(JSON.parse(job.payload_json));
    } catch {
      throw new AppError("STORED_PAYLOAD_INVALID");
    }

    const webhook = await webhookFor(env, job.game);



    // 同じゲーム・同じ予定時刻では既に送ったバナーを再利用します。
    let bannerSentAt = job.banner_sent_at;

    if (!bannerSentAt) {
      const previous = await env.DB.prepare(`
        SELECT banner_sent_at
        FROM notification_jobs
        WHERE game = ?
          AND scheduled_at = ?
          AND banner_sent_at IS NOT NULL
        LIMIT 1
      `).bind(job.game, job.scheduled_at).first();

      bannerSentAt = previous?.banner_sent_at;
    }

    if (bannerSentAt) {
      stage = "banner";

      await checkedBatch(env, [
        env.DB.prepare(`
          UPDATE notification_jobs
          SET banner_sent_at = ?
          WHERE id = ?
        `).bind(bannerSentAt, jobId),
        eventStatement(env, job, "banner", "reused")
      ]);
    } else {
      stage = "banner";
      const form = await prepareBanner(job.banner_url);

      await checkedBatch(env, [
        eventStatement(env, job, "banner", "started")
      ]);

      if (nowSeconds() >= deadline) throw new AppError('SLOT_WINDOW_CLOSED', 409);
      const messageId = await postDiscord(webhook, form, false);
      sentButNotRecorded = true;

      await checkedBatch(env, [
        env.DB.prepare(`
          UPDATE notification_jobs
          SET banner_sent_at = ?
          WHERE id = ?
        `).bind(nowSeconds(), jobId),
        eventStatement(env, job, "banner", "sent", messageId)
      ]);

      sentButNotRecorded = false;
    }

    stage = "card";

    await checkedBatch(env, [
      eventStatement(env, job, "card", "started")
    ]);

    if (nowSeconds() >= deadline) throw new AppError('SLOT_WINDOW_CLOSED', 409);
    const messageId = await postDiscord(webhook, payload, true);
    sentButNotRecorded = true;

    await checkedBatch(env, [
      env.DB.prepare(`
        UPDATE notification_jobs
        SET status = 'sent',
            sent_at = ?,
            locked_until = 0,
            next_attempt_at = 0,
            last_error = NULL
        WHERE id = ?
      `).bind(nowSeconds(), jobId),
      eventStatement(env, job, "card", "sent", messageId)
    ]);

    sentButNotRecorded = false;

    return {
      ok: true,
      job_id: jobId,
      status: "sent"
    };
  } catch (error) {
    if (claimed) {
      const knownError = error instanceof AppError;
      const code = knownError ? error.code : "INTERNAL_DELIVERY_ERROR";
      const uncertain =
        sentButNotRecorded ||
        (knownError && error.uncertain);

      const status = uncertain ? "uncertain" : "failed";
      const delay = knownError ? error.retryAfter : 60;

      try {
        await checkedBatch(env, [
          env.DB.prepare(`
            UPDATE notification_jobs
            SET status = ?,
                last_error = ?,
                locked_until = 0,
                next_attempt_at = ?
            WHERE id = ? AND status = 'sending'
          `).bind(
            status,
            code,
            uncertain ? 0 : nowSeconds() + delay,
            jobId
          ),
          eventStatement(env, job, stage, status, null, code)
        ]);
      } catch {
        // 記録不能時も自動再送せず、残ったsending状態を確認対象にします。
        console.error(JSON.stringify({
          job_id: jobId,
          stage,
          error: "DELIVERY_RESULT_WRITE_FAILED"
        }));
      }

      throw new AppError(
        uncertain ? "DELIVERY_REQUIRES_REVIEW" : code,
        knownError ? error.status : 503,
        uncertain
      );
    }

    throw error;
  } finally {
    try {
      await releaseGameLock(env, job.game, owner);
    } catch {
      console.error(JSON.stringify({
        job_id: jobId,
        error: "LOCK_RELEASE_FAILED"
      }));
    }
  }
}

const SEND_CRON = "0 12 * * *";
const COLLECT_CRON = "0 11 * * *";
const COUPON_BANNER = "https://raw.githubusercontent.com/qevrin/DG-patch-notify/main/assets/pubg_coupon_banner.png";
const PLATFORM_NAMES = new Map([
  ["steam", "Steam"], ["kakao", "카카오"], ["카카오", "카카오"],
  ["epic games store", "Epic Games Store"], ["epic", "Epic Games Store"],
  ["pc", "PC"], ["playstation", "PlayStation"], ["xbox", "Xbox"], ["콘솔", "콘솔"]
]);

async function couponUpload(request, env) {
  authenticate(request, env.UPLOAD_TOKEN);
  const value = await readJson(request);
  const {code, source_url, expires_at, platform_labels,scheduled_at} = value ?? {};
  const allowedSource = typeof source_url === "string" &&
    /^https:\/\/(?:www\.)?pubg\.com\/ko\/(?:news|events\/notice)\/[1-9]\d{0,9}\/?$/.test(source_url);
  const expiry = typeof expires_at === "string" &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-]\d\d:\d\d)$/.test(expires_at)
    ? Date.parse(expires_at)/1000 : NaN;
  if (typeof code !== "string" || !/^(?=[A-Z0-9-]*[A-Z])[A-Z0-9]+(?:-[A-Z0-9]+)*$/.test(code) ||
      code.length < 5 || code.length > 32 || !allowedSource ||
      !Number.isSafeInteger(expiry) || !validUploadSlot(scheduled_at) || expiry <= scheduled_at + 30 ||
      !Array.isArray(platform_labels) || !platform_labels.length || platform_labels.length > 10 ||
      !platform_labels.every(s => typeof s === "string" && ["steam","kakao","카카오"].includes(s.toLowerCase()))) {
    throw new AppError("INVALID_OR_EXPIRED_COUPON");
  }
  const platforms = [...new Set(platform_labels.map(s => PLATFORM_NAMES.get(s.toLowerCase())))].join(", ");
  const result = await env.DB.prepare(`
    INSERT INTO coupon_jobs(code,source_url,expires_at,platforms,updated_at,scheduled_at) VALUES(?,?,?,?,?,?)
    ON CONFLICT(code) DO NOTHING
  `).bind(code, source_url, expiry, platforms, nowSeconds(),scheduled_at).run();
  if (!result.success) throw new AppError("COUPON_DB_WRITE_FAILED", 503);
  const inserted = result.meta.changes === 1;
  const existing=await env.DB.prepare("SELECT state AS status,scheduled_at FROM coupon_jobs WHERE code=?").bind(code).first();
  return reply({ok:true,inserted,queue_status:inserted?"uploaded":queueStatus(existing,scheduled_at)}, inserted ? 201 : 200);
}

async function verifiedWebhook(value, channel, guild) {
  if (typeof value !== "string" || !/^https:\/\/discord\.com\/api\/webhooks\/\d{16,22}\/[A-Za-z0-9_-]{20,}$/.test(value) ||
      typeof channel !== "string" || !/^\d{16,22}$/.test(channel) ||
      typeof guild !== "string" || !/^\d{16,22}$/.test(guild)) {
    throw new AppError("DISCORD_DESTINATION_NOT_CONFIGURED", 503);
  }
  try {
    const res = await fetch(value, {method:"GET", redirect:"manual", signal:AbortSignal.timeout(10000)});
    if (!res.ok) throw new Error();
    const info = await res.json();
    if (info.type !== 1 || info.channel_id !== channel || info.guild_id !== guild) {
      throw new AppError("DISCORD_CHANNEL_MISMATCH", 409);
    }
    return value + "?wait=true";
  } catch (err) {
    if (err instanceof AppError) throw err;
    throw new AppError("DISCORD_DESTINATION_CHECK_FAILED", 503);
  }
}

function couponWebhook(env) {
  return verifiedWebhook(env.DISCORD_WEBHOOK_PUBG_COUPON, env.PUBG_COUPON_CHANNEL_ID, env.PUBG_COUPON_GUILD_ID);
}

async function couponCron(controller, env) {
  if (env.COUPON_DELIVERY_ENABLED !== "true") return;
  const start = controller.scheduledTime / 1000;
  const deadline = start + 180;
  if (!Number.isSafeInteger(start) || nowSeconds() < start || nowSeconds() >= deadline) return;
  await env.DB.prepare(`UPDATE coupon_jobs SET state='expired',updated_at=?
    WHERE state='pending' AND expires_at<=?`).bind(nowSeconds(), nowSeconds()).run();
  const res = await env.DB.prepare(`
    SELECT id FROM coupon_jobs
    WHERE state='pending' AND scheduled_at=? AND next_attempt_at<=? AND expires_at>?
    ORDER BY expires_at,id LIMIT 10
  `).bind(start,nowSeconds(), nowSeconds() + 15).all();
  if (!res.success) throw new AppError("COUPON_DB_QUERY_FAILED",503);
  if (!res.results.length) return;
  const hook = await couponWebhook(env);
  for (const {id} of res.results) {
    if (nowSeconds() >= deadline) break;
    const row = await env.DB.prepare(`
      UPDATE coupon_jobs SET state='sending', attempts=attempts+1,updated_at=?
      WHERE id=? AND state='pending' AND scheduled_at=? AND next_attempt_at<=? AND expires_at>?
      RETURNING *
    `).bind(nowSeconds(),id,start,nowSeconds(),nowSeconds()+15).first();
    if (!row) continue;
    try {
      const messageId = await postDiscord(hook, {
        allowed_mentions:{parse:[]},
        embeds:[{
          title:"PUBG 공식 쿠폰 코드", url:row.source_url, color:0xF2A900,
          fields:[
            {name:"쿠폰 코드",value:"`"+row.code+"`"},
            {name:"대상 플랫폼",value:row.platforms,inline:true},
            {name:"만료",value:`<t:${row.expires_at}:F>`,inline:true}
          ],
          image:{url:COUPON_BANNER},footer:{text:"PUBG 공식 공지 기준"}
        }]
      }, true);
      const done = await env.DB.prepare(`UPDATE coupon_jobs SET state='sent',message_id=?,
        last_error=NULL,updated_at=? WHERE id=? AND state='sending'`)
        .bind(messageId,nowSeconds(),id).run();
      if (!done.success || done.meta.changes!==1) throw new AppError("COUPON_RECEIPT_WRITE_FAILED",503,true);
    } catch (err) {
      const code = err instanceof AppError ? err.code : "COUPON_DELIVERY_UNKNOWN";
      const uncertain = !(err instanceof AppError) || err.uncertain;
      const retry = false; // Fail closed after the scheduled invocation.
      const state = uncertain ? "uncertain" : retry ? "pending" : "failed";
      await env.DB.prepare(`UPDATE coupon_jobs SET state=?,last_error=?,next_attempt_at=?,updated_at=?
        WHERE id=? AND state='sending'`).bind(
          state,code,retry ? nowSeconds()+Math.max(5,err.retryAfter) : 0,nowSeconds(),id
        ).run();
      console.warn(JSON.stringify({code,job_id:id,state}));
      if (retry) break;
    }
  }
}

export default {
  async fetch(request, env) {
    try {
      const path = new URL(request.url).pathname;
      if (path === "/coupon-jobs" && request.method === "POST") {
        return await couponUpload(request, env);
      }
      if (path === "/coupon-health" && request.method === "GET") {
        authenticate(request, env.SEND_TOKEN);
        await couponWebhook(env);
        const table = await env.DB.prepare("SELECT id FROM coupon_jobs LIMIT 1").all();
        if (!table.success) throw new AppError("COUPON_DB_QUERY_FAILED",503);
        return reply({ok:true,destination_match:true,delivery_enabled:env.COUPON_DELIVERY_ENABLED==="true"});
      }
      if (path === "/valorant-test-health" && request.method === "GET") {
        authenticate(request, env.SEND_TOKEN);
        await verifiedWebhook(env.DISCORD_WEBHOOK_VALORANT,env.VALORANT_TEST_CHANNEL_ID,env.VALORANT_TEST_GUILD_ID);
        return reply({ok:true,destination_match:true});
      }

      if (request.method === "GET" && path === "/health") {
        await env.DB.prepare(
          "SELECT id FROM notification_jobs LIMIT 1"
        ).all();

        await env.DB.prepare(
          "SELECT lock_key FROM delivery_locks LIMIT 1"
        ).all();

        await env.DB.prepare(
          "SELECT id FROM delivery_events LIMIT 1"
        ).all();

        const couponTable=await env.DB.prepare("SELECT scheduled_at FROM coupon_jobs LIMIT 1").all();
        if(!couponTable.success)throw new AppError("COUPON_SLOT_SCHEMA_MISSING",503);
        const manualEnabled = env.MANUAL_SEND_ENABLED === "true";

        return reply({
          ok: true,
          database: "ready",
          slot_contract: 2,
          upload_auth: env.UPLOAD_TOKEN ? "configured" : "missing",
          send_auth: env.SEND_TOKEN ? "configured" : "missing",
          manual_send_enabled: manualEnabled,
          delivery: deliveryMode(env),
          scheduled_delivery: env.SCHEDULED_DELIVERY_ENABLED === "true" ? "enabled" : "disabled"
        });
      }

      if (path === "/job-status" && request.method === "POST") {
        authenticate(request,env.UPLOAD_TOKEN);
        const job=await readJson(request);
        if(!job || !GAMES.has(job.game) || !httpsUrl(job.article_url) || !validUploadSlot(job.scheduled_at) || !slotGames(job.scheduled_at*1000).includes(job.game)) throw new AppError("Invalid job fields");
        const existing=await env.DB.prepare("SELECT status,scheduled_at FROM notification_jobs WHERE game=? AND article_url=?").bind(job.game,job.article_url).first();
        return reply({ok:true,queue_status:queueStatus(existing,job.scheduled_at)});
      }
      if (path === "/jobs" && request.method === "POST") {
        authenticate(request, env.UPLOAD_TOKEN);

        const job = await readJson(request);

        if (
          !job ||
          !GAMES.has(job.game) ||
          job.format !== "ai" ||
          !httpsUrl(job.article_url) ||
          !validBannerUrl(job.banner_url) ||
          !validUploadSlot(job.scheduled_at) ||
          !slotGames(job.scheduled_at*1000).includes(job.game)
        ) {
          throw new AppError("Invalid job fields");
        }

        const payload = cleanPayload(job.payload);

        const result = await env.DB.prepare(`
          INSERT INTO notification_jobs (
            game,
            article_url,
            payload_json,
            banner_url,
            scheduled_at
          )
          VALUES (?, ?, ?, ?, ?)
          ON CONFLICT(game, article_url) DO NOTHING
        `).bind(
          job.game,
          job.article_url,
          JSON.stringify(payload),
          job.banner_url,
          job.scheduled_at
        ).run();

        if (!result.success) {
          throw new AppError("DB_WRITE_FAILED", 503);
        }

        const existing=await env.DB.prepare("SELECT status,scheduled_at FROM notification_jobs WHERE game=? AND article_url=?").bind(job.game,job.article_url).first();
        return reply({
          ok: true,
          inserted: result.meta.changes === 1,
          queue_status:result.meta.changes===1?"uploaded":queueStatus(existing,job.scheduled_at),
          delivery: deliveryMode(env)
        });
      }

      const sendMatch = path.match(/^\/jobs\/([1-9]\d*)\/send$/);

      if (sendMatch && request.method === "POST") {
        authenticate(request, env.SEND_TOKEN);

        if (env.MANUAL_SEND_ENABLED !== "true") {
          throw new AppError("MANUAL_DELIVERY_DISABLED", 409);
        }

        const jobId = Number(sendMatch[1]);

        if (!Number.isSafeInteger(jobId)) {
          throw new AppError("INVALID_JOB_ID");
        }

        const confirmation = await readJson(request);
        const result = await sendOneJob(env, jobId, confirmation);

        return reply(result);
      }

      return reply({ error: "Not found" }, 404);
    } catch (error) {
      if (error instanceof AppError) {
        return reply({ error: error.code }, error.status);
      }

      // 例外本文には認証情報が含まれる可能性があるため出力しません。
      console.error("WORKER_INTERNAL_ERROR");

      return reply({
        error: "Database or Worker operation failed"
      }, 503);
    }
  },

  async scheduled(controller, env) {
    if(controller.cron===COLLECT_CRON){await dispatchCollectors(controller,env);return;}
    if (env.SCHEDULED_DELIVERY_ENABLED !== "true" || controller.cron !== SEND_CRON) return;
    const games = slotGames(controller.scheduledTime);
    if (!games.length) return;
    const slot = controller.scheduledTime / 1000;
    const deadline = slot + 180;
    if (nowSeconds() < slot || nowSeconds() >= deadline) {
      console.warn(JSON.stringify({code: "SLOT_OUTSIDE_SEND_WINDOW", slot}));
      return;
    }
    const results = await Promise.allSettled([...games.map(async game => {
      const result = await env.DB.prepare(`
        SELECT id, article_url, status FROM notification_jobs
        WHERE game = ? AND scheduled_at = ? ORDER BY id DESC LIMIT 11
      `).bind(game, slot).all();
      if (!result.success) throw new AppError("SLOT_QUERY_FAILED", 503);
      const jobs = result.results;
      if (jobs.length > 10 || jobs.some(job => ["uncertain", "sending"].includes(job.status))) {
        throw new AppError("SLOT_REQUIRES_REVIEW", 409);
      }
      // 이전 슬롯은 조회하지 않고, 이 슬롯에는 게임별 최신 건 하나만 전송합니다.
      const job = jobs[0];
      if (!job || jobs.some(j => j.status === "sent") || !["pending", "failed"].includes(job.status)) { console.log(JSON.stringify({game,slot,outcome:job?"already_sent_or_not_sendable":"no_queued_job"})); return; }
      await sendOneJob(env, job.id, {confirm:"SEND", article_url:job.article_url}, deadline);
    }),couponCron(controller,env)]);
    results.forEach((x, i) => {
      if (x.status === "rejected") console.error(JSON.stringify({
        code: x.reason instanceof AppError ? x.reason.code : "SCHEDULED_DELIVERY_FAILED",
        game: games[i] || "coupon", slot
      }));
    });
    if (results.some(x => x.status === "rejected")) throw new Error("SCHEDULED_DELIVERY_FAILED");
  }
};
function slotGames(ms) {
  const d = new Date(ms);
  if (!Number.isSafeInteger(ms) || Number.isNaN(d.getTime()) ||
      d.getUTCHours() !== 12 || d.getUTCMinutes() !== 0 ||
      d.getUTCSeconds() !== 0 || d.getUTCMilliseconds() !== 0) return [];
  const anchor=Date.UTC(2026,11,16,12);
  return d.getUTCDay() === 3 && (ms-anchor)%(14*86400000)===0 ? ["overwatch", "valorant", "pubg"] : ["overwatch"];
}
function deliveryMode(env) {
  return env.SCHEDULED_DELIVERY_ENABLED === "true" ? "scheduled" :
    env.MANUAL_SEND_ENABLED === "true" ? "manual-only" : "disabled";
}
function validUploadSlot(slot,now=nowSeconds()){
  return Number.isSafeInteger(slot) && slot%86400===43200 && slot-3600<=now && now<slot;
}
function queueStatus(row,slot){
  if(!row)return "new";
  if(row.status==="sent")return "sent";
  if(row.scheduled_at===slot && ["pending","failed"].includes(row.status))return "already_queued";
  return "stale_conflict";
}
async function dispatchCollectors(controller,env){
  const slot=controller.scheduledTime/1000+3600;
  if(!validUploadSlot(slot) || nowSeconds()>=slot-3300) {console.warn("COLLECT_DISPATCH_LATE");return;}
  if(!env.GITHUB_DISPATCH_TOKEN){console.warn("COLLECT_DISPATCH_TOKEN_MISSING");return;}
  const resp=await fetch("https://api.github.com/repos/qevrin/DG-patch-notify/actions/workflows/production-notify.yml/dispatches",{
    method:"POST",redirect:"manual",
    headers:{"Authorization":"Bearer "+env.GITHUB_DISPATCH_TOKEN,"Accept":"application/vnd.github+json","Content-Type":"application/json","User-Agent":"DG-Patch-Notify"},
    body:JSON.stringify({ref:"main",inputs:{slot_utc:String(slot)}}),signal:AbortSignal.timeout(20000)
  });
  if(!resp.ok)throw new AppError("COLLECT_DISPATCH_HTTP_"+resp.status,503);
  console.log(JSON.stringify({slot,outcome:"collection_dispatched"}));
}
export { slotGames, validUploadSlot, queueStatus };
