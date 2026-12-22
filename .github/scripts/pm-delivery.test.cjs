const assert = require("node:assert/strict");
const { test } = require("node:test");
const { evidence, reconcile } = require("./pm-delivery.cjs");
const head = "1".repeat(40),
  merge = "a".repeat(40);
const pull = {
  state: "closed",
  merged: true,
  merge_commit_sha: merge,
  changed_files: 1,
  base: { ref: "develop" },
  head: { ref: "feature" },
};
const replies = (items) => async () => items.shift();
test("requires actual staging ancestry and distinguishes pending coverage", async () => {
  for (const status of ["ahead", "identical", "behind", "diverged"]) {
    const paths = [];
    const result = await evidence(
      async (path) => {
        paths.push(path);
        return [pull, [{ filename: "src/index.ts" }], { status }][
          paths.length - 1
        ];
      },
      "100",
      head,
    );
    assert.equal(paths[2], "compare/" + merge + "..." + head);
    assert.deepEqual(result, {
      sha: merge,
      covered: ["ahead", "identical"].includes(status),
    });
  }
});
test("mobile and mixed PRs retain merge evidence without claiming native delivery", async () => {
  for (const files of [
    [{ filename: "enterprise/mobile/a.ts" }],
    [{ filename: "web/component.tsx" }, { filename: "enterprise/mobile/src/features/tree/CreateNodeSheet.tsx" }],
  ]) {
    const result = await evidence(
      replies([{ ...pull, changed_files: files.length }, files]),
      "5090",
      merge,
    );
    assert.deepEqual(result, { sha: merge, covered: false, manual: true });
  }
});
test("reads every page of a large PR before comparing it", async () => {
  const web = Array.from({ length: 325 }, (_, i) => ({
    filename: "src/" + i + ".ts",
  }));
  const native = [...web.slice(1), { filename: "enterprise/mobile/a.ts" }];
  const paths = [];
  const api = (files, count = files.length) => async (path) => {
    paths.push(path);
    if (path === "pulls/5142") return { ...pull, changed_files: count };
    if (path.startsWith("compare/")) return { status: "ahead" };
    const page = Number(path.match(/&page=(\d+)$/)[1]);
    return files.slice((page - 1) * 100, page * 100);
  };
  assert.deepEqual(await evidence(api(web), "5142", head), {
    sha: merge,
    covered: true,
  });
  assert.equal(paths.filter((p) => p.includes("/files?")).length, 4);
  // Mobile code on the last page still counts.
  assert.deepEqual(await evidence(api(native), "5142", head), {
    sha: merge,
    covered: false,
    manual: true,
  });
  // A short list proves nothing, and one GitHub cannot list needs a person.
  await assert.rejects(evidence(api(web, 326), "5142", head), /Incomplete/);
  paths.length = 0;
  assert.deepEqual(await evidence(api(web, 3001), "5142", head), {
    sha: merge,
    covered: false,
    manual: true,
  });
  assert.deepEqual(paths, ["pulls/5142"]);
});
test("closed, testing and open PRs never cause acceptance", async () => {
  assert.deepEqual(
    await evidence(replies([{ ...pull, merged: false }]), "11", head),
    { closed: true },
  );
  for (const cases of [
    [{ ...pull, changed_files: 0 }],
    [{ ...pull, head: { ref: "testing-cn" } }],
    [{ ...pull, state: "open", merged: false }],
  ]) {
    assert.equal(await evidence(replies(cases), "11", head), null);
  }
  await assert.rejects(evidence(replies([]), "../../invalid", head));
});
test("two links to one PR are checked together, a missing PR does not suppress them", async () => {
  const request = { id: 2, pr: "33", staging: head };
  let results;
  let count = 0;
  await assert.rejects(
    reconcile(
      async (event, body) => {
        if (event === "deliveryPage")
          return {
            rows: [
              { ...request, pr: "34", id: 1 },
              request,
              { ...request, id: 3 },
            ],
            next: null,
          };
        assert.equal(event, "deliveryResults");
        results = body.checks;
        return { applied: 2 };
      },
      async (path) => {
        count++;
        if (path === "pulls/34") throw Error("missing");
        return { ...pull, merged: false };
      },
    ),
  );
  assert.deepEqual(results, [
    { ...request, closed: true },
    { ...request, id: 3, closed: true },
  ]);
  assert.equal(count, 2);
});
test("reissues identical requests on transient verification failure, never on forbidden or malformed data", async () => {
  const { signed } = require("./pm-delivery.cjs");
  for (const code of [401, 429, 502, 403, 409]) {
    let calls = 0;
    const probe = async (event, fields) => {
      calls++;
      assert.equal(event, "deliveryPage");
      assert.deepEqual(fields, { after: 25 });
      if (calls < 3)
        throw Error(
          "Project Management rejected deliveryPage (HTTP " + code + ")",
        );
      return { rows: [], next: null };
    };
    const operation = signed(
      probe,
      "deliveryPage",
      { after: 25 },
      async () => {},
    );
    if (code === 403 || code === 409) {
      await assert.rejects(operation);
      assert.equal(calls, 1);
    } else {
      assert.deepEqual(await operation, { rows: [], next: null });
      assert.equal(calls, 3);
    }
  }
});
