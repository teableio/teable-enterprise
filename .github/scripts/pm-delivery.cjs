"use strict";
// All private PR metadata stays in this process. Only delivery IDs, PR numbers
// and commit evidence go to the verified project endpoint.
const sha = /^[a-f0-9]{40}$/;
// GitHub lists at most 3000 files of a pull request, 100 per page.
const listable = 3000;
async function read(path) {
  const response = await fetch(
    "https://api.github.com/repos/teableio/teable-ee/" + path,
    {
      headers: {
        Authorization: "Bearer " + process.env.GH_TOKEN,
        Accept: "application/vnd.github+json",
        "User-Agent": "Teable-Project-Delivery",
      },
      signal: AbortSignal.timeout(20000),
      redirect: "error",
    },
  );
  if (!response.ok)
    throw Error("GitHub read HTTP " + response.status, {
      cause: response.status,
    });
  return response.json();
}
async function evidence(get, pr, staging) {
  if (!/^[1-9]\d*$/.test(pr) || !sha.test(staging))
    throw Error("Unexpected delivery target");
  const info = await get("pulls/" + pr);
  if (info.base?.ref !== "develop" || info.head?.ref === "testing-cn")
    return null;
  if (info.state === "closed" && info.merged === false) return { closed: true };
  if (!info.merged) return null;
  const merge = info.merge_commit_sha;
  if (!sha.test(merge) || !info.changed_files) return null;
  // A merged mobile or mixed PR is still merged. A cloud deployment alone
  // never proves delivery of the native build, so a person has to confirm it.
  // The same goes for a PR whose files cannot all be listed.
  const manual = { sha: merge, covered: false, manual: true };
  if (info.changed_files > listable) return manual;
  const files = [];
  for (let page = 1; files.length < info.changed_files; page++) {
    const batch = await get(
      "pulls/" + pr + "/files?per_page=100&page=" + page,
    );
    if (!Array.isArray(batch) || !batch.length) break;
    files.push(...batch);
  }
  if (files.length !== info.changed_files)
    throw Error("Incomplete PR file list");
  if (
    files.some((f) =>
      /(^|\/)(mobile|ios|android|native)(\/|$)/i.test(f.filename),
    )
  )
    return manual;
  const comparison = await get("compare/" + merge + "..." + staging);
  if (!["identical", "ahead", "behind", "diverged"].includes(comparison.status))
    throw Error("Unknown commit comparison");
  return {
    sha: merge,
    covered: ["identical", "ahead"].includes(comparison.status),
  };
}
async function reconcile(send, get = read) {
  let after = 0,
    seen = 0,
    confirmed = 0,
    failed = 0;
  const cache = new Map(),
    errors = new Set();
  for (;;) {
    const { rows, next } = await send("deliveryPage", { after });
    if (!Array.isArray(rows) || rows.length > 25) throw Error("Invalid page");
    const checks = [];
    for (const { id, pr, staging } of rows) {
      seen++;
      const key = pr + "/" + staging;
      try {
        if (!cache.has(key)) cache.set(key, await evidence(get, pr, staging));
        const match = cache.get(key);
        if (match) checks.push({ id, pr, staging, ...match });
      } catch (error) {
        if (Number.isInteger(error?.cause)) errors.add(error.cause);
        failed++;
      }
    }
    if (checks.length) {
      const { applied } = await send("deliveryResults", { after, checks });
      if (
        !Number.isSafeInteger(applied) ||
        applied < 0 ||
        applied > checks.length
      )
        throw Error("Invalid project confirmation");
      confirmed += applied;
    }
    if (next === null) break;
    if (!Number.isSafeInteger(next) || next <= after)
      throw Error("Invalid cursor");
    after = next;
  }
  console.log(
    "Delivery checks: " +
      seen +
      ", confirmed: " +
      confirmed +
      ", failed: " +
      failed,
  );
  if (errors.size) console.error("GitHub status codes", [...errors].join(", "));
  if (failed) throw Error("Some GitHub evidence was unavailable");
  return confirmed;
}
// A transient signing-key lookup failure is surfaced as an identity rejection.
// Reissue the same idempotent request with a fresh job identity. Never retry
// a rejected payload or a forbidden action.
async function signed(
  send,
  event,
  fields,
  delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await send(event, fields);
    } catch (error) {
      const transient =
        /^(?:Project Management rejected (?:deliveryPage|deliveryResults) \(HTTP (?:401|429|50[0234])\)|GitHub identity HTTP (?:429|50[0234]))$/.test(
          error.message,
        );
      if (!transient || attempt >= 2) throw error;
      await delay(1500 * (attempt + 1));
    }
  }
}
module.exports = { evidence, reconcile, signed };
if (require.main === module) {
  const { send } = require("./pm-event.cjs");
  reconcile((event, fields) => signed(send, event, fields)).catch((error) => {
    const status = error.message?.match(
      /^Project Management rejected (deliveryPage|deliveryResults) \(HTTP \d{3}\)$/,
    );
    console.error(status ? status[0] : "Delivery check failed");
    process.exitCode = 1;
  });
}
