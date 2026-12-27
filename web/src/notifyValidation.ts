/** 企业微信回调配置的纯校验/拼接函数（与后端规则一致，有 Vitest 覆盖）。 */

export const CALLBACK_TOKEN_PATTERN = /^[A-Za-z0-9]{1,64}$/;
export const CALLBACK_AES_KEY_PATTERN = /^[A-Za-z0-9+/]{43}$/;

export interface CallbackFormContext {
  hasToken?: boolean;
  hasAesKey?: boolean;
}

/**
 * 校验回调 Token / EncodingAESKey 输入（留空表示保持已有值不变）。
 *
 * - 两项都留空：无需校验（返回 null）；
 * - 填了任意一项：先校验格式（Token 字母数字 1–64 位；AESKey 43 位 Base64 字符）；
 * - 只填一项且另一项尚未配置：提示需要同时填写。
 */
export function validateCallbackInputs(
  token: string,
  aesKey: string,
  context: CallbackFormContext = {},
): string | null {
  const t = token.trim();
  const k = aesKey.trim();
  if (!t && !k) return null;
  if (t && !CALLBACK_TOKEN_PATTERN.test(t)) {
    return "回调 Token 只能包含字母和数字（长度 1–64 位）";
  }
  if (k && !CALLBACK_AES_KEY_PATTERN.test(k)) {
    return "EncodingAESKey 必须为 43 位 Base64 字符（A–Z、a–z、0–9、+、/）";
  }
  if (t && !k && !context.hasAesKey) {
    return "请同时填写回调 Token 与 EncodingAESKey";
  }
  if (k && !t && !context.hasToken) {
    return "请同时填写回调 Token 与 EncodingAESKey";
  }
  return null;
}

/** 回调地址 = 站点地址（留空回退当前访问地址）+ /api/wecom/callback。 */
export function buildCallbackUrl(baseUrl: string, currentOrigin = ""): string {
  const base = baseUrl.trim().replace(/\/+$/, "") || currentOrigin.trim().replace(/\/+$/, "");
  return `${base}/api/wecom/callback`;
}
