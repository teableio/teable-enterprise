"use strict";
// The Project Management worker validates the repository, workflow, event,
// ref and run. Each short-lived GitHub identity signs one exact request.
const { createHash } = require("node:crypto");
const protocol = "pm-release-v1";
const endpoint = "https://web--pm.teable.site/release-api/receipt";

async function send(event, fields) {
  const body = JSON.stringify({ event, fields });
  const audience =
    protocol + ":" + createHash("sha256").update(body).digest("hex");
  const auth = process.env.ACTIONS_ID_TOKEN_REQUEST_TOKEN;
  const request = process.env.ACTIONS_ID_TOKEN_REQUEST_URL;
  if (!auth || !request) throw Error("GitHub Actions identity unavailable");
  const url = new URL(request);
  url.searchParams.set("audience", audience);
  const token = await fetch(url, {
    headers: { Authorization: "Bearer " + auth },
    redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
  if (!token.ok) throw Error("GitHub identity HTTP " + token.status);
  const { value } = await token.json();
  if (!value) throw Error("Missing identity");
  const response = await fetch(endpoint, {
    method: "POST",
    redirect: "error",
    body,
    headers: {
      "Content-Type": "application/json",
      "X-Release-Identity": value,
      "User-Agent": "Teable-Release-Actions/1",
    },
    signal: AbortSignal.timeout(25000),
  });
  if (!response.ok)
    throw Error(
      "Project Management rejected " +
        event +
        " (HTTP " +
        response.status +
        ")",
    );
  const receipt = await response.json();
  if (
    receipt.protocol !== protocol ||
    receipt.event !== event ||
    !receipt.result
  )
    throw Error("Missing Project Management receipt");
  return receipt.result;
}

module.exports = { send };
if (require.main === module) {
  const [event] = process.argv.slice(2);
  const payload = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
  send(event, payload)
    .then((result) => process.stdout.write(JSON.stringify(result)))
    .catch((e) => {
      console.error(e.message);
      process.exitCode = 1;
    });
}
