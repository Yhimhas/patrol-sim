import type { Request } from 'express';

/**
 * 归一化子路径前缀。
 * - 去掉空白与末尾斜杠，保证以 `/` 开头；
 * - 反向代理可能给出逗号分隔的多段前缀，取第一段；
 * - 仅保留路径安全字符，避免前缀被注入到 HTML 内联脚本；
 * - 空值返回空串，表示沿用平台默认 basename。
 */
function normalizeBasePath(raw: string | undefined): string {
  if (!raw) return '';
  let p = raw.trim();
  if (!p) return '';

  p = p.split(',')[0].trim();
  if (!p) return '';

  p = p.replace(/[^A-Za-z0-9/_-]/g, '');
  if (!p) return '';
  if (p === '/') return '/';

  if (!p.startsWith('/')) p = `/${p}`;
  p = p.replace(/\/+$/g, '');
  return p || '/';
}

/**
 * 独立部署在子路径（例如 `/g/15`）下时，平台中间件缺少 appId 和平台请求头，
 * 会把路由 basename 兜底成 `/app/`，前端路由与实际 URL 不匹配，页面整页白屏。
 *
 * 这里按以下优先级推导对外前缀：
 *  1. 反向代理请求头 `X-Forwarded-Prefix`；
 *  2. 环境变量 `PUBLIC_BASE_PATH`（兜底再读 `CLIENT_BASE_PATH`）。
 *
 * 都取不到时返回空串，沿用平台默认值，不影响本地开发或平台内运行。
 */
export function resolveForwardedBasename(req: Request): string {
  const header = req.headers['x-forwarded-prefix'];
  const fromHeader = normalizeBasePath(Array.isArray(header) ? header[0] : header);
  if (fromHeader) return fromHeader;

  return normalizeBasePath(process.env.PUBLIC_BASE_PATH || process.env.CLIENT_BASE_PATH);
}
