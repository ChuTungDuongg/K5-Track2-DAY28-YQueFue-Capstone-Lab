import 'reflect-metadata';
import { Body, Controller, Get, Headers, Module, Post, Res } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import type { NestExpressApplication } from '@nestjs/platform-express';
import type { Response } from 'express';
import { join } from 'node:path';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import type { ReadableStream } from 'node:stream/web';

const upstream = process.env.AGENT_API_URL || 'http://127.0.0.1:28101';

@Controller()
class GatewayController {
  @Get('health')
  health() {
    return { status: 'ok' };
  }

  @Post('api/login')
  login(@Body() body: unknown, @Res() res: Response) {
    return this.forward('/auth/login', body, undefined, res);
  }

  @Post('api/chat')
  chat(@Body() body: unknown, @Headers('authorization') auth: string | undefined, @Res() res: Response) {
    return this.forward('/chat/stream', body, auth, res);
  }

  @Post('api/chat/resume')
  resume(@Body() body: unknown, @Headers('authorization') auth: string | undefined, @Res() res: Response) {
    return this.forward('/chat/resume/stream', body, auth, res);
  }

  private async forward(path: string, body: unknown, auth: string | undefined, res: Response) {
    const abort = new AbortController();
    const disconnect = () => abort.abort();
    res.once('close', disconnect);
    try {
      const headers = new globalThis.Headers({ 'content-type': 'application/json' });
      if (auth) headers.set('authorization', auth);
      const response = await fetch(new URL(path, upstream), {
        method: 'POST',
        headers,
        body: JSON.stringify(body ?? null),
        redirect: 'error',
        signal: AbortSignal.any([abort.signal, AbortSignal.timeout(180_000)]),
      });
      res.status(response.status);
      res.setHeader('cache-control', 'no-store, no-transform');
      res.setHeader('content-type', response.headers.get('content-type') || 'application/json');
      res.setHeader('x-accel-buffering', 'no');
      if (response.body) {
        res.flushHeaders();
        await pipeline(Readable.fromWeb(response.body as ReadableStream<Uint8Array>), res);
      } else {
        res.end();
      }
    } catch {
      if (res.destroyed) return;
      if (res.headersSent) res.destroy();
      else res.status(502).json({ detail: 'Không kết nối được với Agent.' });
    } finally {
      res.off('close', disconnect);
    }
  }
}

@Module({ controllers: [GatewayController] })
class AppModule {}

async function bootstrap() {
  const app = await NestFactory.create<NestExpressApplication>(AppModule);
  app.useStaticAssets(join(__dirname, '../client'));
  await app.listen(Number(process.env.PORT || 3000), process.env.HOST || '127.0.0.1');
}

void bootstrap();
