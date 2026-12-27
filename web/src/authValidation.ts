/** 登录页与修改密码表单的纯校验函数（与后端规则一致，有 Vitest 覆盖）。 */

export const PASSWORD_MIN_LENGTH = 8;
export const PASSWORD_MAX_LENGTH = 128;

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
