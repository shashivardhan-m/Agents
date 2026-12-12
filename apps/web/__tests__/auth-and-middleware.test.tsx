import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { NextRequest } from 'next/server';
import { middleware } from '@/middleware';
import LoginPage from '@/app/(auth)/login/page';
import RegisterPage from '@/app/(auth)/register/page';

const replaceMock = vi.fn();
const refreshMock = vi.fn();
let currentSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: replaceMock, refresh: refreshMock, push: vi.fn() }),
  useSearchParams: () => currentSearchParams,
  usePathname: () => '/login',
}));

describe('middleware route protection', () => {
  it('redirects unauthenticated users away from protected routes before rendering', () => {
    const req = new NextRequest('http://localhost:3000/traces');
    const res = middleware(req);
    expect(res.status).toBe(307);
    expect(res.headers.get('location')).toContain('/login?next=%2Ftraces');
  });

  it('allows authenticated session cookie on protected routes and unauthenticated /login', () => {
    const loginReq = new NextRequest('http://localhost:3000/login');
    expect(middleware(loginReq).status).toBe(200);

    const authedReq = new NextRequest('http://localhost:3000/', {
      headers: { cookie: 'arp_session=jwt-token' },
    });
    expect(middleware(authedReq).status).toBe(200);
  });
});

describe('login and registration pages', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    replaceMock.mockReset();
    refreshMock.mockReset();
    currentSearchParams = new URLSearchParams();
  });

  it('validates login inputs and handles expired banner + backend errors', async () => {
    currentSearchParams = new URLSearchParams('expired=1');
    const user = userEvent.setup();
    render(<LoginPage />);

    expect(screen.getByText(/session expired/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /sign in/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/valid email/i);

    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Incorrect email or password' }), { status: 401 }),
    );
    await user.type(screen.getByLabelText(/email/i), 'test@example.com');
    await user.type(screen.getByLabelText(/password/i), 'wrongpass');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/Incorrect email or password/i);
  });

  it('submits registration and auto-login then navigates to onboarding', async () => {
    const user = userEvent.setup();
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ id: 'u1' }), { status: 201 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ user: { id: 'u1' } }), { status: 200 }));

    render(<RegisterPage />);
    await user.type(screen.getByLabelText(/full name/i), 'Ada');
    await user.type(screen.getByLabelText(/work email/i), 'ada@example.com');
    await user.type(screen.getByLabelText(/password/i), 'StrongPass123!');
    await user.click(screen.getByRole('button', { name: /create account/i }));

    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith('/onboarding'));
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });
});
