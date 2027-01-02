import { nextTick, onDeactivated, onScopeDispose, shallowReactive } from "vue";

const BATCH_SIZE = 5;
const LANES = 2;
const UNVERIFIED = { status: "unknown" };
const requestFor = (item) => ({
  url: item?.share_url || item?.url || "",
  password: item?.password || "",
  cloud_type: item?.cloud_type || item?.resource_type || item?.provider || "",
});
const keyFor = ({ url, password }) => JSON.stringify([url, password]);

export function useLinkChecks(getClient) {
  const verdicts = shallowReactive(new Map());
  let active;
  let disposed = false;

  function cancel(keepResolved = false) {
    active?.abort();
    active = undefined;
    if (keepResolved === true) {
      for (const [key, verdict] of verdicts) {
        if (verdict.status === "checking") verdicts.delete(key);
      }
    } else {
      verdicts.clear();
    }
  }

  onScopeDispose(() => { disposed = true; cancel(); });
  onDeactivated(cancel);

  function statusFor(item) {
    const link = requestFor(item);
    return link.url ? verdicts.get(keyFor(link)) || UNVERIFIED : null;
  }

  function isInvalid(item) {
    return statusFor(item)?.status === "invalid";
  }

  async function check(items) {
    if (disposed) return;
    cancel();
    const controller = new AbortController();
    active = controller;
    const links = new Map();
    for (const item of items) {
      const link = requestFor(item);
      if (!link.url) continue;
      const key = keyFor(link);
      links.set(key, link);
      verdicts.set(key, { status: "checking" });
    }
    // Commit the results (and lightweight pending indicators) before requesting verification.
    await nextTick();
    const entries = [...links];
    let offset = 0;
    async function lane() {
      while (!controller.signal.aborted && offset < entries.length) {
        const chunk = entries.slice(offset, offset + BATCH_SIZE);
        offset += BATCH_SIZE;
        let results;
        try {
          const data = await getClient().post("search/check-links", { links: chunk.map(([, link]) => link) },
            { signal: controller.signal, feedback: "silent" });
          results = data.items;
        } catch {
          // A verification failure must not interrupt search or label links invalid.
        }
        if (controller.signal.aborted) return;
        chunk.forEach(([key], index) => {
          const result = results?.[index];
          verdicts.set(key, ["valid", "invalid", "unknown"].includes(result?.status) ? result : UNVERIFIED);
        });
      }
    }
    await Promise.all(Array.from({ length: LANES }, lane));
  }

  return { check, cancel, statusFor, isInvalid };
}
