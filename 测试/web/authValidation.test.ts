import { describe, expect, it } from "vitest";

import {
  PASSWORD_MIN_LENGTH,
  validateLoginInput,
  validatePasswordChange,
  validateUsername,
} from "../../web/src/authValidation";

describe("validateLoginInput", () => {
  it("requires username and password", () => {
    expect(validateLoginInput("", "x")).toBe("请输入用户名");
    expect(validateLoginInput("   ", "x")).toBe("请输入用户名");
    expect(validateLoginInput("admin", "")).toBe("请输入密码");
  });

  it("accepts normal input", () => {
    expect(validateLoginInput("admin", "admin123456")).toBeNull();
    expect(validateLoginInput("  admin  ", "p")).toBeNull();
  });
});

describe("validatePasswordChange", () => {
  it("requires current password and new password", () => {
    expect(validatePasswordChange("", "NewPass#2026", "NewPass#2026")).toBe("请输入当前密码");
    expect(validatePasswordChange("old", "", "")).toBe("请输入新密码");
  });

  it("enforces minimum and maximum length", () => {
    expect(PASSWORD_MIN_LENGTH).toBe(8);
    expect(validatePasswordChange("old", "1234567", "1234567")).toBe("新密码长度至少 8 位");
    expect(validatePasswordChange("old", "x".repeat(129), "x".repeat(129))).toBe(
      "新密码过长（最多 128 位）",
    );
    expect(validatePasswordChange("old", "12345678", "12345678")).toBeNull();
  });

  it("checks confirmation match and difference from current", () => {
    expect(validatePasswordChange("old", "NewPass#2026", "Other#2026")).toBe(
      "两次输入的新密码不一致",
    );
    expect(validatePasswordChange("SamePass#1", "SamePass#1", "SamePass#1")).toBe(
      "新密码不能与当前密码相同",
    );
  });

  it("accepts a valid change", () => {
    expect(validatePasswordChange("admin123456", "StrongPass#2026", "StrongPass#2026")).toBeNull();
  });
});


describe("validateUsername", () => {
  it("requires a non-empty username", () => {
    expect(validateUsername("")).toBe("用户名不能为空");
    expect(validateUsername("   ")).toBe("用户名不能为空");
  });

  it("accepts letters, digits and _ . @ - up to 64 chars", () => {
    expect(validateUsername("admin")).toBeNull();
    expect(validateUsername("  alice_01@corp-x  ")).toBeNull();
    expect(validateUsername("a".repeat(64))).toBeNull();
  });

  it("rejects invalid characters and overlong names", () => {
    for (const bad of ["bad name", "中文名", "a".repeat(65), "abc/def", "user!"]) {
      expect(validateUsername(bad)).toContain("用户名只能包含字母、数字");
    }
  });
});
