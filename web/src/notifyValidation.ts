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

export interface CallbackServerInfo {
  port?: number | null;
  callback_port?: number | null;
}

/**
 * 回调地址 = 站点地址（留空回退当前访问地址）+ /api/wecom/callback。
 *
 * 启用回调专用端口（WECHATIP_CALLBACK_PORT）后：
 * - 经公网反代（https 或非主端口）访问时沿用当前访问地址（反代/隧道直指回调端口）；
 * - 内网直连主端口访问时改用回调专用端口，避免显示主端口上会 404 的地址。
 */
export function buildCallbackUrl(
  baseUrl: string,
  currentOrigin = "",
  server: CallbackServerInfo = {},
): string {
  const base = baseUrl.trim().replace(/\/+$/, "");
  if (base) return `${base}/api/wecom/callback`;
  const origin = currentOrigin.trim().replace(/\/+$/, "");
  if (!origin) return "/api/wecom/callback";
  const callbackPort = server.callback_port;
  if (callbackPort) {
    try {
      const url = new URL(origin);
      const defaultPort =
        url.protocol === "https:" ? "443" : url.protocol === "http:" ? "80" : "";
      const currentPort = url.port || defaultPort;
      const mainPort = server.port ? String(server.port) : "";
      if (mainPort && currentPort === mainPort) {
        url.port = String(callbackPort);
        return `${url.origin}/api/wecom/callback`;
      }
    } catch {
      // 非法 origin 时按原样拼接
    }
  }
  return `${origin}/api/wecom/callback`;
}
