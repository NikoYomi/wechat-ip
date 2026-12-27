/** 登录页与修改密码表单的纯校验函数（与后端规则一致，有 Vitest 覆盖）。 */

export const PASSWORD_MIN_LENGTH = 8;
export const PASSWORD_MAX_LENGTH = 128;
export const USERNAME_PATTERN = /^[A-Za-z0-9_.@-]{1,64}$/;

export function validateUsername(value: string): string | null {
  const text = value.trim();
  if (!text) return "用户名不能为空";
  if (!USERNAME_PATTERN.test(text)) {
    return "用户名只能包含字母、数字及 _ . @ -，长度 1–64 位";
  }
  return null;
}

export function validateLoginInput(username: string, password: string): string | null {
  if (!username.trim()) return "请输入用户名";
  if (!password) return "请输入密码";
  return null;
}

export function validatePasswordChange(
  currentPassword: string,
  newPassword: string,
  confirmPassword: string,
): string | null {
  if (!currentPassword) return "请输入当前密码";
  if (!newPassword) return "请输入新密码";
  if (newPassword.length < PASSWORD_MIN_LENGTH) {
    return `新密码长度至少 ${PASSWORD_MIN_LENGTH} 位`;
  }
  if (newPassword.length > PASSWORD_MAX_LENGTH) {
    return `新密码过长（最多 ${PASSWORD_MAX_LENGTH} 位）`;
  }
  if (newPassword !== confirmPassword) return "两次输入的新密码不一致";
  if (newPassword === currentPassword) return "新密码不能与当前密码相同";
  return null;
}
