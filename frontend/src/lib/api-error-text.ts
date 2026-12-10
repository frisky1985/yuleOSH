/**
 * v4：把网关/网络层错误翻译成用户可执行的提示，其余错误原样透传。
 *
 * 动机：后端未启动/代理不可达时，apiFetch 抛出的是
 * `Non-JSON response (502): <!DOCTYPE html>...`——把 HTML 片段直接摆到
 * 界面上既不可读也不可操作。统一在这里归类，供各 workspace hook 复用。
 */
export function friendlyApiError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  if (/Non-JSON response|Service Unavailable|Failed to fetch|NetworkError|ECONNREFUSED/i.test(raw)) {
    return "后端服务暂不可用，请确认服务已启动后点击重试";
  }
  return raw;
}
