"use strict";
// Invoked only after the signed attempt has been acknowledged. Never log card
// content, a destination or a HTTP response in the public runner.
function card(build, run) {
  const state = {
    Released: [build.uploaded ? "成功" : "成功（未上传）", "green"],
    Fail: ["失败", "red"],
    Cancelled: ["已取消", "grey"],
    Unknown: ["状态未知", "grey"],
  }[build.status];
  if (!state) return null;
  const button = (label, url) => ({
    tag: "button",
    text: { tag: "plain_text", content: label },
    behaviors: [{ type: "open_url", default_url: url }],
  });
  const buttons = [
    button(
      "查看 CI",
      "https://github.com/teableio/teable-enterprise/actions/runs/" + run,
    ),
  ];
  if (build.ios === "Success" && build.uploaded)
    buttons.push(
      button(
        "TestFlight",
        "https://appstoreconnect.apple.com/apps/6810557646/testflight/ios",
      ),
    );
  if (build.android === "Success") {
    if (build.uploaded)
      buttons.push(button("APK 下载", "https://teable.ai/download/android"));
    else if (build.apk.startsWith("https://github.com/teableio/"))
      buttons.push(button("APK 下载", build.apk));
  }
  buttons.push(button("研发协作台", "https://web--pm.teable.site/"));
  const text = (content) => ({
    tag: "div",
    text: { tag: "plain_text", content },
  });
  return {
    msg_type: "interactive",
    card: {
      schema: "2.0",
      header: {
        template: state[1],
        title: {
          tag: "plain_text",
          content:
            "移动端构建" +
            state[0] +
            " " +
            (build.version || "") +
            " (" +
            build.number +
            ")",
        },
      },
      body: {
        elements: [
          text(
            "iOS " +
              build.ios +
              " · Android " +
              build.android +
              " · Play " +
              build.play,
          ),
          text(
            (build.author || "") +
              " · " +
              build.commit.slice(0, 8) +
              " · " +
              (build.duration ?? "?") +
              " 分钟",
          ),
          text(build.message.slice(0, 1200) || "无提交说明"),
          {
            tag: "column_set",
            columns: buttons.map((b) => ({
              tag: "column",
              width: "weighted",
              weight: 1,
              elements: [b],
            })),
          },
        ],
      },
    },
  };
}
async function notify(build, env, request = fetch) {
  const message = card(build, env.GITHUB_RUN_ID);
  if (!message) return;
  if (!env.FEISHU_WEBHOOK_URL || !env.MOBILE_FEISHU_EXTRA_WEBHOOK)
    console.warn(
      "::warning::A mobile notification destination is not configured",
    );
  const destinations = [
    ...new Set(
      [env.FEISHU_WEBHOOK_URL, env.MOBILE_FEISHU_EXTRA_WEBHOOK].filter(Boolean),
    ),
  ];
  const results = await Promise.allSettled(
    destinations.map(async (url) => {
      if (new URL(url).protocol !== "https:")
        throw Error("Invalid destination");
      const res = await request(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(message),
        redirect: "error",
        signal: AbortSignal.timeout(15000),
      });
      if (!res.ok || (await res.json()).code !== 0)
        throw Error("Delivery failed");
    }),
  );
  if (!destinations.length || results.some((x) => x.status === "rejected"))
    throw Error("Mobile notification delivery incomplete");
}
module.exports = { notify };
if (require.main === module) {
  const build = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
  notify(build, process.env).catch(() => {
    console.error("::error::Mobile notification delivery incomplete");
    process.exitCode = 1;
  });
}
