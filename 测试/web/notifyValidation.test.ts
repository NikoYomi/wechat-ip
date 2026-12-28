import { describe, expect, it } from "vitest";

import {
  buildCallbackUrl,
  CALLBACK_AES_KEY_PATTERN,
  CALLBACK_TOKEN_PATTERN,
  validateCallbackInputs,
} from "../../web/src/notifyValidation";

const GOOD_TOKEN = "CallbackToken123";
const GOOD_AES = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/abcde"; // 43 位

describe("validateCallbackInputs", () => {
  it("accepts both blank (keep existing)", () => {
    expect(validateCallbackInputs("", "")).toBeNull();
    expect(validateCallbackInputs("   ", "  ")).toBeNull();
  });

  it("accepts valid token and 43-char Base64 AES key", () => {
    expect(GOOD_AES).toHaveLength(43);
    expect(CALLBACK_TOKEN_PATTERN.test(GOOD_TOKEN)).toBe(true);
    expect(CALLBACK_AES_KEY_PATTERN.test(GOOD_AES)).toBe(true);
    expect(validateCallbackInputs(GOOD_TOKEN, GOOD_AES)).toBeNull();
    expect(validateCallbackInputs(` ${GOOD_TOKEN} `, ` ${GOOD_AES} `)).toBeNull();
  });

  it("rejects invalid token format", () => {
    for (const bad of ["bad token", "abc_def", "中文token", "a".repeat(65), "-abc"]) {
      expect(validateCallbackInputs(bad, GOOD_AES)).toContain("回调 Token");
    }
    expect(validateCallbackInputs("A".repeat(64), GOOD_AES)).toBeNull();
  });

  it("rejects invalid EncodingAESKey format", () => {
    for (const bad of [
      "short",
      "A".repeat(42),
      "A".repeat(44),
      "!" + GOOD_AES.slice(1),
      GOOD_AES + "=",
      "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_abcde", // URL-safe 字母表不合法
    ]) {
      expect(validateCallbackInputs(GOOD_TOKEN, bad)).toContain("EncodingAESKey");
    }
  });

  it("requires filling both when neither is configured yet", () => {
    expect(validateCallbackInputs(GOOD_TOKEN, "")).toBe("请同时填写回调 Token 与 EncodingAESKey");
    expect(validateCallbackInputs("", GOOD_AES)).toBe("请同时填写回调 Token 与 EncodingAESKey");
  });

  it("allows updating a single field when the other is already configured", () => {
    expect(validateCallbackInputs(GOOD_TOKEN, "", { hasAesKey: true })).toBeNull();
    expect(validateCallbackInputs("", GOOD_AES, { hasToken: true })).toBeNull();
  });

  it("still validates format of a single provided field", () => {
    expect(validateCallbackInputs("bad token!", "", { hasAesKey: true })).toContain("回调 Token");
    expect(validateCallbackInputs("", "short", { hasToken: true })).toContain("EncodingAESKey");
  });
});

describe("buildCallbackUrl", () => {
  it("uses configured base url and strips trailing slashes", () => {
    expect(buildCallbackUrl("https://wechatip.example.test")).toBe(
      "https://wechatip.example.test/api/wecom/callback",
    );
    expect(buildCallbackUrl("https://wechatip.example.test///")).toBe(
      "https://wechatip.example.test/api/wecom/callback",
    );
    expect(buildCallbackUrl("  http://192.0.2.10:8723/  ")).toBe(
      "http://192.0.2.10:8723/api/wecom/callback",
    );
  });

  it("falls back to current origin when base url is blank", () => {
    expect(buildCallbackUrl("", "https://wechatip.example.test")).toBe(
      "https://wechatip.example.test/api/wecom/callback",
    );
    expect(buildCallbackUrl("   ", "http://127.0.0.1:8723/")).toBe(
      "http://127.0.0.1:8723/api/wecom/callback",
    );
  });

  it("keeps current origin when callback port is disabled", () => {
    expect(
      buildCallbackUrl("", "http://192.168.1.10:8723", { port: 8723, callback_port: null }),
    ).toBe("http://192.168.1.10:8723/api/wecom/callback");
  });

  it("switches to the dedicated callback port when accessed directly on the main port", () => {
    expect(
      buildCallbackUrl("", "http://192.168.1.10:8723", { port: 8723, callback_port: 8724 }),
    ).toBe("http://192.168.1.10:8724/api/wecom/callback");
    expect(
      buildCallbackUrl("", "http://nas.local:9000/", { port: 9000, callback_port: 8724 }),
    ).toBe("http://nas.local:8724/api/wecom/callback");
  });

  it("keeps public reverse-proxy origin when callback port is enabled", () => {
    expect(
      buildCallbackUrl("", "https://wechatip.example.test", { port: 8723, callback_port: 8724 }),
    ).toBe("https://wechatip.example.test/api/wecom/callback");
    expect(
      buildCallbackUrl("", "http://203.0.113.5", { port: 8723, callback_port: 8724 }),
    ).toBe("http://203.0.113.5/api/wecom/callback");
  });

  it("prefers configured base url even when callback port is enabled", () => {
    expect(
      buildCallbackUrl("https://cb.example.test/", "http://192.168.1.10:8723", {
        port: 8723,
        callback_port: 8724,
      }),
    ).toBe("https://cb.example.test/api/wecom/callback");
  });
});
