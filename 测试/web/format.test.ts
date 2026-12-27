import { describe, expect, it } from "vitest";

import {
  categoryLabel,
  formatClock,
  formatCountdown,
  formatDateTime,
  levelLabel,
  previewAppBatch,
  previewAppId,
  qrProgress,
  shortSource,
  splitIps,
  timeAgo,
} from "../../web/src/format";

describe("formatCountdown", () => {
  it("formats mm:ss under an hour", () => {
    expect(formatCountdown(125)).toBe("2:05");
    expect(formatCountdown(59)).toBe("0:59");
    expect(formatCountdown(60)).toBe("1:00");
  });

  it("formats h:mm:ss for an hour or more", () => {
    expect(formatCountdown(3725)).toBe("1:02:05");
    expect(formatCountdown(3600)).toBe("1:00:00");
  });

  it("clamps zero/negative/fractional/nullish values", () => {
    expect(formatCountdown(0)).toBe("0:00");
    expect(formatCountdown(-12)).toBe("0:00");
    expect(formatCountdown(0.2)).toBe("0:01");
    expect(formatCountdown(null)).toBe("0:00");
    expect(formatCountdown(undefined)).toBe("0:00");
    expect(formatCountdown(Number.NaN)).toBe("0:00");
  });
});

describe("timeAgo", () => {
  const now = 1_700_000_000;

  it("returns dash for missing timestamp", () => {
    expect(timeAgo(null, now)).toBe("—");
    expect(timeAgo(undefined, now)).toBe("—");
  });

  it("formats recent times in Chinese", () => {
    expect(timeAgo(now - 2, now)).toBe("刚刚");
    expect(timeAgo(now, now)).toBe("刚刚");
    expect(timeAgo(now + 30, now)).toBe("刚刚");
    expect(timeAgo(now - 45, now)).toBe("45 秒前");
    expect(timeAgo(now - 60, now)).toBe("1 分钟前");
    expect(timeAgo(now - 3599, now)).toBe("59 分钟前");
    expect(timeAgo(now - 3600, now)).toBe("1 小时前");
    expect(timeAgo(now - 86_400, now)).toBe("1 天前");
    expect(timeAgo(now - 3 * 86_400 - 5, now)).toBe("3 天前");
  });
});

describe("formatClock / formatDateTime", () => {
  const ts = new Date(2026, 11, 26, 21, 30, 5).getTime() / 1000;

  it("formats wall clock with zero padding", () => {
    expect(formatClock(ts)).toBe("21:30:05");
    expect(formatClock(null)).toBe("—");
  });

  it("formats date and time", () => {
    expect(formatDateTime(ts)).toBe("12-26 21:30");
    expect(formatDateTime(undefined)).toBe("—");
  });
});

describe("shortSource", () => {
  it("extracts hostname from urls", () => {
    expect(shortSource("https://myip.ipip.net")).toBe("myip.ipip.net");
    expect(shortSource("https://ddns.oray.com/checkip")).toBe("ddns.oray.com");
    expect(shortSource("https://www.example.com/x")).toBe("example.com");
    expect(shortSource("http://127.0.0.1:8899/ip")).toBe("127.0.0.1:8899");
  });

  it("handles missing or invalid values", () => {
    expect(shortSource(null)).toBe("未知来源");
    expect(shortSource("")).toBe("未知来源");
    expect(shortSource("not a url")).toBe("not a url");
  });
});

describe("splitIps", () => {
  it("splits semicolon separated ip strings", () => {
    expect(splitIps("192.0.2.1;192.0.2.2")).toEqual(["192.0.2.1", "192.0.2.2"]);
    expect(splitIps("192.0.2.1")).toEqual(["192.0.2.1"]);
    expect(splitIps(null)).toEqual([]);
    expect(splitIps("")).toEqual([]);
  });
});

describe("qrProgress", () => {
  it("computes remaining seconds and percent", () => {
    expect(qrProgress(1000, 115, 945)).toEqual({ remaining: 55, percent: 48 });
    expect(qrProgress(1000, 115, 1000)).toEqual({ remaining: 0, percent: 0 });
    expect(qrProgress(1000, 115, 1200)).toEqual({ remaining: 0, percent: 0 });
    expect(qrProgress(1000, 115, 900)).toEqual({ remaining: 100, percent: 87 });
    expect(qrProgress(1000, 115, 800)).toEqual({ remaining: 115, percent: 100 });
    expect(qrProgress(null, 115, 500)).toEqual({ remaining: 0, percent: 0 });
  });
});

describe("previewAppId", () => {
  it("extracts ids from plain ids and urls", () => {
    expect(previewAppId("1000002")).toBe("1000002");
    expect(previewAppId("  1000002 ")).toBe("1000002");
    expect(
      previewAppId("https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000002"),
    ).toBe("1000002");
    expect(previewAppId("#apps/modApiApp/2000003?from=nav")).toBe("2000003");
    expect(previewAppId("#apps/3000004")).toBe("3000004");
  });

  it("returns null for incomplete or invalid input", () => {
    expect(previewAppId("")).toBeNull();
    expect(previewAppId("12")).toBeNull();
    expect(previewAppId("abc")).toBeNull();
    expect(previewAppId("modApiApp/12ab")).toBeNull();
  });
});

describe("previewAppBatch", () => {
  it("parses mixed separators, ids and urls", () => {
    const raw =
      "1000002, 1000003，1000004、\n" +
      "https://work.weixin.qq.com/wework_admin/frame#apps/modApiApp/1000005; 2000003\t" +
      "modApiApp/3000004";
    expect(previewAppBatch(raw)).toEqual({
      ids: [
        "1000002",
        "1000003",
        "1000004",
        "1000005",
        "2000003",
        "3000004",
      ],
      invalidCount: 0,
      duplicateCount: 0,
    });
  });

  it("counts invalid tokens and collapses duplicates", () => {
    expect(previewAppBatch("1000002, abc，1000002; 123 https://example.com/x")).toEqual({
      ids: ["1000002"],
      invalidCount: 3,
      duplicateCount: 1,
    });
  });

  it("empty input", () => {
    expect(previewAppBatch("")).toEqual({ ids: [], invalidCount: 0, duplicateCount: 0 });
    expect(previewAppBatch(" ,，; \n")).toEqual({ ids: [], invalidCount: 0, duplicateCount: 0 });
  });

  it("single previewAppId trims trailing slash for numeric ids", () => {
    expect(previewAppId("1000002/")).toBe("1000002");
    expect(previewAppId("1000002,2000003")).toBeNull();
  });
});

describe("labels", () => {
  it("maps categories", () => {
    expect(categoryLabel("login")).toBe("登录");
    expect(categoryLabel("ip")).toBe("IP 检测");
    expect(categoryLabel("update")).toBe("可信 IP");
    expect(categoryLabel("system")).toBe("系统");
    expect(categoryLabel("other")).toBe("other");
  });

  it("maps levels", () => {
    expect(levelLabel("info")).toBe("信息");
    expect(levelLabel("success")).toBe("成功");
    expect(levelLabel("warning")).toBe("警告");
    expect(levelLabel("error")).toBe("错误");
  });
});
