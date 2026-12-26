import { describe, expect, it } from "vitest";

import {
  IGNORE_STORAGE_KEY,
  SNOOZE_STORAGE_KEY,
  ignoreVersion,
  isVersionIgnored,
  isVersionSnoozed,
  shouldShowUpdateNotice,
  snoozeVersion,
  type VersionStorage,
} from "../../web/src/version";

class MemoryStorage implements VersionStorage {
  private data = new Map<string, string>();
  getItem(key: string): string | null {
    return this.data.has(key) ? (this.data.get(key) as string) : null;
  }
  setItem(key: string, value: string): void {
    this.data.set(key, value);
  }
}

describe("update notice preferences", () => {
  it("ignores only the ignored version in localStorage-style storage", () => {
    const local = new MemoryStorage();
    expect(isVersionIgnored("0.2.0", local)).toBe(false);
    ignoreVersion("0.2.0", local);
    expect(local.getItem(IGNORE_STORAGE_KEY)).toBe("0.2.0");
    expect(isVersionIgnored("0.2.0", local)).toBe(true);
    expect(isVersionIgnored("0.3.0", local)).toBe(false);
  });

  it("snoozes only the snoozed version in sessionStorage-style storage", () => {
    const session = new MemoryStorage();
    expect(isVersionSnoozed("0.2.0", session)).toBe(false);
    snoozeVersion("0.2.0", session);
    expect(session.getItem(SNOOZE_STORAGE_KEY)).toBe("0.2.0");
    expect(isVersionSnoozed("0.2.0", session)).toBe(true);
    expect(isVersionSnoozed("0.3.0", session)).toBe(false);
  });

  it("empty version never ignored/snoozed and never written", () => {
    const storage = new MemoryStorage();
    ignoreVersion("", storage);
    snoozeVersion("", storage);
    expect(storage.getItem(IGNORE_STORAGE_KEY)).toBeNull();
    expect(storage.getItem(SNOOZE_STORAGE_KEY)).toBeNull();
    expect(isVersionIgnored("", storage)).toBe(false);
    expect(isVersionSnoozed("", storage)).toBe(false);
  });

  it("shouldShowUpdateNotice respects both ignore and snooze", () => {
    const local = new MemoryStorage();
    const session = new MemoryStorage();
    const info = { has_update: true, latest: "0.2.0" };
    expect(shouldShowUpdateNotice(info, { local, session })).toBe(true);
    expect(shouldShowUpdateNotice({ has_update: false, latest: "0.2.0" }, { local, session })).toBe(false);
    expect(shouldShowUpdateNotice(null, { local, session })).toBe(false);
    expect(shouldShowUpdateNotice({ has_update: true, latest: "" }, { local, session })).toBe(false);

    snoozeVersion("0.2.0", session);
    expect(shouldShowUpdateNotice(info, { local, session })).toBe(false);
    // 新版本号不受旧版本沉默影响
    expect(shouldShowUpdateNotice({ has_update: true, latest: "0.3.0" }, { local, session })).toBe(true);

    ignoreVersion("0.2.0", local);
    expect(shouldShowUpdateNotice(info, { local, session })).toBe(false);
  });

  it("tolerates unavailable or throwing storage", () => {
    const throwing: VersionStorage = {
      getItem() {
        throw new Error("denied");
      },
      setItem() {
        throw new Error("denied");
      },
    };
    expect(() => ignoreVersion("0.2.0", throwing)).not.toThrow();
    expect(() => snoozeVersion("0.2.0", throwing)).not.toThrow();
    expect(isVersionIgnored("0.2.0", throwing)).toBe(false);
    expect(isVersionSnoozed("0.2.0", throwing)).toBe(false);
    // 存储不可用时不抑制提示
    expect(shouldShowUpdateNotice({ has_update: true, latest: "0.2.0" }, { local: null, session: null })).toBe(true);
  });
});
