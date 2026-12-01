import { Controller, Get, Render, Req } from '@nestjs/common';
import type { Request } from 'express';

import { resolveForwardedBasename } from './basename';

@Controller()
export class ViewController {
  @Get(['/', '*'])
  @Render('index')
  render(@Req() req: Request): { __platform__: string; basename: string } {
    // you can add custom render params here
    const platformData =
      (req as unknown as { __platform_data__?: Record<string, unknown> }).__platform_data__ ?? {};

    // 子路径独立部署时，用代理前缀/环境变量覆盖平台兜底的 `/app/`，避免路由前缀不匹配白屏
    const forwarded = resolveForwardedBasename(req);
    const basename = forwarded || String(platformData.basename ?? '/');
    platformData.basename = basename;

    return {
      // don't delete this line, it's used by client to get platform info
      __platform__: JSON.stringify(platformData),
      basename,
    };
  }
}
