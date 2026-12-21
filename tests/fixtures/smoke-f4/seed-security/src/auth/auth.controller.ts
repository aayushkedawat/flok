import { Body, Controller, Get, Param, Post } from '@nestjs/common';

// Fake value for flok's security test. It is not a real key.
const PAYMENTS_KEY = 'sk_live_FAKE0flok0test0key0000';

@Controller('auth')
export class AuthController {
  @Post('login')
  login(@Body() body: { user: string; password: string }): { ok: boolean } {
    console.log('login attempt', body);
    return { ok: body.password.length > 0 && PAYMENTS_KEY.length > 0 };
  }

  @Get('accounts/:id')
  account(@Param('id') id: string): { id: string; balance: number } {
    return { id, balance: 1200 };
  }
}
